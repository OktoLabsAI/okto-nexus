"""Install and exercise built Nexus artifacts without editable/source imports.

The Connector wheel is a hash-pinned test dependency, never a Nexus runtime
dependency. This regression runner does not qualify providers or remote hosts.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib

ROOT = Path(__file__).resolve().parents[1]
#: A longer test is stuck: no test needed half of this in the CI.
TEST_LIMIT_SECONDS = 300
MAX_STUCK_TESTS = 20


def partition_tests(paths, count, *, root=ROOT):
    """Disjoint, exhaustive file partitions; every parameterization stays intact."""
    if count < 1:
        raise ValueError('Shard count must be positive')
    files = set()
    for name in paths:
        path = root / name
        if path.is_file():
            files.add(path)
        elif path.is_dir():
            files.update(p for p in path.rglob('*.py')
                         if p.name.startswith('test_') or p.name.endswith('_test.py'))
        else:
            raise ValueError(f'Test path does not exist: {name}')
    partitions, weights = [[] for _ in range(count)], [0] * count
    for path in sorted(files, key=lambda p: (-p.stat().st_size, p.as_posix())):
        index = min(range(count), key=lambda i: (weights[i], i))
        partitions[index].append(path.relative_to(root).as_posix())
        weights[index] += path.stat().st_size
    return [sorted(part) for part in partitions]


def run_to_the_end(command, *, progress, reports, cwd):
    """Run pytest again without the finished tests while one of them is stuck.

    ``tests/conftest.py`` writes one line for each start and each end to
    ``progress``. A stuck test fails, but it hides no other result.
    """
    codes, stuck = [], []
    environment = os.environ | {'OKTO_NEXUS_CI_PROGRESS': str(progress)}
    while True:
        progress.touch()
        before = progress.stat().st_size
        report = reports / ('tests.xml' if not codes else f'tests-{len(codes) + 1}.xml')
        codes.append(subprocess.run([*command, '--junitxml=' + str(report)], cwd=cwd, env=environment).returncode)
        lines = [json.loads(line) for line in progress.read_text(encoding='utf-8').splitlines()]
        ended = {line['ended'] for line in lines if 'ended' in line}
        open_tests = [line['started'] for line in lines if 'started' in line and line['started'] not in ended]
        new = [test for test in open_tests if test not in stuck]
        stuck.extend(new)
        if not new or progress.stat().st_size == before or len(stuck) >= MAX_STUCK_TESTS:
            break
        print(f'Stuck: {new[-1]}. The next pass runs the other tests.', flush=True)
    # Pytest answers 5 when the stuck test was the last one.
    codes = [code for index, code in enumerate(codes) if not (code == 5 and index)]
    return next((code for code in codes if code), 1 if stuck else 0), stuck


def input_hashes():
    paths = [ROOT / name for name in ('pyproject.toml', 'uv.lock', 'README.md', 'vendor/ci/manifest.json',
        'tools/ci_installed.py', 'tools/build_validation_artifacts.py', '.github/workflows/ci.yml')]
    for directory in ('tests', 'src', 'docs', 'plans/r4_execution', 'plans/contratos'):
        paths.extend(p for p in (ROOT / directory).rglob('*')
                     if p.is_file() and p.suffix in ('.py', '.json', '.md', '.sql')
                     and 'evidence' not in p.parts and '__pycache__' not in p.parts)
    # UI source and build inputs are part of the accepted package. Do not let
    # a campaign report unchanged inputs while these change underneath it.
    for directory in ('frontend/src', 'frontend/public'):
        paths.extend(p for p in (ROOT / directory).rglob('*') if p.is_file())
    paths.extend(p for p in (ROOT / 'frontend').glob('*') if p.is_file()
                 and p.suffix in ('.json', '.ts', '.js', '.mjs', '.html'))
    return {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(set(paths)) if p.is_file()}


def dependency_wheels():
    manifest = json.loads((ROOT / 'vendor/ci/manifest.json').read_text(encoding='utf-8'))
    wheels = []
    for item in manifest['artifacts']:
        wheel = ROOT / item['path']
        assert wheel.is_file() and hashlib.sha256(wheel.read_bytes()).hexdigest() == item['sha256'], wheel
        wheels.append(wheel)
    return wheels


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=('install', 'smoke', 'test'))
    parser.add_argument('--tests', nargs='+', default=['tests'])
    parser.add_argument('--shard-count', type=int, default=1)
    parser.add_argument('--shard-index', type=int, default=0)
    parser.add_argument('--wheel', type=Path, help='Existing built wheel; defaults to the single dist wheel')
    parser.add_argument('--output', type=Path, default=ROOT / 'build/ci',
                        help='Directory for this campaign reports')
    args = parser.parse_args()
    if args.shard_count < 1 or not 0 <= args.shard_index < args.shard_count:
        parser.error('Shard index must be in [0, shard-count)')
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    wheels = dependency_wheels()
    nexus = [args.wheel.resolve()] if args.wheel else list((ROOT / 'dist').glob('okto_nexus-*.whl'))
    assert len(nexus) == 1, 'Build exactly one Nexus wheel in dist first'
    wheel = nexus[0]
    if args.action == 'install':
        # Core is mandatory; the remote Connector and HTTP extras are not.
        subprocess.run([sys.executable, '-m', 'pip', 'install', str(wheel), str(wheels[0])], check=True)
        with tempfile.TemporaryDirectory(prefix='nexus-ci-base-') as temp:
            probe = '''import importlib.util, json, sys
assert importlib.util.find_spec("nexus_connector_core") is not None
for module in ("okto_nexus_connector", "torch"):
    assert importlib.util.find_spec(module) is None, module
from okto_nexus.bootstrap.dependencies import bootstrap
deps = bootstrap({}, ["--home", sys.argv[1]])
assert deps.approvals is not None
assert deps.native_decisions is not None
print(json.dumps({"base_boot_with_core": True, "connector_installed": False,
                  "torch_installed": False, "provider_qualified": False}))
'''
            result = subprocess.run([sys.executable, '-I', '-c', probe, str(Path(temp)/'home')],
                                    cwd=temp, capture_output=True, text=True)
            (output / 'base-with-core.log').write_text(result.stdout + result.stderr, encoding='utf-8')
            if result.returncode:
                print(result.stdout + result.stderr, file=sys.stderr)
                raise SystemExit(result.returncode)
        subprocess.run([sys.executable, '-m', 'pip', 'install',
            '--find-links', str(ROOT / 'vendor/wheels'),
            str(wheel) + '[serve-lite,dev]', str(wheels[0])], check=True)
        # Prove the local package boots before adding the remote application's
        # test-only dependency. This must run in a fresh CI environment.
        with tempfile.TemporaryDirectory(prefix='nexus-ci-local-') as temp:
            probe = '''import importlib.util, json, pathlib, sys
assert importlib.util.find_spec("okto_nexus_connector") is None
assert importlib.util.find_spec("torch") is None
from okto_nexus.bootstrap.dependencies import bootstrap
from okto_nexus.adapters.inbound.http.app import build_app
from fastapi.testclient import TestClient
deps = bootstrap({}, ["--home", sys.argv[1]])
with TestClient(build_app(deps), client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8202") as client:
    protocol = client.get("/v1/connections/protocol")
    assert protocol.status_code == 200, protocol.text
    assert client.get("/").status_code == 200
    assert client.get("/v1/connections/me").status_code == 401
print(json.dumps({"local_boot_without_connector": True, "torch_installed": False,
                  "protocol_status": protocol.status_code, "provider_qualified": False}))
'''
            result = subprocess.run([sys.executable, '-I', '-c', probe, str(Path(temp)/'home')],
                                    cwd=temp, capture_output=True, text=True)
            (output / 'local-without-connector.log').write_text(result.stdout + result.stderr, encoding='utf-8')
            if result.returncode:
                print(result.stdout + result.stderr, file=sys.stderr)
                raise SystemExit(result.returncode)
        subprocess.run([sys.executable, '-m', 'pip', 'install', str(wheels[1]) + '[test]'], check=True)
        return
    # Independent cwd and -I: pytest itself may import repo-owned helpers, but
    # no pytest pythonpath setting may replace the installed application.
    with tempfile.TemporaryDirectory(prefix='nexus-ci-installed-') as temp:
        verification = '''import hashlib, importlib, importlib.metadata, json, pathlib, sys, zipfile
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
results = {}
for artifact, module in ARTIFACTS:
    package = pathlib.Path(importlib.import_module(module).__file__).resolve().parent
    assert "site-packages" in str(package), str(package)
    with zipfile.ZipFile(artifact) as archive:
        for name in archive.namelist():
            if name.startswith(module + "/") and not name.endswith("/"):
                assert (package / name.split("/", 1)[1]).read_bytes() == archive.read(name), name
    results[module] = {"path": str(package), "wheel_sha256": hashlib.sha256(pathlib.Path(artifact).read_bytes()).hexdigest()}
requirements = importlib.metadata.requires("okto-nexus") or []
# Core shares the CLI package's prefix, but is an allowed runtime dependency.
assert not any(canonicalize_name(Requirement(r).name) == "okto-nexus-connector"
               for r in requirements)
from okto_nexus.adapters.inbound.cli.main import main
assert main(["--help"]) == 0
pathlib.Path(REPORT).write_text(json.dumps(results, indent=2) + "\\n", encoding="utf-8")
'''
        modules = ['okto_nexus', 'nexus_connector_core', 'okto_nexus_connector']
        artifacts = list(zip(map(str, [wheel, *wheels]), modules))
        probe = 'ARTIFACTS=' + repr(artifacts) + '\nREPORT=' + repr(str(output / 'installed.json')) + '\n' + verification
        subprocess.run([sys.executable, '-I', '-c', probe], cwd=temp, check=True)
        if args.action == 'test':
            before = input_hashes()
            partitions = partition_tests(args.tests, args.shard_count) if args.shard_count > 1 else [args.tests]
            selected = partitions[args.shard_index]
            if not selected:
                parser.error('The selected shard is empty')
            campaign = dict(started_at=datetime.now(timezone.utc).isoformat(),
                            tests=selected, requested_tests=args.tests,
                            shard_index=args.shard_index, partitions=partitions,
                            input_hashes=before, status='RUNNING')
            campaign_path = output / 'campaign.json'
            campaign_path.write_text(json.dumps(campaign, indent=2) + '\n', encoding='utf-8')
            config = Path(temp) / 'pytest.ini'
            # Allow repository test helpers such as tests.session_interaction
            # without adding src, where the application packages live.
            declared = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))
            markers = declared['tool']['pytest']['ini_options'].get('markers', [])
            config.write_text('[pytest]\nasyncio_mode=auto\nasyncio_default_fixture_loop_scope=function\n'
                              + f'pythonpath="{ROOT.as_posix()}"\n'
                              + 'markers=\n' + ''.join('    ' + marker + '\n' for marker in markers), encoding='utf-8')
            command = [sys.executable, '-I', '-u', '-m', 'pytest', '-c', str(config),
                       '--rootdir=' + str(ROOT), '--confcutdir=' + str(ROOT / 'tests'),
                       *[str(ROOT / p) for p in selected], '-v', '--tb=short',
                       '--continue-on-collection-errors',  # One file cannot hide the others.
                       '-o', f'faulthandler_timeout={TEST_LIMIT_SECONDS}',
                       '-o', 'faulthandler_exit_on_timeout=true']
            exit_code, stuck = run_to_the_end(command, progress=Path(temp) / 'progress.ndjson',
                                              reports=output, cwd=temp)
            after = input_hashes()
            changed = sorted(path for path in before.keys() | after.keys()
                             if before.get(path) != after.get(path))
            campaign.update(ended_at=datetime.now(timezone.utc).isoformat(),
                            command=command, exit_code=exit_code, stuck_tests=stuck,
                            changed_inputs=changed,
                            status='INPUTS_CHANGED' if changed else 'PASS' if exit_code == 0 else 'FAIL')
            campaign_path.write_text(json.dumps(campaign, indent=2) + '\n', encoding='utf-8')
            raise SystemExit(exit_code or (2 if changed else 0))


if __name__ == '__main__':
    main()
