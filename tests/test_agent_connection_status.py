import sqlite3
from types import SimpleNamespace

import pytest

from okto_nexus.application.agent_connection_status import agent_connection_statuses


@pytest.fixture
def status_db():
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    conn.executescript('''
    CREATE TABLE agents(agent_id TEXT);
    CREATE TABLE agent_console_profiles(agent_id TEXT,answers_messages INTEGER,accepts_calls INTEGER);
    CREATE TABLE runtime_dispatcher_owner(owner_key TEXT,owner_id TEXT,lease_expires_at TEXT);
    INSERT INTO runtime_dispatcher_owner VALUES('dispatcher','local-owner','2026-10-05T12:00:40Z');
    CREATE TABLE execution_agent_recovery(server_id TEXT,executor_id TEXT,agent_id TEXT,generation INTEGER,state TEXT);
    CREATE TABLE agent_execution_policies(agent_id TEXT,execution_location TEXT);
    CREATE TABLE agent_runtime_overrides(agent_id TEXT,runtime_enabled INTEGER);
    CREATE TABLE runtime_policy_defaults(runtime_enabled INTEGER);
    CREATE TABLE execution_proposals(subject_agent_id TEXT,executor_id TEXT,expires_at TEXT,
      expected_revisions_json TEXT,status TEXT,created_at TEXT);
    CREATE TABLE approvals(approval_id TEXT,status TEXT);
    CREATE TABLE execution_executors(server_id TEXT,executor_id TEXT,registered_by_agent_id TEXT,
      kind TEXT,revoked_at TEXT,label TEXT,control_state TEXT,last_seen_at TEXT,generation INTEGER,owner_instance_id TEXT);
    CREATE TABLE execution_bindings(server_id TEXT,executor_id TEXT,binding_id TEXT,endpoint_id TEXT);
    CREATE TABLE agent_endpoints(endpoint_id TEXT,agent_id TEXT,enabled INTEGER,activation_state TEXT);
    CREATE TABLE execution_control_lanes(server_id TEXT,executor_id TEXT,binding_id TEXT,agent_id TEXT,
      state TEXT,expires_at TEXT,connection_generation INTEGER,connection_id TEXT);
    INSERT INTO agents VALUES('subject'),('unrelated');
    INSERT INTO runtime_policy_defaults VALUES(1);
    INSERT INTO agent_execution_policies VALUES('subject','remote');
    INSERT INTO execution_executors VALUES('server','host','subject','remote',NULL,'Office PC',
      'CONTROL_READY','2026-10-05T12:00:00Z',1,'connection');
    INSERT INTO execution_bindings VALUES('server','host','binding','endpoint');
    INSERT INTO agent_endpoints VALUES('endpoint','subject',1,'approved');
    INSERT INTO execution_control_lanes VALUES('server','host','binding','subject','ADMITTED',
      '2026-10-05T13:00:00Z',1,'connection');
    ''')
    yield SimpleNamespace(connection=conn)
    conn.close()


@pytest.mark.parametrize('change,expected', [
    ('', 'Connected'),
    ("UPDATE execution_executors SET control_state='RECOVERING'", 'Reconnecting'),
    ("UPDATE execution_executors SET control_state='DISCONNECTED'", 'Offline'),
    ("UPDATE execution_executors SET last_seen_at='2026-10-05T11:59:00Z'", 'Offline'),
    ("UPDATE execution_control_lanes SET state='DISCONNECTED'", 'Reconnecting'),
    ("UPDATE execution_control_lanes SET connection_generation=2", 'Reconnecting'),
    ("UPDATE execution_control_lanes SET expires_at='2026-10-05T11:59:00Z'", 'Reconnecting'),
    ("UPDATE agent_endpoints SET enabled=0", 'Reconnecting'),
    ("UPDATE agent_endpoints SET enabled=0,activation_state='revoked'", 'Revoked'),
    ("UPDATE execution_executors SET revoked_at='2026-10-05T12:00:00Z'", 'Offline'),
    ("INSERT INTO agent_runtime_overrides VALUES('subject',0)", 'MCP only'),
])
def test_remote_state_uses_live_agent_lane_not_activity(status_db, change, expected):
    if change:
        status_db.connection.execute(change)
    result = agent_connection_statuses(status_db, '2026-10-05T12:00:10Z')
    assert result['subject']['status'] == expected
    assert result['subject']['runtime_integrated'] is True
    assert result['unrelated'] == dict(location='local',status='Local',hosts=[],runtime_integrated=False)


def test_host_details_and_local_selection(status_db):
    result = agent_connection_statuses(status_db, '2026-10-05T12:00:10Z')['subject']
    assert result['hosts'][0]['label'] == 'Office PC'
    assert result['hosts'][0]['last_seen_at'] == '2026-10-05T12:00:00Z'
    status_db.connection.execute("UPDATE agent_execution_policies SET execution_location='local'")
    assert agent_connection_statuses(status_db, '2026-10-05T12:00:10Z')['subject'] == dict(location='local',status='Local',hosts=[],runtime_integrated=True)


@pytest.mark.parametrize('control_state,expected', [
    ('CONTROL_READY', 'Ready'), ('RECOVERING', 'Recovering'),
    ('DISCONNECTED', 'Offline'),
])
def test_local_runtime_state_is_visible_per_agent(status_db, control_state, expected):
    conn = status_db.connection
    conn.execute("UPDATE agent_execution_policies SET execution_location='local'")
    conn.execute("INSERT INTO execution_executors VALUES('server','embedded',NULL,'embedded',NULL,"
                 "'This computer',?,NULL,1,'local-owner')", (control_state,))
    conn.execute("INSERT INTO execution_bindings VALUES('server','embedded','local-binding','local-endpoint')")
    conn.execute("INSERT INTO agent_endpoints VALUES('local-endpoint','subject',1,'approved')")
    result = agent_connection_statuses(status_db, '2026-10-05T12:00:10Z')['subject']
    assert result['status'] == expected
    assert result['hosts'][0]['status'] == expected
    assert result['hosts'][0]['label'] == 'This computer'


def test_local_agent_without_a_binding_is_not_reported_as_recovering(status_db):
    conn = status_db.connection
    conn.execute("UPDATE agent_execution_policies SET execution_location='local'")
    conn.execute("INSERT INTO execution_executors VALUES('server','embedded',NULL,'embedded',NULL,"
                 "'This computer','RECOVERING',NULL,1,'local-owner')")
    assert agent_connection_statuses(status_db, '2026-10-05T12:00:10Z')['subject']['status'] == 'Not configured'


@pytest.mark.parametrize('change', [
    "UPDATE runtime_dispatcher_owner SET lease_expires_at='2026-10-05T12:00:10Z'",
    "UPDATE runtime_dispatcher_owner SET owner_id='replacement-owner'",
    'DELETE FROM runtime_dispatcher_owner',
])
@pytest.mark.parametrize('control_state', ['CONTROL_READY', 'RECOVERING'])
def test_local_status_cannot_outlive_its_exact_owner(status_db, change, control_state):
    from okto_nexus.application.agent_connection_status import connection_presence
    conn = status_db.connection
    conn.execute("UPDATE agent_execution_policies SET execution_location='local'")
    conn.execute("INSERT INTO execution_executors VALUES('server','embedded',NULL,'embedded',NULL,"
                 "'This computer',?,'2026-10-05T12:00:09Z',1,'local-owner')", (control_state,))
    conn.execute("INSERT INTO execution_bindings VALUES('server','embedded','local-binding','local-endpoint')")
    conn.execute("INSERT INTO agent_endpoints VALUES('local-endpoint','subject',1,'approved')")
    conn.execute(change)
    result = agent_connection_statuses(status_db, '2026-10-05T12:00:10Z')['subject']
    assert result['status'] == result['hosts'][0]['status'] == 'Offline'
    assert result['hosts'][0]['last_seen_at'] == '2026-10-05T12:00:09Z'
    assert connection_presence(result) == 'offline'


@pytest.mark.parametrize('decision,expiry,expected', [
    ('pending', '2026-10-05T13:00:00Z', 'Awaiting approval'),
    ('approved', '2026-10-05T13:00:00Z', 'Completing setup'),
    ('rejected', '2026-10-05T13:00:00Z', 'Needs attention'),
    ('pending', '2026-10-05T11:00:00Z', 'Needs attention'),
])
def test_onboarding_is_not_reported_as_network_reconnection(status_db, decision, expiry, expected):
    status_db.connection.execute('DELETE FROM execution_control_lanes')
    status_db.connection.execute('INSERT INTO approvals VALUES(?,?)', ('approval', decision))
    status_db.connection.execute('INSERT INTO execution_proposals VALUES(?,?,?,?,?,?)',
        ('subject', 'host', expiry, '{"operator_approval_id":"approval"}', 'PREPARED', '2026-10-05T12:00:00Z'))
    assert agent_connection_statuses(status_db, '2026-10-05T12:00:10Z')['subject']['status'] == expected
