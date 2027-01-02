// Who the person can talk to, and the one line that says what happens now.
import type {AgentRow, ConversationPeer, MessageRow} from './api';
import type {ConsoleAgent} from './agentConsoleApi';
import {isWorking, machineProblem} from './agentConsolePresentation';
import {identities, type AgentIdentity} from './agentIdentity';

export interface Contact {id: string; name: string; identity: AgentIdentity; agent: AgentRow; console: ConsoleAgent | null; lastAt: string | null}

/** The most recent activity is first, also when it was with another agent. Agents without one follow by name. */
export function contactList(consoles: ConsoleAgent[], agents: AgentRow[], peers: ConversationPeer[]): Contact[] {
  const own = new Map(consoles.map(item => [item.agent_id, item])), talked = new Map(peers.map(item => [item.peer, item.last_at]));
  const who = identities(agents, consoles);
  return agents.filter(agent => agent.agent_id !== 'operator' && (agent.is_active || talked.has(agent.agent_id))).map(agent => ({
    id: agent.agent_id, agent, console: own.get(agent.agent_id) ?? null,
    lastAt: [talked.get(agent.agent_id), own.get(agent.agent_id)?.conversations?.[0]?.last_opened_at].filter(Boolean).sort().pop() ?? null,
    name: who(agent.agent_id).name, identity: who(agent.agent_id),
  })).sort((a, b) => (b.lastAt ?? '').localeCompare(a.lastAt ?? '') || a.name.localeCompare(b.name));
}

type Exchanged = Pick<MessageRow, 'from_agent_id' | 'deliveries' | 'separate'>;
const withPerson = (message: Exchanged) => message.from_agent_id === 'operator' || message.deliveries.some(item => item.recipient_agent_id === 'operator');

/** Who receives a message that is not with the person. The agent of this conversation is not repeated. */
export function otherRecipients(contact: Pick<Contact, 'id'>, message: Exchanged): string[] | null {
  if (withPerson(message) || message.from_agent_id !== contact.id) return null;
  return message.deliveries.map(item => item.recipient_agent_id);
}

/** Messages that follow each other between the same agents show the sender once. */
export function continues(previous: Exchanged | undefined, message: Exchanged): boolean {
  const route = (item: Exchanged) => JSON.stringify([item.from_agent_id, withPerson(item) ? null : item.deliveries.map(row => row.recipient_agent_id).sort()]);
  return !!previous && route(previous) === route(message);
}

export type SeparateState = 'waiting' | 'running' | 'silent';
type Question = Pick<MessageRow, 'message_id' | 'from_agent_id' | 'separate' | 'handoff'>;
/** What each agent does with a question outside its conversation. An answer can arrive before the state changes. */
export function separateSessions(message: Question, messages: Question[]): {agentId: string; state: SeparateState}[] {
  return (message.separate?.asked ?? []).flatMap<{agentId: string; state: SeparateState}>(({agent_id: agentId, state}) => {
    if (messages.some(row => row.from_agent_id === agentId && row.separate?.answers === message.message_id)) return [];
    if (state === 'waiting' || state === 'running') return [{agentId, state}];
    // The state of the work already says how it ended.
    return state === 'skipped' || message.handoff ? [] : [{agentId, state: 'silent'}];
  });
}
export const asksNow = (messages: Question[]): boolean => messages.some(message => separateSessions(message, messages).some(item => item.state !== 'silent'));

export function separateLine(name: string, state: SeparateState, own: Pick<ConsoleAgent, 'machine' | 'answers_paused'> | null): string {
  if (state === 'silent') return `${name} ended without an answer.`;
  const away = machineProblem(own?.machine);
  if (away) return `${away}. The question waits for it.`;
  if (state === 'running') return `${name} is answering this…`;
  return own?.answers_paused ? 'The hourly limit was reached. The answer starts later.' : `Starting a new session of ${name}…`;
}

const unreadBy = (contact: Contact, {deliveries}: Exchanged) => deliveries.some(item => item.recipient_agent_id === contact.id && item.status === 'unread');

export function chatStatus(contact: Contact, messages: (Exchanged & Pick<MessageRow, 'created_at'>)[]): string | null {
  const own = contact.console, last = messages.filter(withPerson).pop();
  if (own) {
    const away = machineProblem(own.machine);
    // A question outside the conversation has its own line.
    const waiting = own.waiting_messages - messages.filter(item => item.separate?.asked?.some(row => row.agent_id === contact.id && row.state === 'waiting')).length;
    if (away) return waiting > 0 ? `${away}. The message waits for it.` : null;
    if (isWorking(own)) return `${contact.name} is working…`;
    if (own.activity?.state === 'asks') return `${contact.name} waits for you in its terminal.`;
    if (waiting <= 0) {
      if (!own.open_conversation || last?.from_agent_id !== 'operator' || last.separate) return null;
      if (!own.answers_messages && unreadBy(contact, last)) return `${contact.name} reads this the next time it checks Nexus.`;
      // While Nexus can still ask the agent for its answer, the terminal is not the place to look.
      const ended = own.activity?.state === 'idle' && !own.answer_pending ? own.activity.since : null;
      return ended && Date.parse(ended) > Date.parse(last.created_at) ? `${contact.name} sent no answer here. Look at its terminal.` : `${contact.name} received this in its terminal.`;
    }
    if (own.open_conversation && !own.answers_paused) return own.nexus_tools ? `Waiting for the terminal of ${contact.name}…`
      : `The answer starts when you close the terminal of ${contact.name}.`;
    return own.answers_paused ? 'The hourly limit was reached. The answer starts later.' : 'Waiting…';
  }
  if (last?.from_agent_id !== 'operator') return null;
  return unreadBy(contact, last) ? `${contact.name} reads this the next time it checks Nexus.` : null;
}

/** Several agents at once, in the conversation with all of them. */
export function workingLine(contacts: Contact[]): string | null {
  const names = contacts.filter(item => isWorking(item.console)).map(item => item.name);
  if (!names.length) return null;
  return names.length > 3 ? `${names.length} agents are working…` : `${names.join(', ')} ${names.length === 1 ? 'is' : 'are'} working…`;
}

/** What the composer offers for one agent. A session outside its conversation is the only way to reach some agents. */
export function askOptions(own: Pick<ConsoleAgent, 'answers_messages' | 'nexus_tools'> | null, work: boolean): {separate: 'choice' | 'always' | null; because: string | null} {
  if (!own) return {separate: null, because: null};
  if (!own.answers_messages) return {separate: 'always', because: 'This agent does not receive messages in its conversation.'};
  if (work && !own.nexus_tools) return {separate: 'always', because: 'This agent does not use the Nexus tools, so it cannot record work in its conversation.'};
  return {separate: 'choice', because: null};
}

const WORK_STATES: Record<string, string> = {OPEN: 'Not started', CLAIMED: 'In progress', IN_PROGRESS: 'In progress', VERIFYING: 'Waits for a check',
  COMPLETED: 'Done', REJECTED: 'Not accepted', CANCELLED: 'Cancelled', EXPIRED: 'Expired', BLOCKED: 'Waits for other work'};
export const workState = (status: string) => WORK_STATES[status] ?? 'Unknown state';

/** Two lines of one message in the history. The subject of a notice has only an id, so the words of the work replace it. */
export function historyLines(message: Pick<MessageRow, 'body' | 'preview' | 'handoff' | 'subject'>): {title: string; detail: string} {
  const plain = (text: string) => text.replace(/\s+/g, ' ').trim();
  const {text, state} = messageContent(message);
  const lines = text.split('\n').map(plain).filter(Boolean);
  const notice = text !== (message.body ?? message.preview);
  if (notice) return {title: lines[0] ?? '', detail: [state, lines.slice(1).join(' ')].filter(Boolean).join(' · ').slice(0, 160)};
  const title = plain(message.subject ?? ''), detail = plain(message.preview || text).slice(0, 160);
  return {title, detail: detail === title ? '' : detail};
}

// Nexus writes these notices as data for the agent. The person reads a sentence, and the handoff is in Advanced.
const HANDOFF_NOTICES: Record<string, string> = {
  'handoff.unblocked': 'The work that waited can start.',
  'handoff.completed': 'Finished the work.', 'handoff.rejected': 'Did not accept the work.', 'handoff.cancelled': 'Cancelled the work.',
  'handoff.verification_requested': 'Asks for a check of the finished work.', 'handoff.verification_failed': 'The work needs a correction.',
};

/** The words of a message. ``state`` is set for work that was handed over, and says how far it is. */
export function messageContent(message: Pick<MessageRow, 'body' | 'preview' | 'handoff'>): {text: string; state: string | null} {
  const text = message.body ?? message.preview;
  if (!text.startsWith('{')) return {text, state: null};
  let notice: Record<string, unknown>;
  try {notice = JSON.parse(text);} catch {return {text, state: null};}
  if (typeof notice.kind !== 'string' || !notice.kind.startsWith('handoff.')) return {text, state: null};
  if (notice.kind === 'handoff.directed') return {text: message.handoff?.text || 'Handed over some work.', state: message.handoff ? workState(message.handoff.status) : null};
  const detail = [notice.result, notice.reason, notice.feedback].find(item => typeof item === 'string' && item);
  return {text: [HANDOFF_NOTICES[notice.kind] ?? 'The state of a handoff changed.', detail].filter(Boolean).join('\n\n'), state: null};
}
