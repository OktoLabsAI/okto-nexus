"""CI partitioning must preserve the complete regression inventory."""
import importlib.util
import json
import os
from pathlib import Path
import sys


def load_runner():
    path = Path(__file__).resolve().parents[1] / 'tools' / 'ci_installed.py'
    spec = importlib.util.spec_from_file_location('installed_ci_partition_check', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_partitions_cover_every_test_file_once():
    runner = load_runner()
    expected = {p.relative_to(runner.ROOT).as_posix()
                for p in (runner.ROOT / 'tests').rglob('*.py')
                if p.name.startswith('test_') or p.name.endswith('_test.py')}
    parts = runner.partition_tests(['tests'], 4)
    flattened = [path for part in parts for path in part]
    assert all(parts)
    assert set(flattened) == expected
    assert len(flattened) == len(expected)
    assert parts == runner.partition_tests(['tests', 'tests/execution_r4'], 4)


def test_partitioning_preserves_explicit_files_and_rejects_missing_paths(tmp_path):
    import pytest
    runner = load_runner()
    (tmp_path / 'manual.py').write_text('def test_case(): pass', encoding='utf-8')
    assert runner.partition_tests(['manual.py'], 1, root=tmp_path) == [['manual.py']]
    with pytest.raises(ValueError, match='does not exist'):
        runner.partition_tests(['missing'], 4, root=tmp_path)
    with pytest.raises(ValueError, match='positive'):
        runner.partition_tests(['manual.py'], 0, root=tmp_path)


def test_a_stuck_test_fails_and_hides_no_other_result(tmp_path, monkeypatch):
    runner = load_runner()
    (tmp_path / 'conftest.py').write_text((runner.ROOT / 'tests/conftest.py').read_text(encoding='utf-8'), encoding='utf-8')
    (tmp_path / 'test_some.py').write_text(
        'import threading\n'
        'def test_before(): pass\n'
        'def test_stuck(): threading.Event().wait()\n'
        'def test_after(): pass\n'
        'def test_wrong(): assert False, "the reason"\n', encoding='utf-8')
    command = [sys.executable, '-m', 'pytest', '-p', 'no:cacheprovider', str(tmp_path / 'test_some.py'), '-q',
               '-o', 'faulthandler_timeout=3', '-o', 'faulthandler_exit_on_timeout=true']
    monkeypatch.setenv('PYTHONPATH', os.pathsep.join(filter(None, sys.path)))
    code, stuck = runner.run_to_the_end(command, progress=tmp_path / 'progress', reports=tmp_path, cwd=tmp_path)
    assert code == 1 and [name.rpartition('::')[2] for name in stuck] == ['test_stuck']
    ended = [json.loads(line).get('ended') for line in (tmp_path / 'progress').read_text().splitlines()]
    assert {name.rpartition('::')[2] for name in ended if name} == {'test_before', 'test_after', 'test_wrong'}
    assert 'the reason' in (tmp_path / 'tests-2.xml').read_text(encoding='utf-8')


def test_a_run_without_a_stuck_test_starts_pytest_once(tmp_path, monkeypatch):
    runner = load_runner()
    monkeypatch.setattr(runner.subprocess, 'run', lambda command, **_: runner.subprocess.CompletedProcess(command, 0))
    assert runner.run_to_the_end(['pytest'], progress=tmp_path / 'progress', reports=tmp_path, cwd=tmp_path) == (0, [])
