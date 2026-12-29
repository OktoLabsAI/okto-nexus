// API client for the Nexus serve surfaces. Single source of truth for the
// envelope ({ok, data | error}). Human sessions use HttpOnly cookies;
// issued AGENT keys are never stored by the dashboard.

import type { OperatorUnread } from "./operatorUnread";
import type {
  AttentionFilters, AttentionPage, AttentionPageQuery, AttentionPreferenceResponse,
  AttentionSeenRequest, AttentionSnoozeRequest, AttentionSummary,
} from './attentionTypes';
import type { ObservationDetail, ObservationFilters, ObservationPage, ObservationPageQuery, ObservationSummary } from './observationTypes';

export interface Envelope<T> {
  ok: boolean;
  data?: T;
  // details is populated for TAG_IN_USE (409): the normative usage payload
  // the Tag Registry renders (key/value/total_uses/uses).
  error?: { code: string; message: string; details?: unknown };
}

export interface ExecutionLogEntry {
  id: string; timestamp: string; severity: "info" | "warning" | "error";
  source: string; agent_id: string | null; workspace_id: string | null;
  adapter_id: string | null; endpoint_id: string | null; session_id: string | null;
  operation_id: string | null; executor_id: string | null; action: string; code: string;
  details: Record<string, string>;
}

export interface RuntimeBindingAgent {
  agent_id: string;
  skill_names: string[];
  endpoints: Array<{
    endpoint_id: string; adapter_id: string; workspace_id: string;
    health: string; enabled: boolean; capability_verification: string;
    sessions_has_more: boolean;
    sessions: Array<{
      session_id: string; lifecycle_state: string;
      current_owner_ready_record: boolean; process_liveness: string;
      effective_capabilities?: Record<string, boolean | string | null>;
    }>;
  }>;
}

export interface RuntimeOperationRow {
  operation_id: string; source_kind: string; endpoint_id: string;
  agent_id: string; workspace_id: string; runtime_session_id: string | null;
  state: string; reason: string | null; ack_level: string;
  attempt_id: string | null; owner_epoch: number | null;
  runtime_lifecycle: string | null; terminal_event_id: string | null;
  reconciliation_id: string | null;
  handoff?: { handoff_id: string; claim_epoch: number } | null;
  reconciliation: { action: string; reason: string; created_at: string } | null;
}

export interface RuntimeMaintenanceInspection {
  maintenance: {
    maintenance_id: string; result_id: string | null; action: string; status: string;
    created_at: string; updated_at: string | null; idempotency_key: string; reason: string;
    artifact_generation: number | null; workspace_id: string | null; agent_id: string | null;
    attention_failure_at: string | null; attention_failure_code: string | null;
  };
  quota_bytes: number; agent_quota_bytes: number; workspace_quota_bytes: number;
  reserved_bytes: number; event_artifact_reserved_bytes: number;
  results: Array<Record<string, unknown>>;
  pending_maintenance: Array<Record<string, unknown>>;
}

export interface GraphNode {
  agent_id: string;
  role: string | null;
  capabilities: Record<string, unknown>;
  is_active: boolean;
  has_key: boolean;
  last_seen_at: string | null;
  presence: "present" | "stale" | "offline";
  sessions: number;
  inbox: { unread: number; delivered: number; read: number; parked: number };
  // Enriched card payload (spec 2d6920f4). color is the operator-chosen header
  // color ("#RRGGBB") or null = auto-by-identity (derived from agent_id on the
  // client). tags are the agent's label map ({} = none). pending_inbox is the
  // workspace-scoped physical not-yet-read depth (unread+delivered);
  // open_handoffs is the count of non-terminal handoffs the agent owns or
  // awaits. Both are 0 when idle (the badges self-hide).
  color: string | null;
  avatar: string | null;
  name: string | null;
  tags: Record<string, string[]>;
  pending_inbox: number;
  open_handoffs: number;
  // The agent's most recent event (the real coordination verb from the log),
  // workspace-scoped. null when the agent has no event in the current scope -
  // the entity card renders "no recent activity" for it. {type} is the raw
  // event type (e.g. "message.created"); the card maps it to a label and
  // formats {at} as a relative-time reference. (spec 5e1fa07c)
  last_action: { type: string; at: string } | null;
}

export interface GraphEdge {
  from: string;
  to: string;
  count: number;
  last_at: string;
  in_flight: { unread: number; delivered: number };
  // Most recent COMPLETED hop (pulled or acked): anchors the grey
  // flow-decay edge (light -> mid -> dark grey, gone after 15 min).
  last_done_at: string | null;
}

export type RoutingStrategy =
  | "direct"
  | "capability"
  | "role"
  | "tag"
  | "broadcast"
  | "mixed"
  | "direct_with_fallback";

interface RoutingTargetBase {
  strategy: RoutingStrategy;
  // Older/edge payloads may carry `kind`; the server normalises to
  // `strategy`, but the UI renderer accepts both.
  kind?: string;
}

export interface DirectRoutingTarget extends RoutingTargetBase {
  strategy: "direct";
  agent_id: string;
}

export interface CapabilityRoutingTarget extends RoutingTargetBase {
  strategy: "capability";
  capability: string | string[];
  preferred?: string;
}

export interface RoleRoutingTarget extends RoutingTargetBase {
  strategy: "role";
  role: string;
}

export interface TagRoutingTarget extends RoutingTargetBase {
  strategy: "tag";
  selector: TagSelector;
}

export interface BroadcastRoutingTarget extends RoutingTargetBase {
  strategy: "broadcast";
}

export interface MixedRoutingTarget extends RoutingTargetBase {
  strategy: "mixed";
  rules: RoutingTarget[];
}

export interface DirectWithFallbackRoutingTarget extends RoutingTargetBase {
  strategy: "direct_with_fallback";
  agent_id: string;
  fallback_after_seconds: number;
  fallback?: RoutingTarget | null;
}

export type RoutingTarget =
  | DirectRoutingTarget
  | CapabilityRoutingTarget
  | RoleRoutingTarget
  | TagRoutingTarget
  | BroadcastRoutingTarget
  | MixedRoutingTarget
  | DirectWithFallbackRoutingTarget;

// Verification contract descriptor (R-I4): always materialised on verifiable
// handoffs - {kind:"creator"} is written at create time, never inferred.
export interface VerifyBy {
  kind: "creator" | "agent" | "capability";
  agent_id?: string;
  capability?: string;
}

export interface HandoffRuntimeProgress {
  state: string; canonical_status: string; claimed_by: string | null;
  winner_channel: 'runtime' | 'explicit' | null; origin: 'runtime' | 'mcp' | 'missing';
  reason: string | null; native_stage: string | null;
  claim_latency_ms: number | null; execution_delay_ms: number | null;
}

export interface GraphHandoff {
  handoff_id: string;
  workspace_id: string;
  status: string;
  created_at: string;
  from_agent_id: string | null;
  claimed_by: string | null;
  claim_epoch?: number;
  runtime_progress?: HandoffRuntimeProgress;
  target: RoutingTarget | null;
  payload?: unknown;
  visibility?: string;
  updated_at?: string | null;
  lease_expires_at?: string | null;
  // Trajectory correlation (R-I1): non-null only when the feature stamped one.
  trace_id?: string | null;
  // Verification contract (R-I4): present ONLY on verifiable handoffs
  // (omitted otherwise - the trace_id pattern); the UI self-gates on data.
  acceptance_criteria?: string[];
  verify_by?: VerifyBy;
  verification_feedback?: string;
  // Terminal outcome supplied by the claimant. Omitted while no outcome is
  // stored so older/non-terminal rows keep their compact response shape.
  result?: string;
  rejected_reason?: string;
  // Dependency edges (R-I5): present ONLY on handoffs created with
  // depends_on (same self-gating pattern - the UI never consults the flag).
  depends_on?: string[];
  dependencies?: {
    total: number;
    satisfied: number;
    pending: number;
    failed: number;
  };
  // The session of the claimant was contained while it held this handoff.
  // Present only when the hub reports it; older hubs omit the field.
  claimant_session_lost?: {
    reason: string | null;
    session_id?: string | null;
    at?: string | null;
  } | null;
}

export interface GraphSnapshot {
  workspace_id: string | null;
  generated_at: string;
  window_hours: number;
  nodes: GraphNode[];
  channels: { channel_id: string; workspace_id: string; name: string }[];
  edges: { messages: GraphEdge[]; handoffs: GraphHandoff[] };
}

// Permission flags: {group: {flag: bool | number}} - the Pulse grammar
// adapted to the Nexus communication domain (migration 011). The string[]
// allowed_peers flag was REMOVED in F1 (tag scoping): allowlists are now the
// tag-based comm_scope.outbound audience selector.
export type PermissionFlags = Record<string, Record<string, boolean | number>>;

// Agent tags and audience selectors: {KEY: [VALUE, ...]}. Every key/value
// must be registered in the central tag catalog (fail-closed).
export type TagMap = Record<string, string[]>;

// F3 rich selector grammar (Kubernetes matchExpressions parity). Expressions
// are ANDed; In/NotIn intersect the agent's values under `key` (hierarchical
// by "/" segment: ENG covers ENG/BACKEND); Exists/DoesNotExist are bare
// presence checks and carry no values. ABSENCE TRAP: NotIn and DoesNotExist
// also match agents that lack the key entirely.
export type TagOperator = "In" | "NotIn" | "Exists" | "DoesNotExist";
export interface TagExpression {
  key: string;
  operator: TagOperator;
  values?: string[];
}

// A selector is either the flat map (sugar for one In per key; AND across
// keys, OR within values) or the rich expression list.
export type TagSelector = TagMap | TagExpression[];

// F2 double intersection: outbound bounds who the agent can REACH, inbound
// bounds who can reach IT (senders whose tags miss the selector are blocked
// or silently dropped). Either leg absent/null = unrestricted on that side.
export interface CommScope {
  outbound?: TagSelector | null;
  inbound?: TagSelector | null;
}

export interface TagValueRow {
  value: string;
  description: string | null;
  created_at: string;
}

export interface TagKeyRow {
  key: string;
  description: string | null;
  created_at: string;
  values: TagValueRow[];
}

// One agent reference to a tag pair, as reported by the 409 TAG_IN_USE
// details payload (and recomputable client-side from the agents list).
export interface TagUse {
  agent_id: string;
  kind: "agent_tags" | "comm_scope";
}

export interface TagInUseDetails {
  key: string;
  value: string | null;
  total_uses: number;
  uses: TagUse[];
}

// Central capability catalog (migration 014): the operator-managed,
// fail-closed registry of capability names. Agents may only announce (and
// targets may only reference) names registered here.
export interface CapabilityRow {
  name: string;
  description: string | null;
  created_at: string;
}

// One agent owning a capability, as reported by the 409 CAPABILITY_IN_USE
// details payload (and recomputable client-side from the agents list).
export type CapabilityUse =
  | { agent_id: string; kind: "capabilities" }
  | { assignment_id: string; kind: "guardrail_assignment" };

export interface CapabilityInUseDetails {
  capability: string;
  total_uses: number;
  uses: CapabilityUse[];
}

// Governance policies (spec ffef15bf): GLOBAL, operator-set deny rules and
// quotas the bus enforces pre-persistence while feature_governance is ON.
// CRUD works with the flag OFF (stage policies before enabling).
export type PolicySubjectKind = "agent" | "role" | "capability" | "star";
export type PolicyAction =
  | "message_create"
  | "broadcast"
  | "handoff_create"
  | "artifact_put";
export type PolicyLimitKind =
  | "deny"
  | "max_count"
  | "max_bytes"
  | "max_open_handoffs"
  | "require_approval";
export type PolicyWindow = "1h" | "24h";

export interface GovernancePolicy {
  policy_id: string;
  subject_kind: PolicySubjectKind;
  subject_value: string | null;
  action: PolicyAction;
  limit_kind: PolicyLimitKind;
  limit_value: number | null;
  window: PolicyWindow | null;
  enabled: boolean;
  created_at: string;
}

// Named, versioned policy catalog (spec 80624c1a, migration 022): a single
// NAMED, append-only object that unifies audience (comm_scope) + governance in
// one versionable unit. The legacy governance_policies were migrated here as
// detached governance-only globals. This surface manages the header + the
// append-only version stream; enforcement only begins once an agent BINDS a
// policy. Operator-only.

// One subject-less governance rule inside a policy version (the binding is the
// subject). limit_value/window are present-but-null for kinds that do not use
// them (e.g. deny).
export interface PolicyRule {
  action: PolicyAction;
  limit_kind: PolicyLimitKind;
  limit_value?: number | null;
  window?: PolicyWindow | null;
}

// One immutable, published version: an audience (comm_scope envelope) plus a
// list of governance rules, stamped with a monotonically increasing number.
export interface PolicyVersion {
  policy_id: string;
  version: number;
  audience: CommScope | null;
  governance: PolicyRule[];
  published_at: string;
}

// A named policy HEADER. `latest_version` is 0 until a version is published.
// create/get/patch also return the full `versions` history (ascending); the
// list endpoint returns headers only (versions omitted).
export interface PolicyRecord {
  policy_id: string;
  name: string;
  description: string | null;
  created_at: string;
  updated_at: string | null;
  latest_version: number;
  versions?: PolicyVersion[];
}

// The 409 POLICY_IN_USE details payload: the agents that still bind the policy
// (delete is refused until they detach, or a pin would be orphaned).
export interface PolicyInUseDetails {
  policy_id: string;
  agents: string[];
}

// One GLOBAL binding reference on an agent (spec 80624c1a, FR10). `mode` picks
// which published version applies: "latest" follows the highest (pinned_version
// omitted), "pinned" freezes on an explicit pinned_version.
export interface AgentGlobalBinding {
  policy_id: string;
  mode: "latest" | "pinned";
  pinned_version?: number;
}

// An agent's CURRENT binding set, reshaped for the C2 editor (the inverse of the
// PUT contract, round-trip-stable): N ordered global references + at most one
// embedded inline policy (audience + governance), or `inline: null` when none.
export interface AgentBindings {
  agent_id: string;
  globals: AgentGlobalBinding[];
  inline: { audience: CommScope | null; governance: PolicyRule[] } | null;
}

// Communication guardrails (migration 025): operator-managed content rules
// attached globally, to explicit agent groups, or to agents that announce a
// registered capability. Runtime writes emit only
// scrubbed guardrail.denied events when enforce-mode blocks a write.
export type GuardrailSurface = "message" | "artifact" | "handoff";
export type GuardrailVersionStatus =
  | "draft"
  | "active"
  | "deprecated"
  | "archived";
export type GuardrailEvaluatorKind = "deterministic" | "llm";
export type GuardrailScopeKind = "global" | "agent_group" | "capability";
export type GuardrailVersionMode = "latest" | "pinned";
export type GuardrailMode = "audit" | "warn" | "enforce";

export interface AgentGroupMember {
  group_id: string;
  agent_id: string;
  created_at: string;
}

export interface AgentGroupRecord {
  group_id: string;
  name: string;
  description: string | null;
  created_at: string;
  updated_at: string | null;
  members?: AgentGroupMember[];
}

export interface GuardrailVersion {
  guardrail_id: string;
  version: number;
  status: GuardrailVersionStatus;
  evaluator_kind: GuardrailEvaluatorKind;
  evaluator_config: Record<string, unknown>;
  surfaces: GuardrailSurface[];
  field_targets: string[];
  created_at: string;
  updated_at: string | null;
  activated_at: string | null;
}

export interface GuardrailRecord {
  guardrail_id: string;
  name: string;
  description: string | null;
  created_at: string;
  updated_at: string | null;
  latest_version: number;
  latest_active_version: number | null;
  versions?: GuardrailVersion[];
}

export interface GuardrailAssignment {
  assignment_id: string;
  scope_kind: GuardrailScopeKind;
  group_id: string | null;
  capability: string | null;
  guardrail_id: string;
  version_mode: GuardrailVersionMode;
  pinned_version: number | null;
  mode: GuardrailMode;
  priority: number;
  enabled: boolean;
  created_at: string;
  updated_at: string | null;
}

export interface GuardrailInUseDetails {
  resource: "guardrail" | "agent_group";
  group_id?: string;
  guardrail_id?: string;
  assignments: string[];
  total_assignments: number;
}

export interface GuardrailDenial {
  event_id: number;
  workspace_id: string;
  stream: string;
  type: "guardrail.denied";
  actor_agent_id: string | null;
  created_at: string;
  payload: Record<string, unknown>;
}

// Communication presets (spec 6f961722, migration 023): the 4th per-agent axis
// — a self-descriptive COMMUNICATION STYLE that tells the agent HOW to
// communicate, surfaced SELF-ONLY on whoami (never on discovery). Content is a
// CLOSED set of style dimensions with FREE string values; an EMPTY object is
// valid (a preset that says nothing).
export const COMM_DIMENSIONS = [
  "tone",
  "format",
  "language",
  "verbosity",
  "structure",
  "additional_instructions",
] as const;
export type CommDimension = (typeof COMM_DIMENSIONS)[number];
// Free string values keyed by the closed dimension set; a dimension whose
// trimmed value is empty is dropped server-side (never reaches whoami).
export type CommContent = Partial<Record<CommDimension, string>>;

// One immutable, published version of a global preset (append-only MAX+1).
export interface CommPresetVersion {
  preset_id: string;
  version: number;
  content: CommContent;
  published_at: string;
}

// A named preset HEADER. `latest_version` is 0 until a version is published.
// create/get/patch also return the full `versions` history (ascending); the
// list endpoint returns headers only.
export interface CommPresetRecord {
  preset_id: string;
  name: string;
  description: string | null;
  created_at: string;
  updated_at: string | null;
  latest_version: number;
  versions?: CommPresetVersion[];
}

// A SINGLE-SOURCE global reference on an agent (inline content XOR this — never
// both, the deliberate divergence from policy's AND composition). `mode` picks
// the applied version: "latest" follows the highest, "pinned" freezes on
// `pinned_version`.
export interface CommGlobalRef {
  preset_id: string;
  mode: "latest" | "pinned";
  pinned_version?: number;
}

// The resolved whoami block (BR11): `source` is "inline" or "<preset_id>@<ver>".
export interface CommResolvedBlock {
  source: string;
  content: CommContent;
}

// An agent's CURRENT communication binding, reshaped for the editor (the inverse
// of the PUT contract, round-trip-stable): inline content XOR one global
// reference, plus the RESOLVED block the whoami would show. `null` on every leg
// when the agent has no binding.
export interface AgentCommunication {
  agent_id: string;
  inline: CommContent | null;
  global: CommGlobalRef | null;
  communication: CommResolvedBlock | null;
}

// The 409 COMM_PRESET_IN_USE details payload: the agents that still bind the
// preset (delete is refused until they detach, so no pin is orphaned).
export interface CommPresetInUseDetails {
  preset_id: string;
  agents: string[];
}

// HITL approvals (spec 2948b2a2): operator-only queue behind the Approvals
// screen. Queue reads and decisions work with feature_hitl OFF — the flag
// gates only the interception of new actions.
export type ApprovalStatus = "pending" | "approved" | "rejected" | "archived";

export interface ApprovalRow {
  approval_id: string;
  decision_revision: number;
  action: string;
  agent_id: string;
  policy_id: string;
  status: ApprovalStatus;
  archived_at?: string;
  archived_by?: string;
  original_status?: ApprovalStatus;
  created_at: string;
  decided_at: string | null;
  decided_by: string | null;
  // BR5: routing metadata only (byte size + who it addresses) — subject/body
  // never leave the approvals table through the queue.
  payload_meta: {
    kind: string;
    byte_size: number;
    target?: unknown;
    channel_id?: string | null;
    visibility?: string | null;
  };
  trace_id?: string;
  justification?: string;
}

// The detail endpoint is the ONE surface with the full serialized request.
export interface ApprovalDetail extends ApprovalRow {
  workspace_id: string;
  request_payload: {
    action?: string;
    kwargs?: Record<string, unknown>;
  } | null;
  executed_result?: unknown;
  decision_detail?: {
    operation_id: string;
    state: string;
    decision: string | null;
    reason: string | null;
    expires_at: string;
    response: unknown;
  } | null;
}

export interface ApprovalDecision {
  approval_id: string;
  status: "approved" | "rejected";
  decided_by: string;
  decided_at: string;
  // approve: the re-executed use case's response. reject: whether the
  // requester notification landed + the justification echoed back.
  executed_result?: unknown;
  notified?: boolean;
  justification?: string;
}

// POST /steering/messages reply: the NORMAL create_message result (BR9 — no
// delivery privilege), so a require_approval policy matching the operator
// surfaces here as status "pending_approval".
export interface SteeringResult {
  message_id?: string;
  recipients?: string[];
  delivered_count?: number;
  runtime_rejections?: { recipient_agent_id: string; code: string; message: string; retry_safe: boolean }[];
  status?: string;
  approval_id?: string;
  warning?: string;
}

export type MetaHarnessKind = "message" | "handoff";
export type MetaHarnessAudience = "private" | "broadcast";

export interface MetaHarnessSendResult extends SteeringResult {
  kind: MetaHarnessKind;
  audience: MetaHarnessAudience;
  handoff_id?: string;
  workspace_id?: string;
  created_at?: string;
  eligible_count?: number;
  notified?: string[];
  artifact_ids?: string[];
}

export interface PresetRow {
  preset_id: string;
  name: string;
  description: string | null;
  is_builtin: boolean;
  flags: PermissionFlags;
}

export interface PresetsPayload {
  items: PresetRow[];
  registry: PermissionFlags;
  descriptions: Record<string, string>;
}

export interface AgentRow {
  // The last start was refused and nothing has repaired it since.
  runtime_blocked?: (FailureReason & {since: string; binding_id: string | null}) | null;
  // The last use of the MCP address since the Server started, and the client's own name.
  mcp?: {at: string; client: string | null} | null;
  // The harness of a persistent agent.
  harness?: string | null;
  connection?: { location: 'local' | 'remote'; status: string; runtime_integrated?: boolean; hosts: {executor_id: string; label: string; status: string; last_seen_at: string | null}[] };
  agent_id: string;
  role: string | null;
  capabilities: Record<string, unknown>;
  metadata: Record<string, unknown>;
  is_active: boolean;
  has_key: boolean;
  created_at: string;
  last_seen_at: string | null;
  permissions: PermissionFlags | null;
  preset_id: string | null;
  // Operator-only tag scoping (F1): agent labels + outbound audience
  // selector. The MCP discovery surface exposes tags but NEVER comm_scope.
  tags: TagMap | null;
  comm_scope: CommScope | null;
  // Display color (spec 2d6920f4): "#RRGGBB" or null = auto-by-identity.
  color: string | null;
  // "face:okto", "symbol:bug" or null = a face from the id.
  avatar: string | null;
}

export interface AgentRuntimeOverview {
  agent_id: string; active_count: number; has_more: boolean; next_after: number;
  capacity_observations?: {has_more: boolean; items: {
    executor_id: string; binding_id: string; workspace_id: string; session_id: string;
    unit: 'next_turn' | 'new_session'; context_id: string; state: string; reason: string; age_ms: number; fresh: boolean; valid_for_ms: number;
  }[]};
  active: (import('./runtimeApi').RuntimeSession & {host: string; location: string; harness: string; pool_state: string | null})[];
  completed: {operation_id: string; server_id: string; executor_id: string; session_id: string; binding_id: string;
    workspace_id: string; created_at: string; completed_at: string; outcome: string; harness: string; host: string}[];
  broadcast_handoffs?: {has_more: boolean; items: {
    attempt_id: string; handoff_id: string; workspace_id: string; claim_generation: number;
    operation_id: string | null; state: string; active: number; reason: string | null;
    reservation_state: string | null; reservation_observed_at: string; created_at: string; updated_at: string; current_claim: boolean;
    handoff_progress: HandoffRuntimeProgress | null;
  }[]};
}

export type MetaHarnessSession = import('./runtimeApi').RuntimeSession & {
  harness: string; host: string; location: string; is_open: boolean;
  subject: string | null; last_interaction_at: string; interaction_count: number;
  // Why the hub contained the session and when (migration 154). Both are null
  // for a session that was never contained.
  containment_reason?: string | null;
  // Set when the session ended before it was ready to work.
  open_error?: string | null;
  contained_at?: string | null;
}
export interface MetaHarnessSessions {
  items: MetaHarnessSession[]; total: number; active_count: number; page: number; has_more: boolean;
}

// Why a runtime did not finish a delivery, in words for the operator.
export interface FailureReason { code: string; reason: string; repair: string }
export interface RuntimeFailure extends FailureReason {
  operation_id: string; state: 'REJECTED' | 'FAILED_FINAL';
  attempt_id: string | null; owner_epoch: number | null; may_have_run: boolean;
}

export interface MessageRow {
  runtime_result?: { outcome: string | null; partial: boolean };
  message_id: string;
  workspace_id: string;
  channel_id: string | null;
  from_agent_id: string;
  created_at: string;
  subject: string | null;
  target?: RoutingTarget | null;
  preview: string;
  body?: string; // full body, present only with include_body=true
  artifacts?: string[];
  // Trajectory correlation (R-I1): non-null only when the feature stamped one.
  trace_id?: string | null;
  deliveries: {
    runtime_recovery?: 'waiting' | 'attention';
    runtime_failure?: RuntimeFailure;
    delivery_id: string;
    recipient_agent_id: string;
    status: string;
    created_at: string;
    delivered_at?: string | null;
    read_at?: string | null;
  }[];
}

export interface ConversationPeer {
  peer: string;
  count: number;
  last_at: string;
}

// One cosine-ranked hit from GET /messages/search (Frente 3). Lighter than
// MessageRow: no deliveries/body - just enough to show the ranked result.
export interface MessageSearchHit {
  message_id: string;
  score: number;
  from_agent_id: string;
  subject: string | null;
  created_at: string;
}

export interface MessageSearchResult {
  items: MessageSearchHit[];
  total: number;
  query: string;
  k: number;
}

export interface SessionRow {
  session_id: string;
  agent_id: string;
  workspace_id: string;
  status: string;
  started_at: string;
  last_heartbeat_at: string | null;
  presence: string;
}

export interface SettingItem {
  key: string;
  type: "int" | "bool" | "enum";
  group: string;
  description: string;
  value: number | boolean | string;
  default: number | boolean | string;
  min: number | null;
  max: number | null;
  choices: string[] | null;
  source: "cli/env" | "stored" | "default";
  editable: boolean;
  requires_restart: boolean;
}

export type MetricsMode = "disabled" | "local_only" | "anonymous_beacon";

export interface MetricsSummary {
  mode: MetricsMode | "unavailable" | string;
  schema_version?: string;
  event_count: number;
  sent_count?: number;
  pending_count: number;
  event_type_counts?: Record<string, number>;
  mcp_tool_counts?: Record<string, number>;
  http_route_template_counts?: Record<string, number>;
  coordination_event_counts?: Record<string, number>;
  lifecycle_counts?: Record<string, number>;
  storage_dir?: string;
  error?: string;
}

export interface MetricsPublishHealth {
  status: string;
  mode?: MetricsMode | "unavailable" | string;
  last_success_at?: string | null;
  last_failure_at?: string | null;
  reason_code?: string | null;
  http_status?: number | null;
  next_retry_at?: string | null;
  retry_count?: number;
  install_id_redacted?: string | null;
  redaction_applied?: boolean;
  reason?: string;
}

// One memory entry in the browse/search list (GET /api/v1/memory) - the LEAN
// item shape: content_preview instead of content; score only when the declared
// search_mode is "semantic". Conditional fields follow the trace_id pattern
// (present only when non-null).
export interface MemoryItem {
  memory_id: string;
  title: string;
  topics: string[];
  author_agent_id: string;
  created_at: string;
  content_preview: string;
  score?: number;
  source_kind?: string;
  source_id?: string;
  supersedes?: string;
  superseded_by?: string;
}

// Full memory detail (GET /api/v1/memory/{id}) - content included.
export interface MemoryDetail {
  memory_id: string;
  workspace_id: string;
  author_agent_id: string;
  title: string;
  content: string;
  content_bytes: number;
  topics: string[];
  created_at: string;
  source_kind?: string;
  source_id?: string;
  supersedes?: string;
  superseded_by?: string;
  trace_id?: string;
}

export interface ArtifactItem {
  artifact_id: string;
  workspace_id: string;
  artifact_type: "file" | "text" | "json" | "markdown" | "html";
  name: string | null;
  filename: string;
  stored: "inline" | "path";
  size_bytes: number;
  media_type: string;
  created_by: string | null;
  created_at: string;
  metadata: Record<string, unknown>;
  managed: boolean;
  available: boolean;
  source_path?: string | null;
}

export interface ArtifactDetail extends ArtifactItem {
  content?: string;
}

export interface ArtifactPage {
  count: number;
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
  items: ArtifactItem[];
}

export interface NexusEvent {
  event_id: number;
  workspace_id: string;
  stream: string;
  type: string;
  created_at: string;
  actor_agent_id: string | null;
  payload: unknown;
  visibility?: string | null; // NULL reads as "public"
  target?: unknown; // routing descriptor, present on the REST/SSE read model
  // Top-level echo of payload.trace_id on the REST/SSE read model (R-I1);
  // null when the event carries no trajectory.
  trace_id?: string | null;
}

export interface EventTimelineBucket {
  bucket_start: string;
  total: number;
  by_type: Record<string, number>;
}

export interface EventTimeline {
  since: string;
  until: string;
  bucket_seconds: number;
  total: number;
  types: string[];
  buckets: EventTimelineBucket[];
}

// One workspace in the operator overview (GET /api/v1/workspaces). Identity +
// a 24h activity rollup + presence counts + a health block. root_realpath is
// null + path_redacted when the expose_workspace_path setting is off.
export interface WorkspaceListItem {
  workspace_id: string;
  display_name: string | null;
  root_realpath: string | null;
  path_redacted: boolean;
  created_at: string;
  last_seen_at: string | null;
  is_default: boolean;
  message_count: number;
  event_count: number;
  last_event_at: string | null;
  open_handoff_count: number;
  presence: { present: number; stale: number; offline: number };
  health: {
    open_handoffs_unclaimed: number;
    stale_sessions: number;
    parked_messages_deadletter: number;
    inbox_backlog_unread: number;
  };
}

export type AnalyticsWindow = "24h" | "7d" | "30d";

export interface AnalyticsBucket {
  bucket_start: string;
  total_count: number;
  total_tokens: number;
  by_agent: Record<string, { count: number; tokens: number }>;
}

export interface AnalyticsAgent {
  agent_id: string;
  count: number;
  tokens: number;
  avg_tokens: number;
  p95_tokens: number;
}

export interface WorkspaceAnalytics {
  window: AnalyticsWindow;
  bucket_seconds: number;
  truncated: boolean;
  scanned_messages: number;
  buckets: AnalyticsBucket[];
  summary: {
    total_messages: number;
    total_tokens: number;
    avg_tokens_per_msg: number;
    p95_tokens: number;
    peak_bucket_start: string | null;
  };
  agents: AnalyticsAgent[];
  others: { agent_count: number; count: number; tokens: number } | null;
}

// Coordination health (spec 7df9b1e0). The closed window enum of
// GET /api/v1/workspaces/{id}/health — distinct from AnalyticsWindow.
export type HealthWindow = "1h" | "24h" | "7d";

export interface HealthMetricBase {
  scope: "windowed" | "snapshot";
  status: "ok" | "warn";
}

// The full health payload. Thresholds are echoed by the server on EVERY
// reply — the UI renders them from here and never hardcodes a copy.
export interface WorkspaceHealth {
  workspace_id: string;
  window: HealthWindow;
  window_seconds: number;
  generated_at: string;
  status: "ok" | "warn";
  metrics: {
    message_volume: HealthMetricBase & { count: number };
    event_volume: HealthMetricBase & { count: number };
    unclaimed_handoffs: HealthMetricBase & {
      count: number;
      oldest_age_seconds: number | null;
    };
    handoff_completion: HealthMetricBase & {
      completed_pairs: number;
      avg_claim_to_complete_seconds: number | null;
      truncated: boolean;
    };
    handoff_rejections: HealthMetricBase & {
      created: number;
      rejected: number;
      rejection_rate: number | null;
      truncated: boolean;
    };
    inbox_backlog: HealthMetricBase & {
      total_unread: number;
      per_agent: { agent_id: string; unread: number }[];
      others_unread: number;
    };
    agent_presence: HealthMetricBase & {
      present: number;
      stale: number;
      offline: number;
    };
  };
  thresholds: {
    unclaimed_handoff_age_seconds: number;
    avg_claim_to_complete_seconds: number;
    rejection_rate: number;
    per_agent_unread: number;
    stale_agents: number;
  };
}

export interface OperatorStatus {
  configured: boolean; local: boolean; authenticated: boolean; username: string | null;
}

export interface RuntimeUpdatePolicy {
  endpoint_id: string; agent_id: string; revision: number; policy: "review" | "follow" | null;
  effective_policy: "review" | "follow"; policy_source: "hub" | "endpoint"; hub_policy: "review" | "follow";
}

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public details?: unknown,
  ) {
    super(message);
  }
}

export async function call<T>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("x-nexus-ui", "1");
  if (init.body) headers.set("content-type", "application/json");
  const response = await fetch(path, { ...init, headers });
  // A response from an abandoned scope must not expire a newer UI session.
  if (init.signal?.aborted) throw new DOMException('Request aborted.', 'AbortError');
  // Never assume JSON: a crashed handler or a proxy can answer plain text,
  // and "Unexpected token ..." hides the actual error from the operator.
  if (response.status === 401 && !path.startsWith("/api/v1/operator-auth/")) {
    window.dispatchEvent(new Event("nexus-auth-expired"));
  }
  const raw = await response.text();
  if (init.signal?.aborted) throw new DOMException('Request aborted.', 'AbortError');
  let body: Envelope<T> | null = null;
  try {
    body = JSON.parse(raw) as Envelope<T>;
  } catch {
    throw new ApiError(
      response.status,
      "HTTP_" + response.status,
      raw.slice(0, 300) || response.statusText,
    );
  }
  if (!response.ok || !body.ok) {
    const error = body.error ?? {
      code: "HTTP_" + response.status,
      message: response.statusText,
    };
    throw new ApiError(response.status, error.code, error.message, error.details);
  }
  return body.data as T;
}

export interface NexusInfo {
  service: string;
  package_version: string;
  schema_version: number;
  home_presentation_versions?: number[];
  trust_mode?: string;
  default_workspace_id?: string | null;
  // Live effective feature flags (mirrors MCP nexus_info.features): opt-in
  // surfaces self-gate on these (e.g. the Memory tab and I8 export button).
  features: Record<string, boolean>;
}

// Download an NDJSON event-log export (I8). Uses fetch (not a bare anchor) so the
// operator x-api-key rides along in key trust modes; on loopback local_open no
// key is needed. Streams to a Blob and saves via an object URL so the browser's
// Save dialog fires with the Content-Disposition filename.
async function downloadExport(path: string, filename: string): Promise<void> {
  const headers = new Headers();
  headers.set("x-nexus-ui", "1");
  const response = await fetch(path, { headers });
  if (!response.ok) {
    const raw = await response.text();
    let message = raw.slice(0, 300) || response.statusText;
    try {
      message = (JSON.parse(raw) as Envelope<unknown>).error?.message ?? message;
    } catch {
      /* keep the raw text */
    }
    throw new ApiError(response.status, "HTTP_" + response.status, message);
  }
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

async function fetchBlob(path: string): Promise<Blob> {
  const headers = new Headers();
  headers.set("x-nexus-ui", "1");
  const response = await fetch(path, { headers });
  if (!response.ok) {
    const raw = await response.text();
    let message = raw.slice(0, 300) || response.statusText;
    try {
      message = (JSON.parse(raw) as Envelope<unknown>).error?.message ?? message;
    } catch {
      /* keep the raw text */
    }
    throw new ApiError(response.status, "HTTP_" + response.status, message);
  }
  return response.blob();
}

async function uploadArtifact(workspace: string, file: File): Promise<ArtifactItem> {
  const headers = new Headers();
  headers.set("x-nexus-ui", "1");
  headers.set("content-type", file.type || "application/octet-stream");
  const params = new URLSearchParams({ workspace, filename: file.name });
  const response = await fetch(`/api/v1/meta-harness/artifacts?${params}`, {
    method: "POST",
    headers,
    body: file,
  });
  const raw = await response.text();
  let envelope: Envelope<ArtifactItem> | null = null;
  try {
    envelope = JSON.parse(raw) as Envelope<ArtifactItem>;
  } catch {
    throw new ApiError(
      response.status,
      "HTTP_" + response.status,
      raw.slice(0, 300) || response.statusText,
    );
  }
  if (!response.ok || !envelope.ok) {
    const error = envelope.error ?? {
      code: "HTTP_" + response.status,
      message: response.statusText,
    };
    throw new ApiError(response.status, error.code, error.message, error.details);
  }
  return envelope.data as ArtifactItem;
}

export interface AgentExecutionPolicy {
  agent_id: string; revision: number; execution_location: 'local' | 'remote';
  local_adapter_id: string | null; local_integrations: Array<{adapter_id: string; label: string}>;
}

export type SessionPolicy = 'shared' | 'per_sender' | 'per_sender_session' | 'one_shot';
export type OneShotSettings = {
  max_parallel: number; warm_instances: number; overflow: 'queue' | 'reject'; queue_capacity: number;
  queue_timeout_seconds: number; execution_timeout_seconds: number;
};
export type OneShotPolicy = {revision: number; settings: Partial<OneShotSettings>; defaults: OneShotSettings; effective: OneShotSettings};
export type MCPPreset = {revision: number; servers: Array<Record<string, unknown>>; configuration_digest: string};
export type OneShotState = {slots: Record<string, number>; occupied: number; queued: number;
  available: number; max_pool_instances: number; max_parallel: number; warm_target: number;
  calls: Array<{call_id: string; caller_id: string; state: string; enqueued_at: number;
    error: {code: string; message: string; possible_effect: boolean; retry_safe: boolean} | null}>};
export type RuntimePolicy = {
  automatic_recovery?: boolean; inherit_global_mcps?: boolean | null;
  session_input_admissions_paused?: boolean;
  broadcast_handoff_auto_claim: boolean | null;
  handoff_auto_claim_rollout_enabled: boolean;
  revision: number;
  runtime_enabled: boolean | null;
  session_policy: SessionPolicy | null;
  defaults?: {broadcast_handoff_auto_claim: boolean; inherit_global_mcps: boolean; revision: number; runtime_enabled: boolean; session_policy: SessionPolicy};
  effective?: {broadcast_handoff_auto_claim: boolean; inherit_global_mcps: boolean; runtime_enabled: boolean; session_policy: SessionPolicy};
};

function attentionQuery(query: AttentionPageQuery): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== '') params.set(key, String(value));
  }
  return params.size ? `?${params}` : '';
}

export const api = {
  externalObservations: (query: ObservationPageQuery = {}, signal?: AbortSignal) =>
    call<ObservationPage>(`/api/v1/observations${attentionQuery(query)}`, {signal, cache: 'no-store'}),
  externalObservationSummary: (filters: ObservationFilters = {}, signal?: AbortSignal) =>
    call<ObservationSummary>(`/api/v1/observations/summary${attentionQuery(filters)}`, {signal, cache: 'no-store'}),
  externalObservation: (id: string, signal?: AbortSignal) =>
    call<ObservationDetail>(`/api/v1/observations/instances/${encodeURIComponent(id)}`, {signal, cache: 'no-store'}),
  attention: (query: AttentionPageQuery = {}, signal?: AbortSignal) =>
    call<AttentionPage>(`/api/v1/attention${attentionQuery(query)}`, {signal, cache: 'no-store'}),
  attentionSummary: (filters: AttentionFilters = {}, signal?: AbortSignal) =>
    call<AttentionSummary>(`/api/v1/attention/summary${attentionQuery(filters)}`, {signal, cache: 'no-store'}),
  attentionItem: (id: string, workspace: string | null, signal?: AbortSignal) =>
    call<AttentionPreferenceResponse>(`/api/v1/attention/${encodeURIComponent(id)}${attentionQuery({workspace_id: workspace ?? undefined})}`,
      {signal, cache: 'no-store'}),
  attentionSeen: (id: string, body: AttentionSeenRequest, signal?: AbortSignal) =>
    call<AttentionPreferenceResponse>(`/api/v1/attention/${encodeURIComponent(id)}/seen`,
      {method: 'POST', body: JSON.stringify(body), signal}),
  attentionSnooze: (id: string, body: AttentionSnoozeRequest, signal?: AbortSignal) =>
    call<AttentionPreferenceResponse>(`/api/v1/attention/${encodeURIComponent(id)}/snooze`,
      {method: 'POST', body: JSON.stringify(body), signal}),
  inspectRuntimeMaintenance: (maintenanceId: string, signal?: AbortSignal) =>
    call<RuntimeMaintenanceInspection>('/api/v1/harness/artifacts',
      {method: 'POST', body: JSON.stringify({action: 'inspect', maintenance_id: maintenanceId}), signal}),
  runtimeOperationInspection: (operationId: string, signal?: AbortSignal) =>
    call<{items: Array<RuntimeOperationRow & Record<string, unknown>>; has_more: boolean; next_operation_id: string | null}>(
      `/api/v1/harness/outbox?operation_id=${encodeURIComponent(operationId)}`, {signal}),
  dismissDelivery: (failure: RuntimeFailure, reason: string) =>
    call<{reconciliation_id: string; action: string}>('/api/v1/harness/outbox', {method: 'POST', body: JSON.stringify({
      action: 'dismiss', operation_id: failure.operation_id, expected_state: failure.state,
      expected_attempt_id: failure.attempt_id, expected_owner_epoch: failure.owner_epoch,
      idempotency_key: `dismiss_${failure.operation_id}`, reason})}),
  metaHarnessSessions: (workspace: string, agent: string, page: number, signal?: AbortSignal) => {
    const params = new URLSearchParams({page: String(page)});
    if (workspace && workspace !== 'all') params.set('workspace', workspace);
    if (agent) params.set('agent', agent);
    return call<MetaHarnessSessions>(`/api/v1/meta-harness/runtime-sessions?${params}`, {signal});
  },
  operatorStatus: () => call<OperatorStatus>("/api/v1/operator-auth/status"),
  operatorLogin: (username: string, password: string) => call("/api/v1/operator-auth/login", {
    method: "POST", body: JSON.stringify({username, password}),
  }),
  operatorLogout: () => call("/api/v1/operator-auth/logout", {method: "POST"}),
  operatorAccount: (username: string, password: string, current_password: string) =>
    call("/api/v1/operator-auth/account", {method: "POST", body: JSON.stringify({username, password, current_password})}),
  agentRuntimeSessions: (agentId: string, workspace: string) => call<{
    items: (import('./runtimeApi').RuntimeSession & {host: string; harness: string})[]; has_more: boolean;
  }>(`/api/v1/agents/${encodeURIComponent(agentId)}/runtime-sessions${workspace === 'all' ? '' : `?workspace=${encodeURIComponent(workspace)}`}`),
  runtimeConnectionSummary: (endpoint: string) => call<{endpoint_id: string; agent_id: string; workspace_id: string; connection_name: string}>(
    `/api/v1/harness/endpoints/${encodeURIComponent(endpoint)}/connection-summary`),
  runtimeHarnessSettings: (endpoint: string) => call<{revision: number; settings: Record<string, string>}>(
    `/api/v1/harness/endpoints/${encodeURIComponent(endpoint)}/harness-settings`),
  saveRuntimeHarnessSettings: (endpoint: string, body: {expected_revision: number; settings: Record<string, string>}) =>
    call<{revision: number; settings: Record<string, string>}>(`/api/v1/harness/endpoints/${encodeURIComponent(endpoint)}/harness-settings`, {method: "PUT", body: JSON.stringify(body)}),
  runtimeToolPermission: (endpoint: string) => call<{revision: number; mode: "ask" | "always_allow"}>(
    `/api/v1/harness/endpoints/${encodeURIComponent(endpoint)}/tool-permission`),
  saveRuntimeToolPermission: (endpoint: string, body: {expected_revision: number; mode: "ask" | "always_allow"}) =>
    call<{revision: number; mode: "ask" | "always_allow"}>(`/api/v1/harness/endpoints/${encodeURIComponent(endpoint)}/tool-permission`, {method: "PUT", body: JSON.stringify(body)}),
  runtimeUpdatePolicy: (endpoint: string) => call<RuntimeUpdatePolicy>(
    `/api/v1/harness/endpoints/${encodeURIComponent(endpoint)}/update-policy`),
  saveRuntimeUpdatePolicy: (endpoint: string, body: {expected_revision: number; policy: "review" | "follow" | null}) =>
    call<RuntimeUpdatePolicy>(`/api/v1/harness/endpoints/${encodeURIComponent(endpoint)}/update-policy`, {method: "PUT", body: JSON.stringify(body)}),
  runtimePolicy: (agentId?: string) => call<RuntimePolicy>(agentId ? `/api/v1/agents/${encodeURIComponent(agentId)}/runtime-policy` : '/api/v1/runtime-policy'),
  saveRuntimePolicy: (body: {expected_revision: number; runtime_enabled: boolean | null; session_policy: SessionPolicy | null; automatic_recovery?: boolean; session_input_admissions_paused?: boolean; inherit_global_mcps?: boolean | null; broadcast_handoff_auto_claim?: boolean | null}, agentId?: string) => call<RuntimePolicy>(agentId ? `/api/v1/agents/${encodeURIComponent(agentId)}/runtime-policy` : '/api/v1/runtime-policy', {method: 'PUT', body: JSON.stringify(body)}),
  oneShotPolicy: (agentId?: string) => call<OneShotPolicy>(agentId ? `/api/v1/agents/${encodeURIComponent(agentId)}/one-shot-policy` : '/api/v1/one-shot-policy'),
  oneShotState: (agentId: string) => call<OneShotState>(`/api/v1/agents/${encodeURIComponent(agentId)}/one-shot-state`),
  cancelOneShot: (agentId: string, callId: string) => call<OneShotState>(`/api/v1/agents/${encodeURIComponent(agentId)}/one-shot-calls/${encodeURIComponent(callId)}/cancel`, {method: 'POST'}),
  mcpPreset: (endpoint: string) => call<MCPPreset>(`/api/v1/harness/endpoints/${encodeURIComponent(endpoint)}/mcp-preset`),
  saveMcpPreset: (endpoint: string, body: {expected_revision: number; servers: Array<Record<string, unknown>>}) => call<MCPPreset>(`/api/v1/harness/endpoints/${encodeURIComponent(endpoint)}/mcp-preset`, {method: 'PUT', body: JSON.stringify(body)}),
  saveOneShotPolicy: (body: {expected_revision: number; settings: Partial<OneShotSettings>}, agentId?: string) => call<OneShotPolicy>(agentId ? `/api/v1/agents/${encodeURIComponent(agentId)}/one-shot-policy` : '/api/v1/one-shot-policy', {method: 'PUT', body: JSON.stringify(body)}),
  runtimeConversationPolicy: (endpoint: string) => call<{endpoint_id: string; agent_id: string; workspace_id: string; revision: number; enabled: boolean; session_policy: "shared" | "per_sender" | "per_sender_session"}>(
    `/api/v1/harness/endpoints/${encodeURIComponent(endpoint)}/conversation-policy`),
  saveRuntimeConversationPolicy: (endpoint: string, body: {expected_revision: number; enabled: boolean; session_policy?: "shared" | "per_sender" | "per_sender_session"}) => call<{revision: number; enabled: boolean; session_policy: "shared" | "per_sender" | "per_sender_session"}>(
    `/api/v1/harness/endpoints/${encodeURIComponent(endpoint)}/conversation-policy`, {method: "PUT", body: JSON.stringify(body)}),
  authorizeRuntimeExecution: (body: {actor_agent_id: string; endpoint_id: string; actions: string[]; max_executions: number | null; expires_at: string | null}) =>
    call<{grant_id: string}>("/api/v1/harness/grants", {method: "POST", body: JSON.stringify(body)}),
  agentExecutionPolicy: (id: string) => call<AgentExecutionPolicy>(`/api/v1/agents/${encodeURIComponent(id)}/execution-policy`),
  saveAgentExecutionPolicy: (id: string, body: {expected_revision: number; execution_location: 'local' | 'remote'; local_adapter_id: string | null}) => call<AgentExecutionPolicy>(`/api/v1/agents/${encodeURIComponent(id)}/execution-policy`, {method: 'PUT', body: JSON.stringify(body)}),
  metaHarnessWorkspaces: (agent: string, signal?: AbortSignal) => call<{agent_id: string; runtime: boolean; items: Array<{workspace_id: string; display_name: string | null}>}>(
    `/api/v1/meta-harness/agents/${encodeURIComponent(agent)}/workspaces`, { signal }),
  runtimeBindings: (after?: string) => call<{
    agents: RuntimeBindingAgent[]; has_more: boolean; next_endpoint_id: string | null;
  }>(`/api/v1/harness/bindings?limit=50${after ? `&after_endpoint_id=${encodeURIComponent(after)}` : ""}`),
  executionLog: (params: URLSearchParams) => call<{
    items: ExecutionLogEntry[]; has_more: boolean; next_offset: number;
  }>(`/api/v1/harness/execution-log?${params}`),
  runtimeOperations: (after?: string) => call<{
    items: RuntimeOperationRow[]; has_more: boolean; next_operation_id: string | null;
  }>(`/api/v1/harness/outbox?limit=50${after ? `&after_operation_id=${encodeURIComponent(after)}` : ""}`),
  graph: (workspace: string, windowHours = 24, signal?: AbortSignal) =>
    call<GraphSnapshot>(
      `/api/v1/graph?workspace=${encodeURIComponent(workspace)}&window_hours=${windowHours}`,
      {signal},
    ),
  messages: (params: Record<string, string>, signal?: AbortSignal) =>
    call<{ items: MessageRow[]; page: number; page_size: number; total: number }>(
      `/api/v1/messages?${new URLSearchParams(params)}`,
      {signal},
    ),
  message: (messageId: string, signal?: AbortSignal) =>
    call<MessageRow>(`/api/v1/messages/${encodeURIComponent(messageId)}`, {signal}),
  // Unread messages addressed to the operator (badge, toast, divider).
  // `since` keeps only deliveries created after that timestamp.
  operatorUnread: (since?: string | null) =>
    call<OperatorUnread>(
      `/api/v1/operator/unread-count${since ? `?${new URLSearchParams({ since })}` : ""}`,
    ),
  conversationPeers: (agent: string) =>
    call<{ items: ConversationPeer[]; failed_count: number }>(
      `/api/v1/conversations/peers?agent=${encodeURIComponent(agent)}`,
    ),
  // Semantic search over message content. Throws ApiError with code
  // EMBEDDINGS_UNAVAILABLE (HTTP 503) when the embedding provider is off /
  // the [embeddings] extra is absent - the caller degrades gracefully.
  searchMessages: (q: string, k = 10) =>
    call<MessageSearchResult>(
      `/api/v1/messages/search?q=${encodeURIComponent(q)}&k=${k}`,
    ),
  handoffs: (workspace?: string, filters: Record<string, string> = {}, signal?: AbortSignal) => {
    const params = new URLSearchParams(filters);
    if (workspace) params.set("workspace", workspace);
    const query = params.toString();
    return call<{ items: GraphHandoff[] }>(
      `/api/v1/handoffs${query ? `?${query}` : ""}`,
      {signal},
    );
  },
  sessions: (workspace?: string) =>
    call<{ items: SessionRow[] }>(
      `/api/v1/sessions${workspace ? `?workspace=${encodeURIComponent(workspace)}` : ""}`,
    ),
  // Paged event log with optional equality filters (workspace/stream/type/
  // agent/trace) + cursor (after/limit). Omitting them keeps the legacy shape.
  events: (params: Record<string, string>) =>
    call<{ items: NexusEvent[]; next_cursor: number }>(
      `/api/v1/events?${new URLSearchParams(params)}`,
    ),
  eventTimeline: (params: Record<string, string>) =>
    call<EventTimeline>(
      `/api/v1/events/timeline?${new URLSearchParams(params)}`,
    ),
  // Distinct event types present (scoped by workspace), for the type filter.
  eventTypes: (workspace?: string) =>
    call<{ items: string[] }>(
      `/api/v1/events/types${workspace ? `?workspace=${encodeURIComponent(workspace)}` : ""}`,
    ),
  // The rich workspace list (operator overview): every known workspace, not
  // just the ones with a live session.
  workspaces: () =>
    call<{ workspaces: WorkspaceListItem[] }>("/api/v1/workspaces"),
  // Message-distribution analytics for ONE workspace over a window.
  workspaceAnalytics: (workspaceId: string, window: AnalyticsWindow = "24h") =>
    call<WorkspaceAnalytics>(
      `/api/v1/workspaces/${encodeURIComponent(workspaceId)}/analytics?window=${window}`,
    ),
  // Coordination-health report for ONE workspace over a window (spec
  // 7df9b1e0). Operator surface, NOT gated by feature_health; an unknown
  // workspace is a 404 (unlike analytics' zeroed 200).
  workspaceHealth: (workspaceId: string, window: HealthWindow = "24h") =>
    call<WorkspaceHealth>(
      `/api/v1/workspaces/${encodeURIComponent(workspaceId)}/health?window=${window}`,
    ),
  // Workspace memory browse/search over ONE workspace (spec 8928b320 FR8).
  // The server DECLARES the effective ranking in search_mode
  // (semantic | lexical | recent); items are lean (content_preview).
  memories: (params: Record<string, string>) =>
    call<{ search_mode: string; count: number; items: MemoryItem[] }>(
      `/api/v1/memory?${new URLSearchParams(params)}`,
    ),
  memoryDetail: (workspace: string, memoryId: string) =>
    call<MemoryDetail>(
      `/api/v1/memory/${encodeURIComponent(memoryId)}?workspace=${encodeURIComponent(workspace)}`,
    ),
  // Operator curation: PHYSICAL delete, no event (BR9); operator-only.
  deleteMemory: (workspace: string, memoryId: string) =>
    call<{ memory_id: string; deleted: boolean }>(
      `/api/v1/memory/${encodeURIComponent(memoryId)}?workspace=${encodeURIComponent(workspace)}`,
      { method: "DELETE" },
    ),
  artifacts: (params: Record<string, string>) =>
    call<ArtifactPage>(
      `/api/v1/artifacts?${new URLSearchParams(params)}`,
    ),
  artifactDetail: (workspace: string, artifactId: string, includeContent = true) =>
    call<ArtifactDetail>(
      `/api/v1/artifacts/${encodeURIComponent(artifactId)}?workspace=${encodeURIComponent(workspace)}&include_content=${includeContent}`,
    ),
  artifactBlob: (workspace: string, artifactId: string) =>
    fetchBlob(
      `/api/v1/artifacts/${encodeURIComponent(artifactId)}/content?workspace=${encodeURIComponent(workspace)}`,
    ),
  uploadMetaHarnessArtifact: uploadArtifact,
  agents: () => call<{ items: AgentRow[] }>("/api/v1/agents"),
  agentRuntimeOverview: (agentId: string, after = 0, signal?: AbortSignal) => call<AgentRuntimeOverview>(
    `/api/v1/agents/${encodeURIComponent(agentId)}/runtime-administration?after=${after}`, {signal}),
  agentRuntimeExecution: (agentId: string, operationId: string, executorId: string, signal?: AbortSignal) => call<import('./runtimeApi').RuntimeOperation>(
    `/api/v1/agents/${encodeURIComponent(agentId)}/runtime-executions/${encodeURIComponent(operationId)}?executor_id=${encodeURIComponent(executorId)}`, {signal}),
  createAgent: (body: {
    agent_id: string;
    role?: string;
    capabilities?: string[];
    metadata?: Record<string, unknown>;
    preset_id?: string;
    permissions?: PermissionFlags;
    // Display color (spec 2d6920f4): "#RRGGBB" or null/omitted = auto.
    color?: string | null;
    avatar?: string | null;
  }) =>
    call<AgentRow & { api_key: string }>("/api/v1/agents", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  updateAgent: (
    agentId: string,
    body: {
      is_active?: boolean;
      role?: string;
      // Already accepted + persisted by PATCH /agents/{id} (UpdateAgentBody);
      // the typed client just never exposed them, blocking an edit flow.
      capabilities?: string[];
      metadata?: Record<string, unknown>;
      preset_id?: string | null;
      permissions?: PermissionFlags | null;
      // Full-overwrite tag scoping fields (F1): explicit null resets.
      // Fail-closed: unregistered keys/values are rejected with 400/422.
      tags?: TagMap | null;
      comm_scope?: CommScope | null;
      // Display color (spec 2d6920f4): present-in-payload overwrite; an
      // explicit null resets to auto-by-identity, omitted leaves it unchanged.
      color?: string | null;
      avatar?: string | null;
    },
  ) =>
    call<AgentRow>(`/api/v1/agents/${encodeURIComponent(agentId)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  presets: () => call<PresetsPayload>("/api/v1/presets"),
  createPreset: (body: {
    name: string;
    description?: string;
    flags: PermissionFlags;
  }) =>
    call<PresetRow>("/api/v1/presets", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  updatePreset: (
    presetId: string,
    body: { name?: string; description?: string; flags?: PermissionFlags },
  ) =>
    call<PresetRow>(`/api/v1/presets/${encodeURIComponent(presetId)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  deletePreset: (presetId: string) =>
    call<{ deleted: boolean }>(
      `/api/v1/presets/${encodeURIComponent(presetId)}`,
      { method: "DELETE" },
    ),
  // Central tag catalog (F1): the operator-managed, fail-closed registry
  // behind agent tags, audience selectors and the "tag" routing strategy.
  tags: () => call<{ items: TagKeyRow[] }>("/api/v1/tags"),
  createTagKey: (body: { key: string; description?: string }) =>
    call<{ key: string }>("/api/v1/tags", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  createTagValue: (key: string, body: { value: string; description?: string }) =>
    call<{ key: string; value: string }>(
      `/api/v1/tags/${encodeURIComponent(key)}/values`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  // Both deletes 409 with code TAG_IN_USE + a details payload naming every
  // agent/selector still referencing the entry (never a cascade).
  deleteTagKey: (key: string) =>
    call<{ key: string; deleted: boolean }>(
      `/api/v1/tags/${encodeURIComponent(key)}`,
      { method: "DELETE" },
    ),
  deleteTagValue: (key: string, value: string) =>
    call<{ key: string; value: string; deleted: boolean }>(
      `/api/v1/tags/${encodeURIComponent(key)}/values/${encodeURIComponent(value)}`,
      { method: "DELETE" },
    ),
  // Central capability catalog (migration 014): the operator-managed,
  // fail-closed registry behind agent capabilities and "capability" targets.
  capabilities: () => call<{ items: CapabilityRow[] }>("/api/v1/capabilities"),
  createCapability: (body: { name: string; description?: string }) =>
    call<CapabilityRow>("/api/v1/capabilities", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  // Deletes 409 with code CAPABILITY_IN_USE + a details payload naming every
  // agent still owning the name (never a cascade).
  deleteCapability: (name: string) =>
    call<{ name: string; deleted: boolean }>(
      `/api/v1/capabilities/${encodeURIComponent(name)}`,
      { method: "DELETE" },
    ),
  // Governance policies (spec ffef15bf): the operator CRUD behind the
  // Policies screen. Enforcement failures surface to AGENTS as
  // POLICY_DENIED (403) / QUOTA_EXCEEDED (429); this surface only manages
  // the rules and works with feature_governance OFF.
  governancePolicies: () =>
    call<{ items: GovernancePolicy[] }>("/api/v1/governance/policies"),
  createGovernancePolicy: (body: {
    subject_kind: PolicySubjectKind;
    subject_value?: string | null;
    action: PolicyAction;
    limit_kind: PolicyLimitKind;
    limit_value?: number | null;
    window?: PolicyWindow | null;
    enabled?: boolean;
  }) =>
    call<GovernancePolicy>("/api/v1/governance/policies", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  updateGovernancePolicy: (
    policyId: string,
    body: {
      subject_kind?: PolicySubjectKind;
      subject_value?: string | null;
      action?: PolicyAction;
      limit_kind?: PolicyLimitKind;
      limit_value?: number | null;
      window?: PolicyWindow | null;
      enabled?: boolean;
    },
  ) =>
    call<GovernancePolicy>(
      `/api/v1/governance/policies/${encodeURIComponent(policyId)}`,
      { method: "PATCH", body: JSON.stringify(body) },
    ),
  deleteGovernancePolicy: (policyId: string) =>
    call<{ policy_id: string; deleted: boolean }>(
      `/api/v1/governance/policies/${encodeURIComponent(policyId)}`,
      { method: "DELETE" },
    ),
  // Named, versioned policy catalog (spec 80624c1a, migration 022): operator
  // CRUD over policy headers + append-only version publishing. Pure staging —
  // nothing is enforced until an agent binds a policy. The envelope is
  // unwrapped by call<T>; POST/GET/PATCH bring the version history, list()
  // returns headers only.
  policies: () => call<{ items: PolicyRecord[] }>("/api/v1/policies"),
  policy: (policyId: string) =>
    call<PolicyRecord>(`/api/v1/policies/${encodeURIComponent(policyId)}`),
  // Unknown fields -> 422 VALIDATION_ERROR; a duplicate name -> 422.
  createPolicy: (body: { name: string; description?: string }) =>
    call<PolicyRecord>("/api/v1/policies", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  updatePolicy: (
    policyId: string,
    body: { name?: string; description?: string },
  ) =>
    call<PolicyRecord>(`/api/v1/policies/${encodeURIComponent(policyId)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  // 409 POLICY_IN_USE (details: {policy_id, agents}) while any agent binds it.
  deletePolicy: (policyId: string) =>
    call<{ deleted: boolean; policy_id: string }>(
      `/api/v1/policies/${encodeURIComponent(policyId)}`,
      { method: "DELETE" },
    ),
  // Publish the next immutable version (MAX+1, append-only). An empty body {}
  // is valid (a version with no restriction). `audience` is a comm_scope
  // envelope; `governance` is a list of subject-less rules.
  publishPolicyVersion: (
    policyId: string,
    body: { audience?: CommScope; governance?: PolicyRule[] },
  ) =>
    call<PolicyVersion>(
      `/api/v1/policies/${encodeURIComponent(policyId)}/versions`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  policyVersions: (policyId: string) =>
    call<{ items: PolicyVersion[] }>(
      `/api/v1/policies/${encodeURIComponent(policyId)}/versions`,
    ),
  // FR10/FR12: read an agent's CURRENT binding set, reshaped into the same
  // {globals, inline} shape the PUT accepts (round-trip-stable) so the C2 editor
  // pre-populates without a blind overwrite. Operator-only. Unknown agent -> 404.
  agentPolicies: (agentId: string) =>
    call<AgentBindings>(
      `/api/v1/agents/${encodeURIComponent(agentId)}/policies`,
    ),
  // FR10 (contract api_101afea2): replace an agent's FULL binding set — N
  // global references (latest/pinned) + at most one inline policy. Operator-
  // only; consumed by the C2 agent-policy editor.
  setAgentPolicies: (
    agentId: string,
    body: {
      globals: {
        policy_id: string;
        mode: "latest" | "pinned";
        pinned_version?: number;
      }[];
      inline?: { audience?: CommScope; governance?: PolicyRule[] };
    },
  ) =>
    call<{ agent_id: string; effective_policies: string[] }>(
      `/api/v1/agents/${encodeURIComponent(agentId)}/policies`,
      { method: "PUT", body: JSON.stringify(body) },
    ),
  guardrailGroups: () =>
    call<{ items: AgentGroupRecord[] }>("/api/v1/guardrails/groups"),
  createGuardrailGroup: (body: { name: string; description?: string }) =>
    call<AgentGroupRecord>("/api/v1/guardrails/groups", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  guardrailGroup: (groupId: string) =>
    call<AgentGroupRecord>(
      `/api/v1/guardrails/groups/${encodeURIComponent(groupId)}`,
    ),
  updateGuardrailGroup: (
    groupId: string,
    body: { name?: string; description?: string },
  ) =>
    call<AgentGroupRecord>(
      `/api/v1/guardrails/groups/${encodeURIComponent(groupId)}`,
      { method: "PATCH", body: JSON.stringify(body) },
    ),
  deleteGuardrailGroup: (groupId: string) =>
    call<{ deleted: boolean; group_id: string }>(
      `/api/v1/guardrails/groups/${encodeURIComponent(groupId)}`,
      { method: "DELETE" },
    ),
  addGuardrailGroupMember: (groupId: string, body: { agent_id: string }) =>
    call<AgentGroupMember>(
      `/api/v1/guardrails/groups/${encodeURIComponent(groupId)}/members`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  removeGuardrailGroupMember: (groupId: string, agentId: string) =>
    call<{ deleted: boolean; group_id: string; agent_id: string }>(
      `/api/v1/guardrails/groups/${encodeURIComponent(groupId)}/members/${encodeURIComponent(agentId)}`,
      { method: "DELETE" },
    ),
  guardrails: () => call<{ items: GuardrailRecord[] }>("/api/v1/guardrails"),
  guardrail: (guardrailId: string) =>
    call<GuardrailRecord>(
      `/api/v1/guardrails/${encodeURIComponent(guardrailId)}`,
    ),
  createGuardrail: (body: { name: string; description?: string }) =>
    call<GuardrailRecord>("/api/v1/guardrails", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  updateGuardrail: (
    guardrailId: string,
    body: { name?: string; description?: string },
  ) =>
    call<GuardrailRecord>(
      `/api/v1/guardrails/${encodeURIComponent(guardrailId)}`,
      { method: "PATCH", body: JSON.stringify(body) },
    ),
  deleteGuardrail: (guardrailId: string) =>
    call<{ deleted: boolean; guardrail_id: string }>(
      `/api/v1/guardrails/${encodeURIComponent(guardrailId)}`,
      { method: "DELETE" },
    ),
  addGuardrailVersion: (
    guardrailId: string,
    body: {
      status?: GuardrailVersionStatus;
      evaluator_kind: GuardrailEvaluatorKind;
      evaluator_config: Record<string, unknown>;
      surfaces: GuardrailSurface[];
      field_targets: string[];
    },
  ) =>
    call<GuardrailVersion>(
      `/api/v1/guardrails/${encodeURIComponent(guardrailId)}/versions`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  guardrailVersions: (guardrailId: string) =>
    call<{ items: GuardrailVersion[] }>(
      `/api/v1/guardrails/${encodeURIComponent(guardrailId)}/versions`,
    ),
  updateGuardrailVersionStatus: (
    guardrailId: string,
    version: number,
    body: { status: GuardrailVersionStatus },
  ) =>
    call<GuardrailVersion>(
      `/api/v1/guardrails/${encodeURIComponent(guardrailId)}/versions/${version}`,
      { method: "PATCH", body: JSON.stringify(body) },
    ),
  guardrailAssignments: (params: Record<string, string> = {}) =>
    call<{ items: GuardrailAssignment[] }>(
      `/api/v1/guardrails/assignments?${new URLSearchParams(params)}`,
    ),
  createGuardrailAssignment: (body: {
    scope_kind: GuardrailScopeKind;
    group_id?: string | null;
    capability?: string | null;
    guardrail_id: string;
    version_mode?: GuardrailVersionMode;
    pinned_version?: number | null;
    mode?: GuardrailMode;
    priority?: number;
    enabled?: boolean;
  }) =>
    call<GuardrailAssignment>("/api/v1/guardrails/assignments", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  updateGuardrailAssignment: (
    assignmentId: string,
    body: { mode?: GuardrailMode; priority?: number; enabled?: boolean },
  ) =>
    call<GuardrailAssignment>(
      `/api/v1/guardrails/assignments/${encodeURIComponent(assignmentId)}`,
      { method: "PATCH", body: JSON.stringify(body) },
    ),
  deleteGuardrailAssignment: (assignmentId: string) =>
    call<{ deleted: boolean; assignment_id: string }>(
      `/api/v1/guardrails/assignments/${encodeURIComponent(assignmentId)}`,
      { method: "DELETE" },
    ),
  guardrailDenials: (params: Record<string, string>) =>
    call<{
      items: GuardrailDenial[];
      next_cursor: number;
      s6_behavior: string;
    }>(`/api/v1/guardrails/denials?${new URLSearchParams(params)}`),
  // Communication presets (spec 6f961722, migration 023): operator CRUD over
  // preset headers + append-only version publishing + the SINGLE-SOURCE per-
  // agent binding. Pure STAGING — nothing surfaces until an agent binds a preset
  // (its whoami then carries the resolved style). Operator-only; NOT MCP tools
  // (stdio/http parity intact). The envelope is unwrapped by call<T>;
  // POST/GET/PATCH bring the version history, list() returns headers only.
  commPresets: () =>
    call<{ items: CommPresetRecord[] }>("/api/v1/comm-presets"),
  commPreset: (presetId: string) =>
    call<CommPresetRecord>(
      `/api/v1/comm-presets/${encodeURIComponent(presetId)}`,
    ),
  // Unknown fields -> 422 VALIDATION_ERROR; a duplicate name -> 422.
  createCommPreset: (body: { name: string; description?: string }) =>
    call<CommPresetRecord>("/api/v1/comm-presets", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  updateCommPreset: (
    presetId: string,
    body: { name?: string; description?: string },
  ) =>
    call<CommPresetRecord>(
      `/api/v1/comm-presets/${encodeURIComponent(presetId)}`,
      { method: "PATCH", body: JSON.stringify(body) },
    ),
  // 409 COMM_PRESET_IN_USE (details: {preset_id, agents}) while any agent binds it.
  deleteCommPreset: (presetId: string) =>
    call<{ deleted: boolean; preset_id: string }>(
      `/api/v1/comm-presets/${encodeURIComponent(presetId)}`,
      { method: "DELETE" },
    ),
  // Publish the next immutable version (MAX+1, append-only). An empty body {} is
  // valid (a version with no directing content). `content` is the closed
  // dimension dict ({tone, format, ...}); empty/whitespace dimensions are dropped.
  publishCommPresetVersion: (
    presetId: string,
    body: { content?: CommContent },
  ) =>
    call<CommPresetVersion>(
      `/api/v1/comm-presets/${encodeURIComponent(presetId)}/versions`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  commPresetVersions: (presetId: string) =>
    call<{ items: CommPresetVersion[] }>(
      `/api/v1/comm-presets/${encodeURIComponent(presetId)}/versions`,
    ),
  // Read an agent's CURRENT single binding, reshaped into the same
  // {inline, global} shape the PUT accepts (round-trip-stable) plus the resolved
  // block so the editor pre-populates and previews. Operator-only; unknown
  // agent -> 404.
  agentCommunication: (agentId: string) =>
    call<AgentCommunication>(
      `/api/v1/agents/${encodeURIComponent(agentId)}/communication`,
    ),
  // Replace an agent's SINGLE communication binding: inline content XOR a global
  // reference ({preset_id, mode, pinned_version?}). Passing NEITHER clears it.
  // Operator-only; both sides -> 422, unknown preset -> 404, missing pin -> 422.
  setAgentCommunication: (
    agentId: string,
    body: { inline?: CommContent; global?: CommGlobalRef },
  ) =>
    call<{ agent_id: string; communication: CommResolvedBlock | null }>(
      `/api/v1/agents/${encodeURIComponent(agentId)}/communication`,
      { method: "PUT", body: JSON.stringify(body) },
    ),
  // HITL approvals (spec 2948b2a2): operator-only. status defaults to
  // "pending" server-side; pass "approved" / "rejected" / "all" to widen.
  approvals: (workspace: string, status?: string, offset = 0) =>
    call<{ items: ApprovalRow[] }>(
      `/api/v1/approvals?workspace=${encodeURIComponent(workspace)}${
        (status ? `&status=${encodeURIComponent(status)}` : "") + `&limit=100&offset=${offset}`
      }`,
    ),
  approvalDetail: (approvalId: string, signal?: AbortSignal) =>
    call<ApprovalDetail>(
      `/api/v1/approvals/${encodeURIComponent(approvalId)}`,
      {signal},
    ),
  // 409 CONFLICT when already decided (the first decision survives; its
  // details ride ApiError.details).
  archiveApproval: (approvalId: string) => call<ApprovalRow>(
    `/api/v1/approvals/${encodeURIComponent(approvalId)}/archive`, {method: "POST"}),
  decideApproval: (
    approvalId: string,
    decision: "approve" | "reject",
    justification?: string,
    response?: Record<string, unknown>,
    expectedDecisionRevision?: number,
  ) =>
    call<ApprovalDecision>(
      `/api/v1/approvals/${encodeURIComponent(approvalId)}/decision`,
      {
        method: "POST",
        body: JSON.stringify(
          { decision, ...(justification ? { justification } : {}), ...(response !== undefined ? { response } : {}),
            ...(expectedDecisionRevision !== undefined ? {expected_decision_revision: expectedDecisionRevision} : {}) },
        ),
      },
    ),
  // Direct message sent AS the reserved "operator" identity. Empty subject
  // is omitted so the server default ("Operator steering") applies.
  steerMessage: (
    workspace: string,
    toAgentId: string,
    subject: string,
    body: string,
  ) =>
    call<SteeringResult>("/api/v1/steering/messages", {
      method: "POST",
      body: JSON.stringify({
        workspace,
        to_agent_id: toAgentId,
        subject: subject || undefined,
        body,
      }),
    }),
  metaHarnessSend: (body: {
    workspace: string;
    kind: MetaHarnessKind;
    audience: MetaHarnessAudience;
    to_agent_id?: string;
    subject?: string;
    body: string;
    artifact_ids?: string[];
  }) =>
    call<MetaHarnessSendResult>("/api/v1/meta-harness/send", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  regenerateKey: (agentId: string) =>
    call<{ agent_id: string; api_key: string; rotated_at: string }>(
      `/api/v1/agents/${encodeURIComponent(agentId)}/regenerate-key`,
      { method: "POST" },
    ),
  deleteAgent: (agentId: string) =>
    call<{ deleted: boolean }>(`/api/v1/agents/${encodeURIComponent(agentId)}`, {
      method: "DELETE",
    }),
  closeSession: (sessionId: string) =>
    call<{ session_id: string; status: string }>(
      `/api/v1/sessions/${encodeURIComponent(sessionId)}/close`,
      { method: "POST" },
    ),
  cancelHandoff: (handoffId: string, workspace: string) =>
    call<{ handoff_id: string; status: string }>(
      `/api/v1/handoffs/${encodeURIComponent(handoffId)}/cancel?workspace=${encodeURIComponent(workspace)}`,
      { method: "POST" },
    ),
  // Verifier-only verdict on a VERIFYING handoff (R-I4, POST .../verify).
  // NOT operator-only: the backend applies the domain rule (dynamic verifier
  // + anti-self-verification), so a 403 means "not the eligible verifier".
  verifyHandoff: (
    handoffId: string,
    workspace: string,
    verdict: "pass" | "fail",
    feedback?: string,
    claimEpoch?: number,
  ) =>
    call<{ handoff_id: string; status: string; verified_by?: string }>(
      `/api/v1/workspaces/${encodeURIComponent(workspace)}/handoffs/${encodeURIComponent(handoffId)}/verify`,
      {
        method: "POST",
        body: JSON.stringify({ verdict, ...(feedback ? { feedback } : {}), claim_epoch: claimEpoch }),
      },
    ),
  prune: (dryRun: boolean) =>
    call<Record<string, unknown>>(`/api/v1/admin/prune?dry_run=${dryRun}`, {
      method: "POST",
    }),
  reset: (keepAgents: boolean) =>
    call<Record<string, unknown>>(
      `/api/v1/admin/reset?keep_agents=${keepAgents}`,
      { method: "POST" },
    ),
  resetStatus: () => call<Record<string, unknown>>("/api/v1/admin/reset"),
  settings: () => call<{ items: SettingItem[] }>("/api/v1/settings"),
  updateSettings: (changes: Record<string, unknown>) =>
    call<{ applied: Record<string, unknown> }>("/api/v1/settings", {
      method: "PATCH",
      body: JSON.stringify(changes),
    }),
  resetSettings: () =>
    call<{ cleared: string[] }>("/api/v1/settings/reset", { method: "POST" }),
  metricsSummary: () =>
    call<MetricsSummary>("/api/v1/metrics/local/summary"),
  metricsPublishHealth: () =>
    call<MetricsPublishHealth>("/api/v1/metrics/publish-health"),
  publishMetrics: () =>
    call<Record<string, unknown>>("/api/v1/metrics/publish", { method: "POST" }),
  info: () => call<NexusInfo>("/api/v1/info"),
  // I8 replay/export: download the workspace event log as NDJSON. `params` may
  // carry stream/trace/since_event_id/until_event_id to narrow the recorte.
  exportEventLog: (workspaceId: string, params: Record<string, string> = {}) => {
    const qs = new URLSearchParams(params).toString();
    const path = `/api/v1/workspaces/${encodeURIComponent(workspaceId)}/events/export${
      qs ? `?${qs}` : ""
    }`;
    return downloadExport(path, `okto-nexus-events-${workspaceId.slice(0, 8)}.ndjson`);
  },
};
