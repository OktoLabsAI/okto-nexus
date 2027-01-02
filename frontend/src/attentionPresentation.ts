import type { AttentionAction, AttentionFilters, AttentionKind, AttentionOccurrence, AttentionPage, AttentionState, DeliveryAnswer } from './attentionTypes';

export const attentionKinds: Record<AttentionKind, { title: string; reason: string }> = {
  approval_pending: { title: 'An action needs your approval', reason: 'The agent waits until you approve or refuse it.' },
  native_permission_pending: { title: 'An agent asks for permission', reason: 'The agent waits until you allow or refuse the request.' },
  native_question_pending: { title: 'An agent has a question for you', reason: 'The agent waits for your answer.' },
  question_waiting_for_agent: { title: 'A question waits for another agent', reason: 'Only that agent can answer it.' },
  verification_pending: { title: 'Finished work needs a check', reason: 'An agent finished a handoff. Somebody must check the result.' },
  execution_outcome_unknown: { title: 'The result of some work is unknown', reason: 'Nexus could not confirm if this work finished. Look at it before you start it again.' },
  delivery_parked: { title: 'An agent did not confirm a message', reason: 'It got the message five times, and Nexus does not send it again.' },
  runtime_recovery_attention: { title: 'Work stopped and was not recovered', reason: 'Nexus kept this work after an interruption. It needs a decision.' },
  execution_authority_blocking: { title: 'Work is blocked by a change of permission', reason: 'The permission or the configuration of the agent changed while work was waiting.' },
  executor_disconnected_with_work: { title: 'A machine is offline and has work', reason: 'The work continues when this machine connects again.' },
  handoff_unclaimed_aged: { title: 'Nobody took this handoff', reason: 'It has been open for a long time without an agent.' },
  result_unseen: { title: 'A result is ready', reason: 'You did not open it yet.' },
  cleanup_attention: { title: 'A cleanup did not finish', reason: 'Nexus could not confirm that temporary data was removed.' },
  external_blocked: { title: 'An observed harness waits for input', reason: 'Answer it in its own terminal. Nexus only observes this harness.' },
  external_completion_unseen: { title: 'An observed harness finished', reason: 'Nexus only observes this harness and cannot confirm the result.' },
  external_observation_stale: { title: 'An observed harness stopped reporting', reason: 'Nexus does not know what this harness does now.' },
};

export const attentionActionLabels: Record<AttentionAction, string> = {
  inspect_approval: 'See the action', respond_native: 'Answer', decide_native: 'Decide',
  inspect_handoff: 'Open handoff', verify_handoff: 'Check the work', inspect_operation: 'See the work',
  inspect_recovery: 'See the work', review_authority: 'See the permission', inspect_executor: 'See the machine',
  inspect_result: 'See the result', inspect_cleanup: 'See the cleanup', inspect_delivery: 'See the message',
  decide_approval: 'Decide', send_again: 'Send again', dismiss_delivery: 'Dismiss',
  inspect_external_observation: 'See the report',
};

const actionOrder: AttentionAction[] = [
  'respond_native', 'decide_native', 'decide_approval', 'verify_handoff', 'inspect_cleanup',
  'inspect_result', 'inspect_recovery', 'review_authority', 'inspect_delivery',
  'inspect_executor', 'inspect_approval', 'inspect_handoff', 'inspect_operation', 'inspect_external_observation',
];
const reviewActions = new Set<AttentionAction>(['respond_native', 'decide_native', 'decide_approval', 'verify_handoff', 'review_authority']);

/** The mobile app says the same: src/nexus/waiting.ts. */
const unconfirmed = (agent: string, again: boolean) => `${agent} got this message five times and did not confirm it. ${again
  ? 'The work may be done already. If you send the message again, the agent can do it twice.'
  : 'This agent is disabled, so you cannot send the message again.'}`;

export function attentionDescription(item: Pick<AttentionOccurrence, 'kind'> & Partial<Pick<AttentionOccurrence, 'resolution' | 'agent_id' | 'allowed_actions'>>) {
  const description = Object.hasOwn(attentionKinds, item.kind) ? attentionKinds[item.kind]
    : { title: 'Something needs attention', reason: 'Open it to see its current state.' };
  if (item.kind.startsWith('external_')) return description;
  if (item.resolution === 'expired') return { ...description, reason: 'This request expired.' };
  if (item.resolution === 'resolved' && item.kind !== 'result_unseen') {
    return { ...description, reason: 'This is resolved.' };
  }
  const answers = item.kind === 'delivery_parked' ? deliveryAnswers({ allowed_actions: item.allowed_actions ?? [] }) : [];
  if (answers.length) return { ...description, reason: unconfirmed(item.agent_id ?? 'The agent', answers.includes('send_again')) };
  return description;
}

export function primaryAttentionAction(item: Pick<AttentionOccurrence, 'allowed_actions' | 'resolution' | 'freshness'> & Partial<Pick<AttentionOccurrence, 'source_type' | 'kind'>>): AttentionAction | null {
  if (item.source_type === 'external_observation' || item.kind?.startsWith('external_'))
    return item.allowed_actions.includes('inspect_external_observation') ? 'inspect_external_observation' : null;
  return actionOrder.find(action => item.allowed_actions.includes(action)
    && (item.resolution === 'open' && item.freshness === 'current' || !reviewActions.has(action))) ?? null;
}

/** What the person can do with a message that the agent did not confirm. Empty when Nexus does not offer it. */
export function deliveryAnswers(item: Pick<AttentionOccurrence, 'allowed_actions'>): DeliveryAnswer[] {
  return (['send_again', 'dismiss'] as const).filter(answer => item.allowed_actions.includes(answer === 'dismiss' ? 'dismiss_delivery' : answer));
}

/** The first line of a message, without the signs of a heading or a list. */
export const firstLine = (text: string): string =>
  text.split('\n').map(line => line.replace(/^\s*(?:#+|[-*>])\s+/, '').replaceAll('**', '').trim()).find(Boolean) ?? '';

export function attentionAge(timestamp: string, now = Date.now()): string {
  const start = Date.parse(timestamp);
  if (!Number.isFinite(start) || !Number.isFinite(now)) return 'Unknown age';
  const minutes = Math.floor(Math.max(0, now - start) / 60000);
  if (minutes < 1) return 'Just now';
  if (minutes < 60) return `${minutes}m ago`;
  if (minutes < 1440) return `${Math.floor(minutes / 60)}h ago`;
  return `${Math.floor(minutes / 1440)}d ago`;
}

export function attentionSnoozeUntil(minutes: number, now = Date.now()): string {
  if (![15, 60, 1440].includes(minutes) || !Number.isFinite(now)) throw new Error('Choose a supported snooze duration.');
  return new Date(now + minutes * 60000).toISOString();
}

export function visibleAttentionPage(state: Pick<AttentionState, 'status' | 'page'>, filters: AttentionFilters): AttentionPage | null {
  if (state.status === 'forbidden' || state.status === 'disabled' || !state.page) return null;
  const expected = { ...filters, state: filters.state ?? 'active', seen: filters.seen ?? 'all' };
  const keys: (keyof AttentionFilters)[] = ['workspace_id', 'agent_id', 'category', 'kind', 'state', 'priority', 'seen'];
  return keys.every(key => state.page!.filters[key] === expected[key]) ? state.page : null;
}

export function changeAttentionFilter<Key extends keyof AttentionFilters>(filters: AttentionFilters, key: Key, value: AttentionFilters[Key]): AttentionFilters {
  const next = { ...filters };
  if (value === undefined) delete next[key]; else next[key] = value;
  // Snoozed occurrences are deliberately inactive in the canonical projection.
  if (key === 'seen' && value === 'snoozed') next.state = 'all';
  return next;
}

export function nextAttentionFocus(previous: string[], current: string[], removed: string): string | null {
  if (current.includes(removed)) return removed;
  const position = previous.indexOf(removed);
  if (position >= 0) {
    const next = previous.slice(position + 1).find(id => current.includes(id));
    if (next) return next;
    const prior = previous.slice(0, position).reverse().find(id => current.includes(id));
    if (prior) return prior;
  }
  return current[0] ?? null;
}

export function attentionSourceLabel(source: string): string {
  const labels: Record<string, string> = {
    approval: 'Approval', execution_native_request: 'Native request', handoff: 'Handoff',
    execution_operation: 'Execution operation', delivery_operation: 'Delivery operation',
    message_delivery: 'Message delivery', runtime_pending_delivery: 'Recovery record',
    execution_executor: 'Execution host', execution_result: 'Execution result',
    runtime_result: 'Runtime result', runtime_result_maintenance: 'Cleanup record',
    external_observation: 'Observed external instance',
  };
  return Object.hasOwn(labels, source) ? labels[source] : 'Source record';
}
