// Who the person can talk to, and the one line that says what happens now.
import type {AgentRow, ConversationPeer, MessageRow} from './api';
import type {ConsoleAgent} from './agentConsoleApi';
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

type Exchanged = Pick<MessageRow, 'from_agent_id' | 'deliveries'>;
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

export function chatStatus(contact: Contact, messages: Exchanged[]): string | null {
  const own = contact.console, last = messages.filter(withPerson).pop();
  if (own) {
    if (own.answering) return `${contact.name} is working…`;
    if (!own.waiting_messages) return own.open_conversation && last?.from_agent_id === 'operator' ? `${contact.name} received this in its terminal.` : null;
    if (own.open_conversation && !own.answers_paused) return own.nexus_tools ? `Waiting for the terminal of ${contact.name}…`
      : `The answer starts when you close the terminal of ${contact.name}.`;
    return own.answers_paused ? 'The hourly limit was reached. The answer starts later.' : 'Waiting…';
  }
  if (last?.from_agent_id !== 'operator') return null;
  const unread = last.deliveries.some(item => item.recipient_agent_id === contact.id && item.status === 'unread');
  return unread ? `${contact.name} reads this the next time it checks Nexus.` : null;
}

// Nexus writes these notices as data for the agent. The person reads a sentence, and the handoff is in Advanced.
const HANDOFF_NOTICES: Record<string, string> = {
  'handoff.directed': 'Handed over some work.', 'handoff.unblocked': 'The work that waited can start.',
  'handoff.completed': 'Finished the work.', 'handoff.rejected': 'Did not accept the work.', 'handoff.cancelled': 'Cancelled the work.',
  'handoff.verification_requested': 'Asks for a check of the finished work.', 'handoff.verification_failed': 'The work needs a correction.',
};

export function messageText(text: string): string {
  if (!text.startsWith('{')) return text;
  let notice: Record<string, unknown>;
  try {notice = JSON.parse(text);} catch {return text;}
  if (typeof notice.kind !== 'string' || !notice.kind.startsWith('handoff.')) return text;
  const detail = [notice.result, notice.reason, notice.feedback].find(item => typeof item === 'string' && item);
  return [HANDOFF_NOTICES[notice.kind] ?? 'The state of a handoff changed.', detail].filter(Boolean).join('\n\n');
}
