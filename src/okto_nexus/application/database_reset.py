"""Separate connection configuration from resettable operational history."""

# These are installation invariants, not execution history. Migration seeds
# are not re-run when schema_migrations is preserved by a database reset.
INSTALLATION_TABLES = frozenset({
    'schema_migrations', 'settings', 'execution_installation', 'server_effective_policy',
    'runtime_policy_defaults', 'runtime_artifact_settings',
    'runtime_writer_contract', 'runtime_dispatcher_owner', 'runtime_journal_checkpoint',
    'runtime_reset_generation', 'execution_embedded_store_bindings',
    'one_shot_policy_settings', 'one_shot_host_limits',
    'handoff_runtime_schedule_scan',
    # The harness that the person chose. Its chat is history.
    'administrator',
    # Retained configuration keeps its original authority episode. Canonical
    # source DELETE triggers remove only the anchors of erased history/resources.
    'attention_operation_epochs',
    # No identity FKs: keep the allocator and spent rate budget through both
    # reset modes, without retaining removed agent/source configuration.
    'observation_installation', 'observation_rate_buckets', 'observation_correlations',
})

# Preserve the whole configured connection, including its original authority
# and spent quota. A reset must not broaden or renew any permission.
AGENT_CONFIGURATION_TABLES = frozenset({
    'agents', 'console_machines', 'phones', 'phone_commands', 'agent_console_profiles', 'agent_native_sessions', 'agent_endpoints', 'runtime_profiles', 'runtime_execution_grants',
    'runtime_mcp_presets',
    'agent_connection_policies', 'agent_connection_methods', 'agent_connection_keys',
    'agent_execution_policies', 'agent_runtime_overrides', 'agent_runtime_policy_epochs',
    'runtime_boot_bindings', 'execution_agent_revisions', 'execution_executors',
    'execution_bindings', 'execution_workspace_bindings', 'execution_realizations',
    'execution_local_realizations', 'execution_local_observations',
    'execution_inventory_snapshots', 'execution_inventory_current',
    'execution_inventory_revalidation', 'execution_installation_succession',
    'execution_proposals', 'connection_setup_commits', 'remote_setup_runs', 'remote_setup_reviews',
    'execution_link_tickets', 'execution_control_lanes', 'execution_connection_resumes',
    'workspaces', 'permission_presets', 'tag_keys', 'tag_values',
    'agent_policy_bindings', 'policies', 'policy_versions', 'governance_policies',
    'agent_comm_binding', 'comm_presets', 'comm_preset_versions',
    'agent_groups', 'agent_group_members', 'guardrails', 'guardrail_versions', 'guardrail_assignments',
    'observation_sources', 'observation_source_workspaces',
})


# Append-only tables whose delete trigger only this reset may suspend.
_APPEND_ONLY_DELETE_TRIGGERS = (
    ('runtime_delivery_attempt_no_delete', 'runtime_delivery_attempt_events'),
    ('execution_installation_succession_no_delete', 'execution_installation_succession'),
)


def preserved_tables(conn, *, keep_agents):
    tables = {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
    preserved = set(INSTALLATION_TABLES)
    if keep_agents:
        preserved.update(AGENT_CONFIGURATION_TABLES)
    preserved &= tables
    # Preserve dependencies too, so adding a required FK to a configuration
    # table cannot silently erase part of an existing connection on upgrade.
    pending = list(preserved)
    while pending:
        table = pending.pop()
        escaped = table.replace('"', '""')
        for row in conn.execute(f'PRAGMA foreign_key_list("{escaped}")'):
            dependency = row[2]
            if dependency in tables and dependency not in preserved:
                preserved.add(dependency)
                pending.append(dependency)
    return preserved


def clear_operational_history(conn, *, keep_agents):
    """Clear history in the drained reset's existing writer transaction.

    Attempt events remain immutable for normal writers. Only this explicit
    operator reset suspends their delete trigger, transactionally: concurrent
    writers cannot observe the gap, and rollback restores the original schema.
    Other writer/authority fences remain active throughout the reset.
    """
    preserved = preserved_tables(conn, keep_agents=keep_agents)
    if not keep_agents:
        # Global defaults survive a reset; removed identities must not leave
        # overrides that could accidentally apply to a newly created agent.
        conn.execute("DELETE FROM one_shot_policy_settings WHERE scope<>'global'")
    triggers = []
    for name, table in _APPEND_ONLY_DELETE_TRIGGERS:
        trigger = conn.execute("SELECT sql FROM sqlite_master WHERE type='trigger' "
            "AND name=? AND tbl_name=?", (name, table)).fetchone()
        if trigger is not None and table not in preserved:
            conn.execute(f'DROP TRIGGER "{name}"')
            triggers.append(trigger[0])
    conn.execute('PRAGMA defer_foreign_keys=ON')
    # RESTRICT credential/history FKs must be cleared in dependency order.
    # Configuration may survive, but no old token or instance survives reset.
    counts = {}
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='observation_correlations'").fetchone():
        # Reset erases private operational proof, but never the per-instance
        # revision high-water. Saturated rows are irrevocable by normal CAS;
        # saturation must not prevent canonical reset or retain their proof.
        conn.execute("UPDATE observation_correlations SET state='revoked',"
            'revision=CASE WHEN revision<9223372036854775807 THEN revision+1 ELSE revision END,'
            'server_id=NULL,executor_id=NULL,session_id=NULL,selection_json=NULL,proof_json=NULL,'
            "correlation_digest=NULL,verified_at=NULL,updated_at=strftime('%Y-%m-%dT%H:%M:%f','now')||'000Z' "
            "WHERE state='selected'")
    observation_tables = ['observation_heads', 'observation_token_instances',
                          'observation_tokens', 'observation_instances']
    if not keep_agents:
        observation_tables += ['observation_source_workspaces', 'observation_sources']
    for table in observation_tables:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
            counts[table] = conn.execute(f'DELETE FROM "{table}"').rowcount
    tables = conn.execute("SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%'").fetchall()
    for row in tables:
        table = row[0]
        if table not in preserved:
            escaped = table.replace('"', '""')
            # Nexus itself is an executor, and it does not start without this row.
            rows = " WHERE kind<>'embedded'" if table == 'execution_executors' else ''
            counts[table] = counts.get(table, 0) + conn.execute(f'DELETE FROM "{escaped}"{rows}').rowcount
    for sql in triggers:
        conn.execute(sql)
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='observation_rate_buckets'").fetchone():
        # Keep all surviving identities' spent quota, including management
        # budgets of agents with no source yet. Removed entities cannot leave
        # unbounded orphan buckets across repeated full resets.
        counts['observation_rate_buckets'] = conn.execute(
            "DELETE FROM observation_rate_buckets AS b WHERE (b.scope_kind='source' AND NOT EXISTS "
            '(SELECT 1 FROM observation_sources s WHERE s.source_id=b.scope_id)) OR '
            "(b.scope_kind='agent' AND NOT EXISTS (SELECT 1 FROM agents a WHERE a.agent_id=b.scope_id))").rowcount
    # No operational work survives this explicit reset. Authority tombstones
    # no longer explain a pending reference; retained configuration counters
    # remain intact, including when identities are preserved.
    conn.execute("DELETE FROM attention_operation_epochs WHERE source_type LIKE 'authority_%' AND state='deleted'")
    conn.execute('UPDATE runtime_reset_generation SET generation=generation+1 WHERE singleton=1')
    conn.execute("UPDATE handoff_runtime_schedule_scan SET handoff_cursor=0,attempt_cursor=0,notice_cursor='',"
                 'wake_generation=wake_generation+1 WHERE singleton=1')
    return counts
