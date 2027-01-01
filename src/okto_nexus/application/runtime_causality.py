"""Transactional causal admission; no session-local state, transport or telemetry."""
from ..domain.base import iso_plus, iso_to_epoch, new_id
from ..domain.chain_limits import DEADLINE, EXECUTIONS, MESSAGES, RELAY_DEPTH
from ..errors import ErrorCode, OktoNexusError
from .runtime_actor_authority import authenticated_message_context, valid_actor_binding


class RuntimeCausalityService:
    def __init__(self, *, config, agents, capabilities=None):
        self.config, self.agents = config, agents
        self.capabilities = capabilities

    @staticmethod
    def node(uow, message_id):
        row = uow.connection.execute("SELECT n.*,r.created_at AS root_created_at,r.deadline,r.max_depth,r.max_messages,r.max_executions "
            "FROM runtime_message_causality n JOIN runtime_causal_roots r USING(root_operation_id) WHERE n.message_id=?",
            (message_id,)).fetchone()
        return dict(row) if row else None

    @staticmethod
    def stopped(node, message, *, now, depth=None, budget=None, code=ErrorCode.QUOTA_EXCEEDED):
        """Build the error of a chain that reached a limit, and name that limit.

        ``budget`` is the counter that the caller could not raise. It applies
        when neither the depth nor the deadline explains the refusal.
        """
        if (node["hop_count"] if depth is None else depth) > node["max_depth"]:
            limit, value = RELAY_DEPTH, node["max_depth"]
        elif node["deadline"] <= now or budget is None:
            limit, value = DEADLINE, round(iso_to_epoch(node["deadline"]) - iso_to_epoch(node["root_created_at"]))
        else:
            limit, value = budget, node["max_messages" if budget == MESSAGES else "max_executions"]
        return OktoNexusError(code, message, {"limit": limit, "limit_value": value,
                                              "root_operation_id": node["root_operation_id"]})

    def record(self, uow, *, message, context, now, source_result_id=None, authorized_work=False):
        existing = self.node(uow, message.message_id)
        if existing:
            return existing
        parent = self.node(uow, message.parent_message_id) if message.parent_message_id else None
        if source_result_id:
            # A late result remains an observation even beyond the admission
            # deadline. Recording evidence does not authorize a new execution.
            if not parent:
                return None  # Legacy result, never silently minted as a new root.
            purpose, depth, root = "observation", parent["hop_count"] + 1, parent["root_operation_id"]
        else:
            automated = context is not None and context.authentication_source == 'handoff_automation'
            if automated:
                from .handoff_automation import require_context, denied
                if not authorized_work:
                    raise denied()
                require_context(uow, context, action='execute_work', endpoint_id=context.endpoint_id,
                    agent_id=context.actor_agent_id, workspace_id=message.workspace_id)
            else:
                context = authenticated_message_context(uow, context, self.agents,
                    capabilities=self.capabilities, workspace_id=message.workspace_id)
            if context is None:
                return None
            actor = self.agents.get(uow, context.actor_agent_id)
            if (not automated and not valid_actor_binding(uow, actor, context.credential_binding,
                    capabilities=self.capabilities, workspace_id=message.workspace_id) or
                    (not authorized_work and actor.agent_id not in {message.from_agent_id, "operator"})):
                raise OktoNexusError(ErrorCode.PERMISSION_DENIED, "Causal entry requires an authenticated sender.", {})
            if message.parent_message_id:
                if not parent:
                    raise OktoNexusError(ErrorCode.CONFLICT, "Parent has no verified causal lineage; explicitly start a new conversation.", {})
                allowed = uow.connection.execute("SELECT 1 FROM messages WHERE message_id=? AND from_agent_id=? "
                    "UNION ALL SELECT 1 FROM message_deliveries WHERE message_id=? AND recipient_agent_id=?",
                    (message.parent_message_id, message.from_agent_id) * 2).fetchone()
                if not allowed and actor.agent_id != "operator":
                    raise OktoNexusError(ErrorCode.PERMISSION_DENIED, "Causal parent is outside the sender's delivery audience.", {})
                root, depth, purpose = parent["root_operation_id"], parent["hop_count"] + 1, "continuation"
                if depth > parent["max_depth"] or parent["deadline"] <= now:
                    raise self.stopped(parent, "Causal depth or root deadline exhausted.", now=now, depth=depth)
                changed = uow.connection.execute("UPDATE runtime_causal_roots SET generated_messages=generated_messages+1 "
                    "WHERE root_operation_id=? AND generated_messages<max_messages AND deadline>?", (root, now)).rowcount
                if not changed:
                    raise self.stopped(parent, "Causal message budget exhausted.", now=now, depth=depth, budget=MESSAGES)
            else:
                since = iso_plus(now, -60)
                actor_count = uow.connection.execute("SELECT count(*) FROM runtime_causal_roots WHERE actor_agent_id=? AND created_at>=?",
                    (actor.agent_id, since)).fetchone()[0]
                workspace_count = uow.connection.execute("SELECT count(*) FROM runtime_causal_roots WHERE workspace_id=? AND created_at>=?",
                    (message.workspace_id, since)).fetchone()[0]
                if actor_count >= self.config.max_new_roots_per_agent_per_minute or workspace_count >= self.config.max_new_roots_per_workspace_per_minute:
                    raise OktoNexusError(ErrorCode.QUOTA_EXCEEDED, "New causal root quota exhausted.", {})
                root, depth, purpose = new_id("rootop"), 0, "entry"
                uow.connection.execute("INSERT INTO runtime_causal_roots(root_operation_id,workspace_id,actor_agent_id,created_at,deadline,"
                    "max_depth,max_messages,max_executions) VALUES(?,?,?,?,?,?,?,?)", (root, message.workspace_id, actor.agent_id, now,
                    iso_plus(now, self.config.root_deadline_seconds), self.config.max_relay_depth,
                    self.config.max_generated_messages_per_root, self.config.max_executions_per_root))
        uow.connection.execute("INSERT INTO runtime_message_causality VALUES(?,?,?,?,?,?)",
            (message.message_id, root, message.parent_message_id, depth, purpose, source_result_id))
        return self.node(uow, message.message_id)

    def reopen(self, uow, *, message_id, now):
        """The person sends one message again: its chain gets time and room for this execution."""
        node = self.node(uow, message_id)
        if node is None:
            return
        uow.connection.execute("UPDATE runtime_causal_roots SET deadline=max(deadline,?),max_depth=max(max_depth,?),"
            "max_executions=max(max_executions,admitted_executions+1) WHERE root_operation_id=?",
            (iso_plus(now, self.config.root_deadline_seconds), node["hop_count"], node["root_operation_id"]))

    def reserve_execution(self, uow, *, message_id, now):
        node = self.node(uow, message_id)
        if not node or node["purpose"] == "observation" or node["hop_count"] > node["max_depth"]:
            raise OktoNexusError(ErrorCode.PERMISSION_DENIED, "No executable causal admission.", {})
        changed = uow.connection.execute("UPDATE runtime_causal_roots SET admitted_executions=admitted_executions+1 "
            "WHERE root_operation_id=? AND admitted_executions<max_executions AND deadline>?",
            (node["root_operation_id"], now)).rowcount
        if not changed:
            raise self.stopped(node, "Causal execution budget or deadline exhausted.", now=now, budget=EXECUTIONS)
        return node

    def admit_result_relay(self, uow, *, message_id, source_result_id, now):
        node = self.node(uow, message_id)
        if not node or node["source_result_id"] != source_result_id or node["purpose"] not in {"observation", "continuation"}:
            raise OktoNexusError(ErrorCode.PERMISSION_DENIED, "Result has no correlated causal observation.", {})
        if node["purpose"] == "continuation":
            return  # One generated message, potentially several logical recipients.
        if node["hop_count"] > node["max_depth"]:
            raise self.stopped(node, "Causal depth exhausted.", now=now)
        changed = uow.connection.execute("UPDATE runtime_causal_roots SET generated_messages=generated_messages+1 "
            "WHERE root_operation_id=? AND generated_messages<max_messages AND deadline>?",
            (node["root_operation_id"], now)).rowcount
        if not changed:
            raise self.stopped(node, "Causal message budget or deadline exhausted.", now=now, budget=MESSAGES)
        uow.connection.execute("UPDATE runtime_message_causality SET purpose='continuation' WHERE message_id=?", (message_id,))

    def validate_dispatch(self, uow, *, operation, now):
        node = self.node(uow, operation["message_id"])
        if not node or node["purpose"] == "observation" or node["root_operation_id"] != operation["root_operation_id"]:
            raise OktoNexusError(ErrorCode.PERMISSION_DENIED, "Causal dispatch admission expired or unavailable.", {})
        if node["deadline"] <= now or node["hop_count"] > node["max_depth"]:
            raise self.stopped(node, "Causal dispatch admission expired or unavailable.", now=now,
                               code=ErrorCode.PERMISSION_DENIED)

    @staticmethod
    def context(node):
        return {key: node[key] for key in ("root_operation_id", "parent_message_id", "hop_count", "deadline",
                                           "max_depth", "max_messages", "max_executions")}
