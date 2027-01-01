import errno
import io
import json
from types import SimpleNamespace
from urllib.error import HTTPError, URLError

import pytest

from okto_nexus.adapters.outbound.participant_client import ParticipantHTTP
from okto_nexus.adapters.outbound.terminal_http import LocalOperatorHTTP
from okto_nexus.application.terminal_connection import ConnectionError


@pytest.mark.parametrize('fault', ['invalid_json', 'oversized', 'lost_body', 'malformed_error'])
def test_mutating_response_failure_remains_uncertain(fault):
    http = LocalOperatorHTTP(host='127.0.0.1', port=8202)
    if fault == 'invalid_json':
        response = io.BytesIO(b'not json')
    elif fault == 'oversized':
        response = io.BytesIO(b' ' * 1048577)
    elif fault == 'lost_body':
        class Lost(io.BytesIO):
            def read(self, count):
                raise OSError('interrupted')
        response = Lost()
    else:
        response = HTTPError(http.base, 409, 'malformed', {}, io.BytesIO(b'{"error":[]}'))
    def open_response(*args, **kwargs):
        if isinstance(response, HTTPError):
            raise response
        return response
    http.opener = SimpleNamespace(open=open_response)
    with pytest.raises(ConnectionError) as failure:
        http('POST', '/api/v1/runtime-management/connections/setup:finish', {})
    assert failure.value.possible_effect


def test_canonical_missing_receipt_preserves_stage_without_replay():
    http = LocalOperatorHTTP(host='::1', port=8202)
    calls = []
    def failed(request, **kwargs):
        calls.append(request)
        value = {'error': {'code': 'NOT_FOUND', 'message': 'No commit', 'stage': 'connection.setup_commit'}}
        raise HTTPError(http.base, 404, 'not found', {}, io.BytesIO(json.dumps(value).encode()))
    http.opener = SimpleNamespace(open=failed)
    with pytest.raises(ConnectionError) as failure:
        http('POST', '/api/v1/runtime-management/connections/setup:recover', {})
    assert (failure.value.code, failure.value.stage) == ('NOT_FOUND', 'connection.setup_commit')
    assert len(calls) == 1 and calls[0].full_url.startswith('http://[::1]:8202/')
    assert calls[0].get_header('X-nexus-ui') == '1'
    assert calls[0].get_header('Authorization') is None


def test_remote_address_is_not_treated_as_a_local_operator():
    with pytest.raises(ConnectionError, match='loopback'):
        LocalOperatorHTTP(host='example.test', port=8202)


def test_work_transport_fits_the_servers_bounded_output_after_json_escaping():
    value = {'result': {'output_text': '\x00' * 1048576}}
    raw = json.dumps(value).encode('utf-8')
    assert len(raw) > 6 * 1048576
    http = LocalOperatorHTTP(host='127.0.0.1', port=8202, max_response_bytes=8 * 1048576)
    http.opener = SimpleNamespace(open=lambda *args, **kwargs: io.BytesIO(raw))
    assert http('GET', '/api/v1/runtime-management/runtime/operations/operation') == value


@pytest.mark.parametrize('method', ['GET', 'POST'])
def test_a_moment_without_a_free_port_is_no_unreachable_server(method):
    http = LocalOperatorHTTP(host='127.0.0.1', port=8202)
    answers = [URLError(OSError(errno.EADDRNOTAVAIL, 'no port')), URLError(OSError(errno.EADDRNOTAVAIL, 'no port')),
               io.BytesIO(b'{"done": true}')]
    def open_response(*args, **kwargs):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer
    http.opener = SimpleNamespace(open=open_response)
    assert http(method, '/api/v1/settings', {}) == {'done': True}


def test_the_check_of_a_participant_waits_for_a_free_port_too():
    http = ParticipantHTTP('http://127.0.0.1:8202', 'nxs_' + 'a' * 48, 'agent')
    answers = [URLError(OSError(errno.EADDRNOTAVAIL, 'no port')), HTTPError('', 403, '', {}, io.BytesIO(b'{}'))]
    def open_response(*args, **kwargs):
        raise answers.pop(0)
    http.opener = SimpleNamespace(open=open_response)
    with pytest.raises(ConnectionError) as failure:
        http.context('workspace')
    assert failure.value.code == 'REQUEST_REFUSED'


@pytest.mark.parametrize('error', [ConnectionRefusedError(errno.ECONNREFUSED, 'refused'),
                                   ConnectionResetError(errno.ECONNRESET, 'reset')])
def test_a_request_that_the_server_could_have_is_sent_once(error):
    http = LocalOperatorHTTP(host='127.0.0.1', port=8202)
    calls = []
    def open_response(*args, **kwargs):
        calls.append(args)
        raise URLError(error)
    http.opener = SimpleNamespace(open=open_response)
    with pytest.raises(ConnectionError) as failure:
        http('POST', '/api/v1/settings', {})
    assert failure.value.possible_effect and len(calls) == 1
