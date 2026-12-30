-- The audience of a policy decides who may take a handoff, like comm_scope does.
-- A handoff that waits is examined again when one changes.
CREATE TRIGGER handoff_wake_policy_binding_insert AFTER INSERT ON agent_policy_bindings BEGIN UPDATE handoff_runtime_schedule_scan SET wake_generation=wake_generation+1 WHERE singleton=1; END;
CREATE TRIGGER handoff_wake_policy_binding_delete AFTER DELETE ON agent_policy_bindings BEGIN UPDATE handoff_runtime_schedule_scan SET wake_generation=wake_generation+1 WHERE singleton=1; END;
CREATE TRIGGER handoff_wake_policy_version AFTER INSERT ON policy_versions BEGIN UPDATE handoff_runtime_schedule_scan SET wake_generation=wake_generation+1 WHERE singleton=1; END;
