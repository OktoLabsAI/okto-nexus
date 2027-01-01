"""Bounded local inspection, without starting processes or creating state files."""
from __future__ import annotations

import errno
from importlib.metadata import version
import json
from pathlib import Path
import re
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener

from ....domain.service_lifecycle import SERVICE_PROTOCOL_REVISION
from .identity import server_instance_id
from .locking import ExclusiveFileLock, LockBusy


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _no_free_port(error: Exception) -> bool:
    """This computer had no port for the connection, so nothing was sent."""
    return getattr(getattr(error, 'reason', None), 'errno', None) in {errno.EADDRNOTAVAIL, errno.EADDRINUSE}


def open_when_port_is_free(opener, request, *, timeout: float):
    """Programs that open many connections can use all ports of a computer for some seconds."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            return opener.open(request, timeout=max(.01, deadline - time.monotonic()))
        except URLError as error:
            if not _no_free_port(error) or time.monotonic() + .1 >= deadline:
                raise
        time.sleep(.1)


def _observation_failure(error: Exception) -> tuple[str, bool]:
    # HTTPError is also a URLError. An HTTP refusal, malformed document or
    # unknown OS failure is not evidence of a transient transport interruption.
    if isinstance(error, HTTPError):
        return 'http_response', False
    if isinstance(error, (ValueError, AttributeError)):
        return 'invalid_response', False
    cause = error.reason if isinstance(error, URLError) else error
    if isinstance(cause, (TimeoutError, ConnectionError)) or _no_free_port(error):
        return 'transient_transport', True
    return 'unclassified_transport', False


def _owner_hint(metadata: dict, identity: str) -> dict | None:
    pid, generation = metadata.get('pid'), metadata.get('generation')
    if (type(pid) is int and pid > 0 and isinstance(generation, str)
            and re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', generation)):
        return {'instance_id': identity, 'pid': pid, 'generation': generation}
    return None


def _held(path: Path) -> bool | None:
    guard = ExclusiveFileLock(path)
    try:
        guard.acquire(create=False)
    except FileNotFoundError:
        return False
    except LockBusy:
        return True
    except OSError:
        return None
    else:
        guard.release()
        return False


def inspect_local_server(*, home: Path, database: Path, host: str, port: int,
                         timeout: float = 2.0) -> dict:
    home, database = home.resolve(), database.resolve()
    result = {'component': 'server', 'instance_id': server_instance_id(home, database),
              'installed_version': version('okto-nexus'), 'active_version': None,
              'generation': None, 'state': 'unknown', 'ready_for_queries': False,
              'work_state': 'not_checked', 'reason': None, 'next_action': None,
              'effective_configuration': {'home': str(home), 'database': str(database),
                                          'bind_host': host, 'port': port}}
    guards = [_held(home / 'nexus.serve.guard'),
              _held(database.with_name(database.name + '.serve.guard'))]
    try:
        metadata = json.loads((home / 'nexus.serve.lock').read_text(encoding='utf-8'))
        if not isinstance(metadata, dict):
            metadata = {}
    except FileNotFoundError:
        metadata = {}
    except (OSError, ValueError):
        return {**result, 'reason': 'INSTANCE_METADATA_UNAVAILABLE',
                'next_action': 'Inspect permissions and the existing foreground instance.'}
    if guards == [False, False] and (not metadata or metadata.get('lock_version') == 2):
        return {**result, 'state': 'stopped', 'reason': 'NO_SERVICE_OWNER',
                'next_action': 'Start the configured instance explicitly. Runtime work has not been inspected.'}
    if guards != [True, True]:
        return {**result, 'reason': 'INSTANCE_OWNERSHIP_UNCONFIRMED',
                'next_action': 'Inspect the existing owner; do not start a competing instance.'}
    if host not in {'127.0.0.1', 'localhost', '0.0.0.0', '::', '::1'}:
        return {**result, 'reason': 'LOCAL_CONTROL_UNAVAILABLE',
                'next_action': 'This bind has no loopback control address; inspect the foreground service.'}
    address = '[::1]' if host in {'::', '::1'} else '127.0.0.1'
    endpoint = f'http://{address}:{port}/api/v1/service'
    try:
        opener = build_opener(ProxyHandler({}), NoRedirect())
        with open_when_port_is_free(opener, endpoint, timeout=timeout) as response:
            # No unbounded or secret-bearing body is surfaced in a diagnostic.
            payload = response.read(32769)
            if len(payload) > 32768:
                raise ValueError('Oversized readiness response')
            document = json.loads(payload)
            data = document.get('data') if document.get('ok') is True else None
            if not isinstance(data, dict):
                raise ValueError('Invalid readiness envelope')
    except (HTTPError, URLError, TimeoutError, OSError, ValueError, AttributeError) as error:
        kind, retryable = _observation_failure(error)
        return {**result, 'state': 'degraded', 'reason': 'SERVICE_UNREACHABLE',
                'observation_error': kind, 'observation_retryable': retryable,
                # Guard metadata is only an anchor for a subsequent canonical
                # inspection; it never proves readiness or permits dispatch.
                'observed_owner': _owner_hint(metadata, result['instance_id']),
                'next_action': 'Inspect startup/transport diagnostics for this instance; no process was started.'}
    # A child holds the guards before publishing metadata; startup may complete
    # while this HTTP request is in flight. Re-correlate after the response so
    # an initial absent/old diagnostic record cannot reject the actual owner.
    previous = metadata
    try:
        metadata = json.loads((home / 'nexus.serve.lock').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        metadata = {}
    if not isinstance(metadata, dict):
        metadata = {}
    after = [_held(home / 'nexus.serve.guard'),
             _held(database.with_name(database.name + '.serve.guard'))]
    if after != [True, True] or not metadata.get('generation'):
        return {**result, 'reason': 'INSTANCE_OWNERSHIP_UNCONFIRMED',
            'next_action': 'The owner changed during inspection; observe the same initialization again.'}
    if (metadata != previous and (data.get('generation') != metadata.get('generation')
                                 or data.get('pid') != metadata.get('pid'))):
        return {**result, 'reason': 'INSTANCE_OWNERSHIP_UNCONFIRMED',
            'next_action': 'The owner changed during inspection; observe the current generation again.'}
    if (data.get('instance_id') != result['instance_id'] or not metadata.get('generation')
            or data.get('generation') != metadata['generation']
            or data.get('pid') != metadata.get('pid')
            or data.get('component') != 'server'):
        return {**result, 'state': 'failed', 'reason': 'INSTANCE_MISMATCH',
                'next_action': 'The endpoint does not prove ownership of this configured instance.'}
    same_protocol = data.get('protocol_revision') == SERVICE_PROTOCOL_REVISION
    if (not same_protocol
            or data.get('active_version') != result['installed_version']):
        return {**result, 'state': 'degraded', 'active_version': data.get('active_version'),
                'generation': data.get('generation'), 'pid': data.get('pid'),
                'protocol_revision': data.get('protocol_revision'), 'reason': 'VERSION_INCOMPATIBLE',
                'next_action': 'Another version of Nexus still runs. ' + (
                    'Stop it with service stop, then start this version.' if same_protocol else
                    'This version cannot stop it: use the service stop of that version.')}
    allowed = {'component', 'instance_id', 'generation', 'active_version', 'pid', 'supervisor',
               'state', 'ready_for_queries', 'storage_initialized', 'admission',
               'reason', 'next_action', 'protocol_revision', 'shutdown'}
    if (data.get('state') not in {'starting', 'ready', 'degraded', 'stopping', 'failed'}
            or type(data.get('ready_for_queries')) is not bool):
        return {**result, 'state': 'failed', 'reason': 'INVALID_READINESS',
                'next_action': 'Inspect the active service protocol.'}
    return {**result, **{key: data[key] for key in allowed if key in data}}
