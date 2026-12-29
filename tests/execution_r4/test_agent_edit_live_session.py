"""An edit of an agent's description does not end its live session (#101)."""
import pytest
from nexus_connector_core import encode_r4_frame

from okto_nexus.adapters.outbound.sqlite.execution_agent_revisions import current_agent_revisions
from okto_nexus.application.agent_guard_carry import agent_edit
from okto_nexus.application.execution_binding_proposals import _agent_guard
from okto_nexus.application.execution_leases import ExecutionLeaseService
from okto_nexus.bootstrap.embedded_dispatch import _refusal_reason
from okto_nexus.bootstrap.execution_authority import build_execution_access
from okto_nexus.errors import ErrorCode, OktoNexusError
from test_session_containment_obligation import active_lease

DESCRIPTION = {'role': 'reviewer of the new team', 'tags': '["team-b"]', 'color': '#112233',
               'metadata': '{"display_name":"Renamed"}'}


def edit(deps, agent_id='subject', **fields):
    with deps.connection_factory.unit_of_work() as uow:
        with agent_edit(uow, agent_id) as result:
            for name, value in fields.items():
                uow.connection.execute(f'UPDATE agents SET {name}=? WHERE agent_id=?', (value, agent_id))
    return result.sessions_contained


def recorded(deps, opened):
    with deps.connection_factory.unit_of_work(write=False) as uow:
        return uow.connection.execute('SELECT source_guard_digest FROM execution_client_intents WHERE operation_id=?',
                                      (opened['operation_id'],)).fetchone()[0]


@pytest.mark.parametrize('fields', [{name: value} for name, value in DESCRIPTION.items()] + [DESCRIPTION],
                         ids=[*DESCRIPTION, 'all'])
def test_description_edit_keeps_the_live_session(tmp_path, monkeypatch, fields):
    with active_lease(tmp_path, monkeypatch) as (setup, ws, channel, opened, renewal):
        deps = setup[0]
        before = recorded(deps, opened)
        _, revisions, _ = current_agent_revisions(deps.connection_factory, agent_id='subject')
        assert edit(deps, **fields) == 0
        with deps.connection_factory.unit_of_work(write=False) as uow:
            current = _agent_guard(uow.connection, 'subject')
        assert recorded(deps, opened) == current != before
        assert current_agent_revisions(deps.connection_factory, agent_id='subject')[1] == revisions
        ws.send_text(encode_r4_frame(renewal).decode())
        granted = ws.receive_json()
        assert granted['type'] == 'lease.granted' and granted['lease_serial'] == 2


@pytest.mark.parametrize('fields', [{'permissions': '{"messages":{"send_direct":false}}'}, {'capabilities': '["review"]'},
    {'comm_scope': '{"outbound":["team-b"]}'}, {'role': 'reviewer', 'permissions': '{"messages":{"send_direct":false}}'}])
def test_authority_edit_still_contains_the_session_and_is_reported(tmp_path, monkeypatch, fields):
    with active_lease(tmp_path, monkeypatch) as (setup, ws, channel, opened, renewal):
        deps, app = setup[0], setup[1]
        assert edit(deps, **fields) == 1
        service = ExecutionLeaseService(factory=deps.connection_factory, access=build_execution_access(deps),
                                        fresh_publications=app.state.inventory_fresh_publications)
        with pytest.raises(OktoNexusError) as refused:
            service.issue(renewal, channel=channel)
        assert refused.value.code == ErrorCode.CONFLICT
        assert _refusal_reason(refused.value) == 'AGENT_AUTHORITY_CHANGED'


def test_older_authority_change_is_not_hidden_by_a_later_description_edit(tmp_path, monkeypatch):
    with active_lease(tmp_path, monkeypatch) as (setup, ws, channel, opened, renewal):
        deps = setup[0]
        with deps.connection_factory.unit_of_work() as uow:  # An edit outside the guarded path.
            uow.connection.execute("UPDATE agents SET capabilities='[\"review\"]' WHERE agent_id='subject'")
        edit(deps, role='renamed')
        ws.send_text(encode_r4_frame(renewal).decode())
        assert ws.receive_json()['type'] == 'lease.denied'


def test_edit_moves_the_guard_inside_delegated_and_queued_provenance(tmp_path, monkeypatch):
    with active_lease(tmp_path, monkeypatch) as (setup, *_):
        deps = setup[0]
        with deps.connection_factory.unit_of_work() as uow:
            guard = _agent_guard(uow.connection, 'subject')
            uow.connection.execute('UPDATE execution_client_intents SET actor_guard_digest=?',
                                   ('delegated:{"actor_guard":"' + guard + '","binding_id":"b"}',))
        edit(deps, role='renamed')
        with deps.connection_factory.unit_of_work(write=False) as uow:
            stored = uow.connection.execute('SELECT actor_guard_digest FROM execution_client_intents').fetchone()[0]
            assert stored == 'delegated:{"actor_guard":"' + _agent_guard(uow.connection, 'subject') + '","binding_id":"b"}'


def test_edit_of_an_unknown_or_disabled_agent_changes_no_provenance(tmp_path, monkeypatch):
    with active_lease(tmp_path, monkeypatch) as (setup, _, _, opened, _):
        deps, before = setup[0], recorded(setup[0], opened)
        assert before
        assert edit(deps, 'nobody', role='x') == 0
        assert edit(deps, is_active=0) == 1
        assert edit(deps, role='x') == 0
        assert recorded(deps, opened) == before


def test_refusal_reason_falls_back_to_the_error_code():
    assert _refusal_reason(OktoNexusError(ErrorCode.PERMISSION_DENIED, 'm', {})) == 'PERMISSION_DENIED'
