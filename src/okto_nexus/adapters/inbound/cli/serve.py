"""`okto-nexus serve` - the single-process HTTP runtime (spec S1, C3).

Fail-closed bootstrap order (FR1):

1. parse serve flags (``--port``/``--host``/``--project-root``); remaining
   flags go through the standard fail-closed ``load_config`` parser
2. resolve configuration and acquire OS exclusion for the canonical home/database
3. ``bootstrap`` (connections -> migrations -> repos), while retaining exclusion
4. remote dashboard uses a separately configured human operator account
5. uvicorn serves /mcp + /api/v1 + the dashboard root

The HTTP extra is optional: a missing FastAPI/uvicorn aborts with an install
hint instead of a traceback.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Mapping

from ....config import EMBEDDING_MODE_LOCAL
from ....domain.server_origin import reachable_host
from ....errors import ErrorCode, OktoNexusError

DEFAULT_PORT = 8202
DEFAULT_HOST = "0.0.0.0"

#: Upper bound (seconds) on uvicorn's graceful shutdown wait. Long-lived
#: connections - the dashboard SSE feed and MCP streamable clients - never
#: complete on their own, so without a ceiling CTRL+C hangs "finalizing" until
#: the operator kills the terminal. The SSE generator self-exits on
#: ``server.should_exit`` (see http/stream.py), so this is only the backstop
#: for any other wedged connection, never the common path.
GRACEFUL_SHUTDOWN_SECONDS = 5.0

_PORT_ENV = "OKTO_NEXUS_PORT"
_HOST_ENV = "OKTO_NEXUS_HOST"
_LOG_LEVEL_ENV = "OKTO_NEXUS_LOG_LEVEL"

#: Default console verbosity: WARNING, so a normal serve shows only warnings and
#: errors. The operator opts into the chatty INFO/DEBUG (uvicorn access logs and
#: the ML/HTTP libraries during model load) with ``--log-level`` or the
#: ``OKTO_NEXUS_LOG_LEVEL`` env var.
DEFAULT_LOG_LEVEL = "warning"
_VALID_LOG_LEVELS = ("critical", "error", "warning", "info", "debug", "trace")


def _split_serve_args(
    args: list[str], env: Mapping[str, str]
) -> tuple[int, str, str, str, list[str]]:
    """Extract serve-specific flags; return (port, host, project_root,
    log_level, rest).

    ``rest`` is handed to ``load_config`` untouched, so every existing
    ``--home``/``--db-path``/TTL flag keeps working on the serve command.
    """
    port_raw = env.get(_PORT_ENV)
    host = env.get(_HOST_ENV) or DEFAULT_HOST
    project_root = "."
    log_level = env.get(_LOG_LEVEL_ENV) or DEFAULT_LOG_LEVEL
    rest: list[str] = []

    i = 0
    while i < len(args):
        token = args[i]
        flag, _, inline = token.partition("=")
        if flag in ("--port", "--host", "--project-root", "--log-level"):
            if inline:
                value = inline
            else:
                if i + 1 >= len(args):
                    raise OktoNexusError(
                        ErrorCode.CONFIG_ERROR,
                        f"Missing value for flag {flag!r}",
                        {"flag": flag},
                    )
                value = args[i + 1]
                i += 1
            if flag == "--port":
                port_raw = value
            elif flag == "--host":
                host = value
            elif flag == "--project-root":
                project_root = value
            else:
                log_level = value
        else:
            rest.append(token)
        i += 1

    if port_raw is None:
        port = DEFAULT_PORT
    else:
        try:
            port = int(str(port_raw).strip())
            if not (0 < port < 65536):
                raise ValueError
        except (TypeError, ValueError):
            raise OktoNexusError(
                ErrorCode.CONFIG_ERROR,
                f"Invalid port: {port_raw!r} (expected 1-65535).",
                {"port": port_raw},
            ) from None

    log_level = str(log_level).strip().lower()
    if log_level not in _VALID_LOG_LEVELS:
        raise OktoNexusError(
            ErrorCode.CONFIG_ERROR,
            f"Invalid log level: {log_level!r} (expected one of "
            f"{', '.join(_VALID_LOG_LEVELS)}).",
            {"log_level": log_level},
        )
    return port, host, project_root, log_level, rest


def _mcp_json_snippet(host: str, port: int, api_key: str) -> str:
    return json.dumps(
        {
            "mcpServers": {
                "okto-nexus": {
                    "url": f"http://{reachable_host(host)}:{port}/mcp",
                    "headers": {"Authorization": f"Bearer {api_key}"},
                }
            }
        },
        indent=2,
    )


#: For the help of the commands that accept these options too.
ALSO_SERVE_OPTIONS = "The options of `okto-nexus serve` work here too, for example --home, --host and --port."
ALSO_SETTINGS = "The settings of `okto-nexus serve --help` work here too, for example --home."

SERVE_USAGE = """\
okto-nexus serve - start the HTTP hub (MCP + REST + dashboard)

Usage:
  okto-nexus serve [options]

By default Nexus listens on all IPv4 interfaces (0.0.0.0:8202).
Data lives in ~/.okto_nexus. Open http://127.0.0.1:8202 on this computer.
Other computers cannot open the dashboard. To allow them, set a user name and
a password in Advanced > System settings and clear "Open Nexus only on this
computer" there. MCP and Connector clients use agent API keys.

Options:
  --port N            Port to listen on (default 8202; env OKTO_NEXUS_PORT)
  --host ADDR         Bind address (default 0.0.0.0; env OKTO_NEXUS_HOST).
                      Use 127.0.0.1 for loopback-only access.
  --dashboard-local-only true|false
                      Open the dashboard only on this computer (default true).
                      It replaces the choice in System settings.
  --machine-port N    Port for the computers that you connect (default 8210;
                      env OKTO_NEXUS_MACHINE_PORT)
  --machine-host ADDR Address of that port (default 0.0.0.0;
                      env OKTO_NEXUS_MACHINE_HOST)
  --project-root P    Workspace the dashboard opens scoped to (default: .)
  --home P            Data directory (default ~/.okto_nexus)
  --db-path P         SQLite file (default {home}/nexus.db)
  --harness-root P    Approve an absolute installation root for passive
                      Core discovery (repeat for each trusted directory)
  --pi-install-root P  Pi installation directory containing releases/
  --pi-node P        Absolute Node executable; required with --pi-install-root
  --trust-mode M      open | strict
  --runtime-update-policy P
                      review | follow (default review; env
                      OKTO_NEXUS_RUNTIME_UPDATE_POLICY). follow adopts a
                      newer runtime build under an approved installation.
  --runtime-handoff-auto-claim-enabled true|false
                      Startup rollout gate (default true); agent opt-in and
                      execution grants are also required. Off preserves recovery.
  --runtime-session-interaction-enabled true|false
                      Enable exact-session input dispatch at startup (default false).
  --log-level L       Console verbosity: critical|error|warning|info|debug|
                      trace (default warning; env OKTO_NEXUS_LOG_LEVEL). Only
                      warnings/errors show unless raised to info or higher.
  -h, --help          Show this help

Other settings, which docs/reference.md explains. An unknown option is an error.
"""


def _other_settings() -> str:
    """The settings that SERVE_USAGE does not explain. A list by hand would miss the next one."""
    from ....config import (_BOOL_FIELDS, _ENUM_FIELDS, _FLOAT_FIELDS, _INT_FIELDS,
                            _PATH_FIELDS, _STRING_FIELDS)

    lines = []
    for fields, value in ((_PATH_FIELDS, "P"), (_BOOL_FIELDS, "true|false"), (_ENUM_FIELDS, None),
                          (_FLOAT_FIELDS, "N"), (_INT_FIELDS, "N"), (_STRING_FIELDS, "TEXT")):
        for _env, flag, *rest in fields.values():
            if f"  {flag} " in SERVE_USAGE:
                continue
            default = str(rest[0]).lower() if value == "true|false" else rest[0] if rest else None
            shown = value or "|".join(rest[1])
            lines.append(f"  {flag} {shown}" + (f" (default {'empty' if default == '' else default})" if rest else ""))
    return "\n".join(lines)


_BANNER_PATH = Path(__file__).parent / "banner.txt"


def _banner_version() -> str:
    """The installed Nexus and Core versions for the banner line."""
    import importlib.metadata

    try:
        nexus_version = importlib.metadata.version("okto-nexus")
    except importlib.metadata.PackageNotFoundError:
        nexus_version = "dev"
    try:
        core_version = importlib.metadata.version("okto-nexus-connector-core")
    except importlib.metadata.PackageNotFoundError:
        core_version = "not installed"
    return f"{nexus_version} ({core_version})"


def _print_banner() -> None:
    """Print the Okto Nexus ASCII banner to stderr (kept off stdout to
    avoid corrupting JSON pipes), followed by the installed version - the
    Pulse CLI pattern. Suppressed when ``OKTO_NEXUS_NO_BANNER`` is set or
    the banner file is missing."""
    if os.environ.get("OKTO_NEXUS_NO_BANNER"):
        return
    try:
        sys.stderr.write(_BANNER_PATH.read_text(encoding="utf-8"))
        sys.stderr.write("\n")
        sys.stderr.write(f"Version {_banner_version()}\n\n")
        sys.stderr.flush()
    except OSError:
        pass


#: Third-party loggers that flood the console at INFO - uvicorn's per-request
#: access log and the ML/HTTP stack chattering through the embedding model load
#: (download HEADs, "using cpu", session-manager start). Quieted to WARNING
#: unless the operator opts into >= info via --log-level.
_NOISY_LOGGERS = (
    "uvicorn",
    "uvicorn.error",
    "uvicorn.access",
    "httpx",
    "httpcore",
    "huggingface_hub",
    "transformers",
    "sentence_transformers",
    "filelock",
    "urllib3",
    "mcp",
    "asyncio",
)


def _configure_logging(level: str) -> None:
    """Apply the serve console verbosity. Default WARNING shows only warnings
    and errors; the operator raises it with ``--log-level info|debug|trace``.

    Besides the root level, this quiets the chatty ML/HTTP libraries that dump
    INFO while the embedding model loads and disables their progress bars - the
    library knobs are env-driven and read at import time, and the model loads
    lazily in the warm-up thread, so setting them here still takes effect."""
    import logging

    numeric = {
        "critical": logging.CRITICAL,
        "error": logging.ERROR,
        "warning": logging.WARNING,
        "info": logging.INFO,
        "debug": logging.DEBUG,
        "trace": logging.DEBUG,
    }.get(level, logging.WARNING)
    logging.getLogger().setLevel(numeric)

    verbose = level in ("info", "debug", "trace")
    floor = numeric if verbose else logging.WARNING
    for name in _NOISY_LOGGERS:
        logging.getLogger(name).setLevel(floor)
    if not verbose:
        os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")
        os.environ.setdefault("HF_HUB_VERBOSITY", "error")
        os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
        os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")


def _watch_ready(
    server: "object", host: str, port: int, embeddings_done: "object", service_log=None
) -> None:
    """Announce readiness ONLY once uvicorn flips ``started`` - which by
    construction means the lifespan completed (the MCP session manager is
    running) AND the socket is accepting connections. Pulse's
    ``_log_ready_servers`` grammar.

    The final "ready" line waits on ``embeddings_done`` so completion is never
    announced before the embedding warm-up resolves (the warm-up thread sets
    the event immediately when there is nothing to load)."""
    import time

    while not getattr(server, "started", False):
        if getattr(server, "should_exit", False):
            return
        time.sleep(0.1)
    if service_log is not None:
        service_log.write('READY_FOR_QUERIES', state='READY')
    print(
        f"[okto-nexus] MCP Server initialized successfully - "
        f"http://{reachable_host(host)}:{port}/mcp",
        file=sys.stderr,
    )
    print(
        f"[okto-nexus] API Server initialized successfully - "
        f"http://{reachable_host(host)}:{port}/api/v1",
        file=sys.stderr,
    )
    print(
        f"[okto-nexus] Dashboard initialized successfully - "
        f"http://{reachable_host(host)}:{port}",
        file=sys.stderr,
    )
    # Hold "ready" until the embedding warm-up resolves; bail out promptly if
    # the operator CTRL+C's during a long first-run model download.
    while not embeddings_done.wait(timeout=0.5):
        if getattr(server, "should_exit", False):
            return
    print(
        "[okto-nexus] Startup complete - Okto Nexus is ready",
        file=sys.stderr,
    )


def _reap_live_harness_sessions(deps: "object") -> int:
    """Fallback session close after ASGI shutdown.

    Native creation already establishes Windows Job or Linux guardian ownership.
    This loop handles observable close; owner SIGKILL cleanup belongs to those
    birth-owned resources, not a cached PID scanner. Attach is never terminated.
    A global shutdown budget remains a separate lifecycle gate.
    """
    supervisor = getattr(deps, "harness_supervisor", None)
    if supervisor is None:
        return 0
    sessions = supervisor.list_live()
    for session in sessions:
        try:
            supervisor.close(session.session_id)
        except Exception as exc:  # noqa: BLE001 - best-effort: shutdown must never hang or fail here
            print(
                f"[okto-nexus] failed to reap harness session "
                f"{session.session_id!r} on shutdown "
                f"({type(exc).__name__}: {exc})",
                file=sys.stderr,
            )
    return len(sessions)


#: Env var overriding the harness-orphan-watchdog's poll interval (seconds).
#: Undocumented in ``SERVE_USAGE`` deliberately - this is a test/ops knob
#: for the watchdog's own detection-latency-vs-overhead trade-off (see
#: ``harness_orphan_watchdog.DEFAULT_POLL_INTERVAL_S``), not a supported
#: end-user setting.
_WATCHDOG_POLL_INTERVAL_ENV = "OKTO_NEXUS_HARNESS_WATCHDOG_POLL_INTERVAL_S"

_WATCHDOG_MODULE = "okto_nexus.adapters.inbound.cli.harness_orphan_watchdog"


def _spawn_harness_orphan_watchdog(env: Mapping[str, str]) -> object | None:
    """Compatibility hook: birth-owned adapters no longer launch a PID scanner.

    Windows Job objects and Linux per-connection subreapers own native children
    from creation. Attach never owns the external operator process.
    """
    return None


def _stop_harness_orphan_watchdog(watchdog: "object | None") -> None:
    """Explicitly stop the watchdog on every path THIS process can still run
    code on (clean exit, SIGINT, SIGTERM - the same three ``_reap_live_
    harness_sessions`` above already covers). Only the SIGKILL path this
    watchdog exists for skips this call entirely (by definition - see the
    module top), in which case the watchdog's own bounded self-reap loop
    (``run_watchdog`` in ``harness_orphan_watchdog.py``) is what notices
    and stops it instead. Best-effort and never raises: a watchdog that
    fails to stop promptly here is, at worst, a few seconds of an idle
    polling loop that self-terminates on its own the moment it next
    observes ``os.getppid() != this process's pid`` - not a hang, and
    never allowed to become one.
    """
    if watchdog is None:
        return
    import signal
    import subprocess

    if watchdog.poll() is not None:
        return
    try:
        watchdog.send_signal(signal.SIGTERM)
    except OSError:
        return
    try:
        watchdog.wait(timeout=2.0)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        watchdog.kill()
        watchdog.wait(timeout=2.0)
    except (OSError, subprocess.TimeoutExpired):
        pass


def _warm_embeddings(deps: "object", done_event: "object") -> None:
    """Eagerly load the local embedding model at startup (mirrors the Pulse KG
    warm-up) so the model is hot BEFORE the first message/search and the
    operator sees it come up - instead of the model lazy-loading silently on
    the first request.

    No-op for off/stub or a degraded local (the extra is absent and generation
    fell back to the stub). Best-effort: a warm-up failure is logged and
    swallowed so the serve stays up and the model lazy-loads on first use.
    Runs on a daemon thread so model load (and a possible first-run download)
    never blocks the serve from accepting connections. ALWAYS signals
    ``done_event`` on exit (no-op, success or failure) so the readiness watcher
    never blocks waiting for the model."""
    import time

    try:
        embedding = getattr(deps, "embedding", None)
        provider = getattr(embedding, "provider", None)
        if embedding is None or provider is None:
            return
        if embedding.mode != EMBEDDING_MODE_LOCAL or embedding.degraded:
            return
        print(
            f"[okto-nexus] Loading embedding model {provider.model} "
            f"(first run may download the model) ...",
            file=sys.stderr,
        )
        started = time.monotonic()
        try:
            provider.encode("warmup")  # forces the lazy load + one forward pass
        except Exception as exc:  # noqa: BLE001 - warm-up must never crash serve
            print(
                f"[okto-nexus] Embedding model warm-up FAILED "
                f"({type(exc).__name__}: {exc}); it will lazy-load on first use.",
                file=sys.stderr,
            )
            return
        print(
            f"[okto-nexus] Embedding model loaded: {provider.model} "
            f"({time.monotonic() - started:.1f}s)",
            file=sys.stderr,
        )
    finally:
        done_event.set()


def _bind_failure_code(error: BaseException) -> str | None:
    """Classify the listener failure without retaining exception text.

    Uvicorn converts create_server's OSError to SystemExit while preserving
    the exception context. Unrelated startup failures must remain unrelated.
    """
    import errno

    cause = error.__context__ if isinstance(error, SystemExit) else error
    if not isinstance(cause, OSError):
        return None
    trace = cause.__traceback__
    while trace is not None:
        frame = trace.tb_frame
        if (frame.f_code.co_name == 'create_server'
                and frame.f_globals.get('__name__', '').startswith('asyncio.')):
            break
        trace = trace.tb_next
    if trace is None:
        return None
    number = cause.errno
    if number in {errno.EADDRINUSE, 10048}:
        return 'PORT_IN_USE'
    if number in {errno.EADDRNOTAVAIL, errno.EACCES, 10049, 10013}:
        return 'BIND_FAILED'
    return None


def run_serve(args: list[str], env: Mapping[str, str] | None = None, *,
              acquired_lock=None, supervisor: str = 'foreground', settings_pinned_fields=None,
              settings_provenance_legacy=False) -> int:
    """Console entry for the ``serve`` subcommand. Returns an exit code."""
    env = dict(env if env is not None else os.environ)

    if any(token in ("-h", "--help") for token in args):
        print(SERVE_USAGE + _other_settings())
        return 0

    _print_banner()

    try:
        import uvicorn  # noqa: F401 - probe the optional extra first
        from fastapi import FastAPI  # noqa: F401
    except ImportError:
        print(
            "[okto-nexus] `serve` needs the HTTP extra. Install it with: "
            "pip install 'okto-nexus[serve]'",
            file=sys.stderr,
        )
        return 1

    import threading

    from okto_nexus.bootstrap.dependencies import bootstrap, maybe_auto_prune
    from ....domain.ids import resolve_workspace_id
    from ..http.app import build_app
    from ..http.lock import ServeLock

    try:
        port, host, project_root, log_level, rest = _split_serve_args(
            list(args), env
        )
        _configure_logging(log_level)
        from ....bootstrap.local_discovery import split_discovery_args
        discovery, rest = split_discovery_args(rest)
        from ....config import load_config
        config = load_config(env, rest)
        if settings_pinned_fields is not None:
            # Service arguments freeze every value; only the saved original
            # choices are pins. Direct foreground CLI/env keeps its provenance.
            config._explicit_fields = frozenset(settings_pinned_fields)
        elif supervisor != 'foreground':
            # Old frozen contexts cannot distinguish default arguments from
            # explicit choices. Preserve their prior stored-override semantics;
            # this ambiguity cannot authorize onboarding policy initialization.
            config._explicit_fields = frozenset()
            settings_provenance_legacy = True
        config._legacy_settings_provenance = settings_provenance_legacy
    except OktoNexusError as exc:
        print(
            f"[okto-nexus] serve bootstrap failed: {exc.code}: {exc.message}",
            file=sys.stderr,
        )
        return 1

    from ...outbound.service_manager.local import launch_exclusion
    from ...outbound.service_manager.locking import LockBusy
    lock = acquired_lock or ServeLock(config.home_dir, db_path=config.db_path)
    try:
        if acquired_lock is None:
            config.home_dir.mkdir(parents=True, exist_ok=True)
            config.db_path.parent.mkdir(parents=True, exist_ok=True)
            with launch_exclusion(config.home_dir.resolve(), config.db_path.resolve()):
                if ((config.home_dir / 'service-installation.json').exists()
                        or config.db_path.with_name(config.db_path.name + '.service-installation.json').exists()):
                    print('[okto-nexus] This instance has an installed supervisor. Use service start '
                          'or uninstall the user integration before foreground startup.', file=sys.stderr)
                    return 1
                lock.acquire()
        elif (not lock.owned or lock.home_dir != config.home_dir.resolve()
              or lock.db_path != config.db_path.resolve()):
            raise ValueError('The supplied service owner does not match the configuration')
    except OktoNexusError as exc:
        print(f"[okto-nexus] {exc.message}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"[okto-nexus] Cannot acquire Server instance exclusion: {exc}", file=sys.stderr)
        return 1
    except LockBusy:
        print('[okto-nexus] Another lifecycle operation is selecting this instance; retry after it completes.', file=sys.stderr)
        return 1

    service_log = None
    shutdown_state = 'UNCONFIRMED'
    clean_exit = False
    run_marker = False
    try:
        from ...outbound.service_manager.context import CONTEXT_NAME, atomic_json, read_json
        from ....service_environment import verify_context
        try:
            recorded = read_json(config.home_dir / CONTEXT_NAME)
        except FileNotFoundError:
            recorded = {}
        try:
            verify_context(recorded)
        except (OSError, ValueError) as error:
            print(f'[okto-nexus] Service environment is unavailable: {error}', file=sys.stderr)
            return 1
        from ...outbound.service_manager.identity import server_instance_id
        run_document = {'revision': 1, 'instance_id': server_instance_id(config.home_dir, config.db_path),
            'generation': lock.generation}
        atomic_json(config.home_dir / 'service-run.json', {**run_document, 'state': 'starting'})
        run_marker = True
        from ...outbound.service_manager.logs import ServiceLog
        try:
            service_log = ServiceLog(config.home_dir, generation=lock.generation, supervisor=supervisor)
            service_log.write('STARTING', state='STARTING')
        except OSError:
            print('[okto-nexus] LOG_UNAVAILABLE: service diagnostics could not be opened.', file=sys.stderr)
        from nexus_connector_core.open_files import allow_many_open_files
        allow_many_open_files()  # Every session needs several of them, and a macOS terminal gives 256.
        try:
            deps = bootstrap(env, rest)
            deps.config._explicit_fields = config._explicit_fields
            deps.config._legacy_settings_provenance = config._legacy_settings_provenance
            deps.local_discovery = discovery
        except OktoNexusError as exc:
            if service_log is not None:
                service_log.write('BOOTSTRAP_FAILED', error_code=exc.code)
            print(f"[okto-nexus] serve bootstrap failed: {exc.code}: {exc.message}", file=sys.stderr)
            return 1
        maybe_auto_prune(deps)

        local_open = host in ("127.0.0.1", "localhost", "::1")

        try:
            default_workspace = resolve_workspace_id(project_root)
        except OktoNexusError:
            default_workspace = None  # dashboard falls back to "all workspaces"

        app = build_app(deps, lock=lock, runtime_owner_api_url=f"http://{reachable_host(host)}:{port}",
                        bind_host=host, bind_port=port, release_lock=False)
        app.state.default_workspace_id = default_workspace
        app.state.project_root = project_root
        app.state.service_supervisor = supervisor
        # Trust actual loopback peers regardless of the listening address.
        # Remote humans use operator sessions; agent transports keep their keys.
        app.state.local_open = True
        if not local_open:
            # After build_app, the configuration has the choice of the person.
            pinned = "dashboard_local_only" in getattr(deps.config, "_explicit_fields", ())
            print(
                "[okto-nexus] The dashboard opens only on this computer. "
                + ("--dashboard-local-only or OKTO_NEXUS_DASHBOARD_LOCAL_ONLY demands it. " if pinned else
                   "Advanced > System settings can allow other computers. ")
                + "Agents on other computers use their API keys."
                if deps.config.dashboard_local_only else
                "[okto-nexus] Other computers can open the dashboard with the user name and the password of "
                "Advanced > System settings. Agents on other computers use their API keys.",
                file=sys.stderr,
            )

        from .runtime_server import RuntimeServer
        server = RuntimeServer(
            uvicorn.Config(
                app,
                host=host,
                port=port,
                proxy_headers=False,
                ws="wsproto",
                log_level=log_level,
                timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_SECONDS,
            )
        )
        # The SSE feed reads this to end its otherwise-infinite generator the
        # moment coordinated shutdown flips should_exit, so a dashboard never holds the
        # graceful-shutdown wait open (the "stuck finalizing" report).
        app.state.server = server
        # Warm the embedding model in the background (mirrors Pulse) so it is
        # hot before the first request; no-op unless embedding_mode=local with
        # the extra present. build_app already re-resolved deps.embedding from
        # the effective (override-applied) mode. The readiness watcher waits on
        # this event so the final "ready" line prints AFTER the model is loaded.
        embeddings_done = threading.Event()
        threading.Thread(
            target=_warm_embeddings, args=(deps, embeddings_done), daemon=True
        ).start()
        threading.Thread(
            target=_watch_ready,
            args=(server, host, port, embeddings_done, service_log),
            daemon=True,
        ).start()
        # Adapters establish ownership at native process birth. The compatibility
        # hook returns None; never launch the historical cached-PID scanner.
        watchdog = (_spawn_harness_orphan_watchdog(env)
                    if deps.config.feature_harness_integrations else None)
        try:
            try:
                server.run()
            except (SystemExit, OSError) as exc:
                code = _bind_failure_code(exc) if not server.started else None
                if code is None:
                    raise
                if service_log is not None:
                    service_log.write(code, state='STARTING')
                print(f'[okto-nexus] {code}: cannot bind the configured HTTP endpoint. '
                      'Inspect the selected address and port before explicitly retrying.',
                      file=sys.stderr)
                return 1
            except KeyboardInterrupt:
                # uvicorn already completed its graceful shutdown and
                # re-raised the captured CTRL+C (its signal-forwarding
                # contract). The work is DONE at this point - swallowing it
                # turns a scary multi-page traceback into the calm goodbye
                # the operator expects.
                print("[okto-nexus] Shutdown complete.", file=sys.stderr)
        finally:
            shutdown_owner = getattr(app.state, 'runtime_shutdown', None)
            if shutdown_owner is not None:
                from ...outbound.service_manager.context import atomic_json
                shutdown_state = shutdown_owner.status()['state']
                if service_log is not None:
                    service_log.write('SHUTDOWN_REPORTED', state=shutdown_state)
                try:
                    atomic_json(lock.home_dir / 'service-shutdown.json', {
                        'revision': 1, 'generation': lock.generation,
                        'state': shutdown_state})
                except OSError:
                    print('[okto-nexus] Shutdown receipt could not be persisted; '
                          'post-exit observation will remain unconfirmed.', file=sys.stderr)
            # EV-OPS-001: reap any harness session still live at this point
            # (server exiting - clean, SIGINT, or SIGTERM - while a session
            # was never explicitly closed) BEFORE the lock is released, so a
            # takeover by the next `serve` never races a still-tearing-down
            # child. See `_reap_live_harness_sessions`'s docstring for what
            # this does and does NOT cover (SIGKILL is NOT covered).
            reaped = _reap_live_harness_sessions(deps)
            if reaped:
                print(
                    f"[okto-nexus] reaped {reaped} live harness session(s) "
                    "on shutdown.",
                    file=sys.stderr,
                )
            # This process is about to exit normally - the watchdog's own
            # job (react to THIS process disappearing) is therefore already
            # moot; stop it explicitly rather than leaving it to notice on
            # its own next poll. See `_stop_harness_orphan_watchdog`.
            _stop_harness_orphan_watchdog(watchdog)
        clean_exit = True
        return 0
    except BaseException as exc:
        if service_log is not None:
            service_log.write('EXIT_FAILED', error_code=getattr(exc, 'code', ErrorCode.INTERNAL_ERROR.value))
        raise
    finally:
        if run_marker:
            try:
                atomic_json(config.home_dir / 'service-run.json', {**run_document,
                    'state': 'drained' if clean_exit and shutdown_state == 'DRAINED' else 'unconfirmed'})
            except OSError:
                print('[okto-nexus] Run completion could not be persisted; upgrade remains unconfirmed.', file=sys.stderr)
        if service_log is not None:
            service_log.write('SERVICE_EXIT', state=shutdown_state)
            service_log.close()
            if service_log.handler.failed:
                print('[okto-nexus] LOG_WRITE_UNCONFIRMED: some service diagnostics could not be persisted.', file=sys.stderr)
        if acquired_lock is None:
            lock.release()
