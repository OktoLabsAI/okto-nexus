-- The name that puts an agent together with others in the lists of the person. NULL: no group.
-- It has no effect, so the guards of sessions and the triggers on this table do not name it.
-- The tables agent_groups and agent_group_members are for guardrails.
ALTER TABLE agents ADD COLUMN group_name TEXT;
-- Counts the changes of groups. When agents of one group have its name in different letters, the earliest one is the name.
ALTER TABLE agents ADD COLUMN group_order INTEGER NOT NULL DEFAULT 0;
