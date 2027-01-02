from __future__ import annotations

import errno
import io
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock
import threading
import time
from urllib.error import URLError

import pytest

from okto_nexus.adapters.inbound.cli.service import run_service
from okto_nexus.adapters.outbound.service_manager import context as context_module
from okto_nexus.adapters.outbound.service_manager.context import atomic_json, document_revision, execution_context, read_json
from okto_nexus.adapters.outbound.service_manager.inspection import inspect_local_server
from okto_nexus.adapters.outbound.service_manager.local import LocalServerLifecycle, launch_exclusion
from okto_nexus.application.service_lifecycle import ServiceLifecycle
from okto_nexus.bootstrap.local_discovery import LocalDiscoveryConfiguration
from okto_nexus.config import load_config


def make_adapter(tmp_path):
    home = tmp_path / 'home'
    config = load_config({}, ['--home', str(home), '--embedding-mode', 'off', '--trust-mode', 'strict'])
    context = execution_context(config, host='127.0.0.1', port=32123,
        project_root=tmp_path, log_level='warning', discovery=LocalDiscoveryConfiguration(), env=os.environ)
    return LocalServerLifecycle(home=home, database=home / 'nexus.db',
        host='127.0.0.1', port=32123, context=context)


def test_background_context_retains_resolved_settings_without_terminal_secrets(tmp_path):
    env = {**os.environ, 'OPENAI_API_KEY': 'secret-sentinel', 'PYTHONPATH': 'injected',
           'ARBITRARY_SETTING': 'not-copied', 'OKTO_NEXUS_HOME': str(tmp_path / 'home'),
           'OKTO_NEXUS_TRUST_MODE': 'strict'}
    config = load_config(env, ['--embedding-mode', 'off'])
    context = execution_context(config, host='127.0.0.1', port=32123,
        project_root=tmp_path, log_level='warning', discovery=LocalDiscoveryConfiguration(), env=env)
    assert 'secret-sentinel' not in json.dumps(context)
    assert not {'OPENAI_API_KEY', 'PYTHONPATH', 'ARBITRARY_SETTING'} & context['environment'].keys()
    assert context['executable'] == str(Path(sys.executable).absolute())
    assert context['cwd'] == str(tmp_path.resolve())
    assert context['arguments'][context['arguments'].index('--trust-mode') + 1] == 'strict'
    assert context['arguments'][context['arguments'].index('--home') + 1] == str(config.home_dir.resolve())


def test_pending_launch_is_not_repeated_and_uses_detached_non_shell_entrypoint(tmp_path, monkeypatch):
    adapter = make_adapter(tmp_path)
    spawn = Mock(return_value=Mock(pid=os.getpid()))
    monkeypatch.setattr('okto_nexus.adapters.outbound.service_manager.local.subprocess.Popen', spawn)
    first = adapter.start()
    receipt = read_json(adapter.home / 'service-launch.json')
    second = adapter.start()
    assert first['state'] == second['state'] == 'starting'
    assert read_json(adapter.home / 'service-launch.json') == receipt
    spawn.assert_called_once()
    command = spawn.call_args.args[0]
    options = spawn.call_args.kwargs
    assert command[0] == str(Path(sys.executable).absolute())
    assert command[2] == 'okto_nexus.adapters.inbound.cli.service_process'
    assert not options.get('shell') and options['close_fds']
    assert options['stdin'] == options['stdout'] == options['stderr'] == -3
    assert options['creationflags'] if os.name == 'nt' else options['start_new_session']


SESSION = {'SHELL': '/bin/present-shell', 'TMPDIR': '/present/tmp', 'SSH_AUTH_SOCK': '/present/agent'}
# Every name that Nexus 0.7.0 accepts in a saved context. It refuses each other one.
ACCEPTED_BY_0_7_0 = {'SystemRoot', 'WINDIR', 'USERPROFILE', 'HOMEDRIVE', 'HOMEPATH', 'APPDATA', 'LOCALAPPDATA',
    'PROGRAMDATA', 'TEMP', 'TMP', 'HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_RUNTIME_DIR', 'LANG', 'LC_ALL',
    'PATH', 'PYTHONUNBUFFERED', 'OKTO_NEXUS_NO_BANNER'}


@pytest.fixture
def caller(monkeypatch):
    """A terminal with a wrong user name, the present session and values that nobody may pass on."""
    for key, value in {**SESSION, 'USER': 'somebody-else', 'LOGNAME': 'somebody-else', 'ANTHROPIC_API_KEY': 'secret-sentinel',
            'PYTHONPATH': 'injected', 'CLAUDE_CONFIG_DIR': '/foreign', 'CLAUDECODE': '1', 'BASH_ENV': '/hook', 'ENV': '/hook'}.items():
        monkeypatch.setenv(key, value)


def account():
    import pwd
    name = pwd.getpwuid(os.geteuid()).pw_name
    return {'USER': name, 'LOGNAME': name}


@pytest.mark.skipif(os.name == 'nt', reason='Windows has no account name or login session in these variables')
@pytest.mark.parametrize('saved_by_0_7_0', [True, False])
def test_each_start_gives_the_user_and_the_session_and_saves_neither(tmp_path, monkeypatch, caller, saved_by_0_7_0):
    from okto_nexus.adapters.inbound.cli.service import resolve_local_service
    adapter = make_adapter(tmp_path)
    path, old = adapter.home / 'service-context.json', adapter.context
    if saved_by_0_7_0:
        adapter.home.mkdir()
        old['environment'] = {'HOME': '/saved/home', 'PATH': '/usr/bin', 'PYTHONUNBUFFERED': '1', 'OKTO_NEXUS_NO_BANNER': '1'}
        atomic_json(path, old)
        adapter = resolve_local_service(['--home', str(adapter.home)], action='start').adapter
    spawn = Mock(return_value=Mock(pid=os.getpid()))
    monkeypatch.setattr('okto_nexus.adapters.outbound.service_manager.local.subprocess.Popen', spawn)
    assert adapter.start()['reason'] == 'STARTUP_PENDING'
    assert spawn.call_args.kwargs['env'] == {**old['environment'], **SESSION, **account()}
    saved = read_json(path)
    assert document_revision(saved) == document_revision(old)
    assert set(saved['environment']) <= ACCEPTED_BY_0_7_0


@pytest.mark.skipif(os.name == 'nt', reason='Windows has no account name or login session in these variables')
def test_a_session_value_or_an_account_that_is_missing_does_not_stop_a_start(caller, monkeypatch):
    saved = {'environment': {'PATH': '/usr/bin'}}
    monkeypatch.delenv('SHELL')
    monkeypatch.setenv('TMPDIR', '')
    monkeypatch.delenv('SSH_AUTH_SOCK')
    assert context_module.server_environment(saved) == {'PATH': '/usr/bin', **account()}
    monkeypatch.setattr('pwd.getpwuid', Mock(side_effect=KeyError('no account')))
    assert context_module.server_environment(saved) == saved['environment'] == {'PATH': '/usr/bin'}


def test_windows_gives_the_server_only_the_saved_environment(caller, monkeypatch):
    monkeypatch.setattr(context_module, 'os', SimpleNamespace(name='nt'))
    assert context_module.server_environment({'environment': {'PATH': 'C:\\'}}) == {'PATH': 'C:\\'}


@pytest.mark.skipif(os.name == 'nt', reason='Windows has no account name or login session in these variables')
@pytest.mark.parametrize('entry', ['detached', 'installed'])
def test_both_entries_of_the_server_use_the_same_environment(tmp_path, monkeypatch, caller, entry):
    from okto_nexus.adapters.inbound.cli import service_process, supervised_service
    from okto_nexus.adapters.outbound.service_manager.installation import context_digest
    adapter = make_adapter(tmp_path)
    adapter.home.mkdir()
    atomic_json(adapter.home / 'service-context.json', adapter.context)
    atomic_json(adapter.home / 'service-launch.json', {'token': 'one', 'state': 'pending'})
    before, seen = dict(os.environ), []
    monkeypatch.setattr('okto_nexus.adapters.inbound.cli.serve.run_serve',
                        lambda arguments, environment, **_: seen.append((environment, dict(os.environ))) or 0)
    if entry == 'detached':
        assert service_process.run(adapter.home, adapter.database, 'one') == 0
    else:
        receipt = {'token': 'one', 'state': 'installed', 'context_digest': context_digest(adapter.context)}
        installation = Mock(**{'receipt.return_value': receipt, 'control.return_value': {'desired': 'running'},
                               'observe.return_value': (receipt, Mock(enabled=True))})
        monkeypatch.setattr(supervised_service, 'windows_logon_session', lambda: 'login')
        assert supervised_service.run(adapter.home, adapter.database, 'one', installation=installation) == 0
        assert seen[0][1] == seen[0][0]
    assert seen[0][0] == {**adapter.context['environment'], **SESSION, **account()}
    assert dict(os.environ) == before


def test_saved_context_distinguishes_frozen_defaults_from_explicit_policy(tmp_path, monkeypatch):
    from okto_nexus.adapters.inbound.cli.service import resolve_local_service
    adapter = make_adapter(tmp_path)
    adapter.home.mkdir()
    atomic_json(adapter.home / 'service-context.json', adapter.context)
    assert 'feature_hitl' not in adapter.context['settings_pinned_fields']
    assert 'embedding_mode' in adapter.context['settings_pinned_fields']  # Explicit default.
    monkeypatch.setenv('OKTO_NEXUS_FEATURE_HITL', 'true')
    reused = resolve_local_service(['--home', str(adapter.home)])
    assert reused.adapter.context['settings_pinned_fields'] == adapter.context['settings_pinned_fields']
    args = reused.adapter.context['arguments']
    assert args[args.index('--feature-hitl') + 1] == 'false'
    selected = resolve_local_service(['--home', str(adapter.home), '--feature-hitl', 'false'])
    assert 'feature_hitl' in selected.adapter.context['settings_pinned_fields']
    assert read_json(adapter.home / 'service-context.json') == adapter.context


def test_a_saved_service_gets_the_sign_in_address_of_a_later_version(tmp_path, monkeypatch):
    """This version has none. Saved as a choice, it would hide the one of the next version for ever."""
    from okto_nexus import config
    from okto_nexus.adapters.inbound.cli.service import resolve_local_service
    from okto_nexus.adapters.inbound.cli.serve import _split_serve_args
    field, flag = 'mobile_sign_in_address', '--mobile-sign-in-address'
    home = tmp_path / 'home'
    home.mkdir()

    def start(*options):
        context = resolve_local_service(['--home', str(home), '--project-root', str(tmp_path), *options]).adapter.context
        atomic_json(home / 'service-context.json', context)
        return load_config({}, _split_serve_args(context['arguments'], {})[4]).mobile_sign_in_address

    def next_version(address):
        monkeypatch.setitem(config._STRING_FIELDS, field, (*config._STRING_FIELDS[field][:2], address))

    monkeypatch.delenv('OKTO_NEXUS_MOBILE_SIGN_IN_ADDRESS', raising=False)
    assert start() == ''
    next_version('tickets.example.com')
    assert start() == 'tickets.example.com'
    next_version('tickets2.example.com')
    assert start() == 'tickets2.example.com'
    # A choice of the person stays, also an empty one, and also when it is the default now.
    for choice in ('own.example.com', '', 'tickets2.example.com'):
        assert start(flag, choice) == start() == choice
    next_version('tickets3.example.com')
    assert start() == 'tickets2.example.com'


def test_existing_service_is_reused_without_spawn_or_rewrite(tmp_path, monkeypatch):
    adapter = make_adapter(tmp_path)
    adapter.home.mkdir()
    ready = {'state': 'ready', 'generation': 'same', 'instance_id': 'svc_existing'}
    monkeypatch.setattr(adapter, 'inspect', lambda **_: ready)
    spawn = Mock(side_effect=AssertionError('Duplicate launch'))
    monkeypatch.setattr('okto_nexus.adapters.outbound.service_manager.local.subprocess.Popen', spawn)
    assert adapter.start() == ready
    assert not (adapter.home / 'service-context.json').exists()
    assert not spawn.called


def test_concurrent_start_waits_on_exclusion_without_spawn(tmp_path, monkeypatch):
    adapter = make_adapter(tmp_path)
    adapter.home.mkdir()
    spawn = Mock(side_effect=AssertionError('Duplicate launch'))
    monkeypatch.setattr('okto_nexus.adapters.outbound.service_manager.local.subprocess.Popen', spawn)
    with launch_exclusion(adapter.home, adapter.database):
        result = adapter.start()
    assert result['reason'] == 'CONCURRENT_START'
    assert not spawn.called


def test_status_waits_while_another_cli_prepares_before_launch_receipt(tmp_path):
    adapter = make_adapter(tmp_path)
    adapter.home.mkdir()
    with launch_exclusion(adapter.home, adapter.database):
        assert not (adapter.home / 'service-launch.json').exists()
        result = adapter.inspect()
        assert result['state'] == 'starting' and result['reason'] == 'CONCURRENT_START'


@pytest.mark.parametrize('before,after,expected', [
    ({'state': 'pending'}, {'state': 'owned'}, ('starting', 'STARTUP_PENDING')),
    ({'state': 'owned'}, {'state': 'failed', 'reason': 'STARTUP_FAILED'}, ('failed', 'STARTUP_FAILED')),
    ({'state': 'owned'}, {'state': 'owned'}, ('stopped', 'NO_SERVICE_OWNER'))])
def test_launch_that_changes_during_a_look_is_not_reported_as_stopped(tmp_path, monkeypatch, before, after, expected):
    adapter = make_adapter(tmp_path)
    adapter.home.mkdir()
    path, launch = adapter.home / 'service-launch.json', {'token': 'one', 'pid': os.getpid()}
    atomic_json(path, {**launch, **before})

    def look(**options):
        result = inspect_local_server(**options)  # The guards are free.
        atomic_json(path, {**launch, **after})
        return result

    monkeypatch.setattr('okto_nexus.adapters.outbound.service_manager.local.inspect_local_server', look)
    result = adapter.inspect()
    assert (result['state'], result['reason']) == expected


@pytest.mark.skipif(os.name != 'nt', reason='Windows CRT read handle denies DELETE sharing')
def test_receipt_write_survives_a_real_concurrent_windows_reader(tmp_path):
    path = tmp_path / 'service-launch.json'
    atomic_json(path, {'state': 'pending'})
    reader = path.open('r', encoding='utf-8')
    def close_reader():
        time.sleep(.05)
        reader.close()
    closer = threading.Thread(target=close_reader)
    closer.start()
    try:
        atomic_json(path, {'state': 'owned'})
    finally:
        closer.join(timeout=2)
        reader.close()
    assert read_json(path)['state'] == 'owned'
    assert not list(tmp_path.glob('.service-*'))


@pytest.mark.skipif(os.name != 'nt', reason='Windows replacement retry budget')
def test_persistent_receipt_write_failure_is_bounded_and_preserves_previous_state(tmp_path, monkeypatch):
    path = tmp_path / 'service-launch.json'
    atomic_json(path, {'state': 'pending'})
    error = PermissionError('persistent refusal')
    error.winerror = 5
    replace = Mock(side_effect=error)
    ticks = iter([0, 2])
    monkeypatch.setattr('okto_nexus.adapters.outbound.service_manager.context.os.replace', replace)
    monkeypatch.setattr('okto_nexus.adapters.outbound.service_manager.context.time.monotonic', lambda: next(ticks))
    with pytest.raises(PermissionError):
        atomic_json(path, {'state': 'owned'})
    replace.assert_called_once()
    assert read_json(path)['state'] == 'pending'
    assert not list(tmp_path.glob('.service-*'))


def test_installed_supervisor_never_falls_back_to_detached(tmp_path, monkeypatch):
    adapter = make_adapter(tmp_path)
    adapter.home.mkdir()
    (adapter.home / 'service-installation.json').write_text('{}')
    spawn = Mock(side_effect=AssertionError('Detached fallback'))
    monkeypatch.setattr('okto_nexus.adapters.outbound.service_manager.local.subprocess.Popen', spawn)
    assert adapter.start()['reason'] == (
        'INSTALLATION_RECEIPT_INVALID' if os.name == 'nt' else 'USER_SERVICE_PLATFORM_UNQUALIFIED')
    assert not spawn.called


@pytest.mark.parametrize('state,reason', [('stopping', 'RUNTIME_DRAINING'),
    ('failed', 'INSTANCE_MISMATCH'), ('degraded', 'VERSION_INCOMPATIBLE')])
def test_facade_never_retries_failed_or_stopping_service(state, reason):
    adapter = Mock()
    adapter.start.return_value = {'state': state, 'reason': reason}
    service = ServiceLifecycle(adapter, monotonic=lambda: 0, sleep=Mock())
    assert service.ensure_running(timeout=1) == adapter.start.return_value
    adapter.start.assert_called_once()
    adapter.inspect.assert_not_called()


@pytest.mark.parametrize('initial', [
    {'state': 'starting', 'reason': 'STARTUP_PENDING'},
    {'state': 'unknown', 'reason': 'INSTANCE_METADATA_UNAVAILABLE'},
    {'state': 'unknown', 'reason': 'SUPERVISOR_LAST_ATTEMPT_FAILED'},
])
def test_wait_timeout_leaves_one_launch_intact_and_recovers_by_inspection(initial):
    adapter = Mock()
    adapter.start.return_value = adapter.inspect.return_value = initial
    ticks = iter([0, 0, 2, 2])
    service = ServiceLifecycle(adapter, monotonic=lambda: next(ticks), sleep=Mock())
    result = service.ensure_running(timeout=1)
    assert result['wait_timed_out'] and result['state'] == initial['state']
    assert result['reason'] == initial['reason']
    adapter.start.assert_called_once()
    adapter.stop.assert_not_called()
    adapter.inspect.return_value = {'state': 'ready', 'generation': 'same-launch'}
    assert service.inspect()['generation'] == 'same-launch'


def test_transient_metadata_failure_waits_for_current_owner_without_another_start():
    adapter = Mock()
    adapter.start.return_value = {'state': 'unknown', 'reason': 'INSTANCE_METADATA_UNAVAILABLE'}
    adapter.inspect.return_value = {'state': 'ready', 'generation': 'same-launch'}
    service = ServiceLifecycle(adapter, monotonic=lambda: 0, sleep=Mock())
    assert service.ensure_running(timeout=1)['generation'] == 'same-launch'
    adapter.start.assert_called_once()
    adapter.inspect.assert_called_once()
    adapter.request_stop.assert_not_called()


def test_stale_supervisor_failure_waits_for_same_launch_to_become_ready():
    adapter = Mock()
    adapter.start.return_value = {'state': 'unknown', 'reason': 'SUPERVISOR_LAST_ATTEMPT_FAILED'}
    adapter.inspect.side_effect = [
        {'state': 'starting', 'reason': 'SUPERVISOR_PENDING'},
        {'state': 'ready', 'generation': 'same-launch'},
    ]
    service = ServiceLifecycle(adapter, monotonic=lambda: 0, sleep=Mock())
    assert service.ensure_running(timeout=1)['generation'] == 'same-launch'
    adapter.start.assert_called_once()
    assert adapter.inspect.call_count == 2
    adapter.request_stop.assert_not_called()


def test_saved_context_selects_same_endpoint_without_repeating_flags(tmp_path, monkeypatch, capsys):
    adapter = make_adapter(tmp_path)
    monkeypatch.setattr('okto_nexus.adapters.outbound.service_manager.local.subprocess.Popen', Mock(return_value=Mock(pid=os.getpid())))
    adapter.start()
    assert run_service(['status', '--home', str(adapter.home), '--json']) == 3
    result = json.loads(capsys.readouterr().out)
    assert result['effective_configuration']['port'] == adapter.port
    assert result['effective_configuration']['bind_host'] == adapter.host
    assert result['reason'] == 'STARTUP_PENDING'


def test_restart_does_not_start_when_drain_is_pending():
    adapter = Mock()
    adapter.inspect.return_value = {'state': 'stopping', 'generation': 'g', 'reason': 'RUNTIME_DRAINING'}
    adapter.request_stop.return_value = {**adapter.inspect.return_value,
        'shutdown': {'state': 'DRAINING_PENDING', 'resources': [{'session_id': 'existing'}]}}
    ticks = iter([0, 0, 2])
    service = ServiceLifecycle(adapter, monotonic=lambda: next(ticks), sleep=Mock())
    assert service.restart(timeout=1)['wait_timed_out']
    adapter.start.assert_not_called()


def test_lost_shutdown_response_is_recovered_by_correlated_durable_receipt():
    adapter = Mock()
    adapter.inspect.side_effect = [{'state': 'ready', 'generation': 'g'}, {'state': 'stopped'}]
    adapter.request_stop.return_value = {'state': 'stopping', 'shutdown': {'state': 'UNCONFIRMED'}}
    adapter.shutdown_receipt.return_value = 'DRAINED'
    service = ServiceLifecycle(adapter, monotonic=lambda: 0, sleep=Mock())
    assert service.stop(timeout=1)['shutdown_outcome'] == 'drained'
    adapter.shutdown_receipt.assert_called_once_with('g')


@pytest.mark.parametrize('force', [False, True])
@pytest.mark.parametrize('reason', ['SERVICE_UNREACHABLE', 'INSTANCE_OWNERSHIP_UNCONFIRMED', 'INSTANCE_METADATA_UNAVAILABLE',
                                    'STARTUP_PENDING', 'CONCURRENT_START'])
def test_stop_looks_again_when_a_service_is_busy_or_still_starts(reason, force):
    adapter, silent, now = Mock(), {'state': 'degraded', 'generation': None, 'reason': reason}, [0]
    adapter.inspect.side_effect = [silent, silent, {'state': 'ready', 'generation': 'g'}, {'state': 'stopped'}]
    adapter.request_stop.return_value = {'state': 'stopping', 'shutdown': {'state': 'DRAINED'}}
    service = ServiceLifecycle(adapter, monotonic=lambda: now[0], sleep=lambda seconds: now.__setitem__(0, now[0] + seconds))
    result = service.stop(timeout=30, **({'force': True, 'expected_generation': 'g'} if force else {}))
    assert (result['state'], result['shutdown_outcome']) == ('stopped', 'drained')
    adapter.request_stop.assert_called_once()


OLDER = {'state': 'degraded', 'reason': 'VERSION_INCOMPATIBLE', 'instance_id': 'svc_test', 'generation': 'g',
         'pid': 1, 'protocol_revision': 1}


@pytest.mark.parametrize('force', [False, True])
def test_stop_ends_an_older_version_that_still_runs(force):
    adapter = Mock()
    adapter.inspect.side_effect = [OLDER, OLDER, {'state': 'stopped'}]
    adapter.request_stop.return_value = {**OLDER, 'state': 'stopping', 'shutdown': {'state': 'DRAINED'}}
    service = ServiceLifecycle(adapter, monotonic=lambda: 0, sleep=Mock())
    result = service.stop(timeout=30, **({'force': True, 'expected_generation': 'g'} if force else {}))
    assert (result['state'], result['shutdown_outcome']) == ('stopped', 'drained')
    adapter.request_stop.assert_called_once()


@pytest.mark.parametrize('force', [False, True])
def test_the_request_to_stop_reaches_an_older_version(tmp_path, monkeypatch, force):
    adapter = make_adapter(tmp_path)
    monkeypatch.setattr(adapter, '_inspect_process', lambda **_: OLDER)
    answer = {'ok': True, 'data': {'instance_id': 'svc_test', 'generation': 'g', 'shutdown': {'state': 'DRAINED'}}}
    monkeypatch.setattr('okto_nexus.adapters.outbound.service_manager.local.build_opener',
                        lambda *handlers: Mock(open=lambda *a, **k: io.BytesIO(json.dumps(answer).encode())))
    assert adapter.request_stop(OLDER, timeout=5, force=force)['shutdown'] == {'state': 'DRAINED'}


@pytest.mark.parametrize('elsewhere', [False, True])
def test_restart_stops_an_older_version_only_when_this_one_can_follow(tmp_path, monkeypatch, elsewhere):
    adapter = make_adapter(tmp_path)
    adapter.home.mkdir()
    atomic_json(adapter.home / 'service-context.json',
        {**adapter.context, **({'environment_prefix': str(tmp_path / 'old')} if elsewhere else {})})
    seen = [OLDER, {'state': 'stopped'}]
    monkeypatch.setattr(adapter, '_inspect_process', lambda **_: seen[0] if len(seen) == 1 else seen.pop(0))
    monkeypatch.setattr(adapter, 'request_stop', Mock(return_value={
        **OLDER, 'state': 'stopping', 'shutdown': {'state': 'DRAINED'}}))
    monkeypatch.setattr(adapter, 'start', Mock(return_value={'state': 'ready'}))
    result = ServiceLifecycle(adapter, monotonic=time.monotonic, sleep=Mock()).restart(timeout=5)
    if elsewhere:
        assert result['generation'] == 'g' and str(tmp_path / 'old') in result['next_action']
    assert (result['state'] == 'ready') is adapter.request_stop.called is adapter.start.called is not elsewhere


@pytest.mark.parametrize('installed', ['0.6.1', None])
def test_an_older_installation_never_gets_the_options_of_this_one(tmp_path, monkeypatch, installed):
    from importlib.metadata import version
    adapter = make_adapter(tmp_path)
    adapter.context['environment_prefix'] = str(tmp_path / 'old')
    monkeypatch.setattr('okto_nexus.service_environment.installed_versions',
                        lambda _: [installed or version('okto-nexus'), '0.0.20'])
    spawn = Mock(return_value=Mock(pid=os.getpid()))
    monkeypatch.setattr('okto_nexus.adapters.outbound.service_manager.local.subprocess.Popen', spawn)
    result = adapter.start()
    assert (result['state'], result['reason']) == (
        ('stopped', 'VERSION_INCOMPATIBLE') if installed else ('starting', 'STARTUP_PENDING'))
    assert spawn.called is (adapter.home / 'service-context.json').exists() is (installed is None)


def test_stop_reports_a_service_that_never_answers_within_its_time():
    adapter, now = Mock(), [0]
    adapter.inspect.return_value = {'state': 'degraded', 'generation': None, 'reason': 'SERVICE_UNREACHABLE'}
    service = ServiceLifecycle(adapter, monotonic=lambda: now[0], sleep=lambda seconds: now.__setitem__(0, now[0] + seconds))
    assert service.stop(timeout=3) == adapter.inspect.return_value
    assert 3 <= now[0] < 3.2
    adapter.request_stop.assert_not_called()


def test_unconfirmed_exit_does_not_authorize_restart():
    adapter = Mock()
    adapter.inspect.side_effect = [{'state': 'ready', 'generation': 'g'}, {'state': 'stopped'}]
    adapter.request_stop.return_value = {'state': 'stopping', 'shutdown': {'state': 'UNCONFIRMED'}}
    adapter.shutdown_receipt.return_value = None
    service = ServiceLifecycle(adapter, monotonic=lambda: 0, sleep=Mock())
    result = service.restart(timeout=1)
    assert result['shutdown_outcome'] == 'unconfirmed'
    adapter.start.assert_not_called()


def test_stop_asks_again_when_the_computer_had_no_free_port(tmp_path, monkeypatch):
    adapter = make_adapter(tmp_path)
    current = {'state': 'ready', 'instance_id': 'svc_test', 'generation': 'one'}
    answer = {'ok': True, 'data': {'instance_id': 'svc_test', 'generation': 'one', 'shutdown': {'state': 'DRAINED'}}}
    answers = [URLError(OSError(errno.EADDRNOTAVAIL, 'no port')), io.BytesIO(json.dumps(answer).encode())]
    def open_response(*args, **kwargs):
        found = answers.pop(0)
        if isinstance(found, Exception):
            raise found
        return found
    monkeypatch.setattr('okto_nexus.adapters.outbound.service_manager.local.build_opener',
                        lambda *handlers: Mock(open=open_response))
    assert adapter.request_stop(current, timeout=5)['shutdown'] == {'state': 'DRAINED'}
