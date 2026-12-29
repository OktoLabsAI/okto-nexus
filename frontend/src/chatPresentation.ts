// Who the person can talk to, and the one line that says what happens now.
import type {AgentRow, ConversationPeer, MessageRow} from './api';
import type {ConsoleAgent} from './agentConsoleApi';

export interface Contact {id: string; name: string; agent: AgentRow; console: ConsoleAgent | null; lastAt: string | null}

/** The most recent conversation is first. Agents without one follow by name. */
export function contactList(consoles: ConsoleAgent[], agents: AgentRow[], peers: ConversationPeer[]): Contact[] {
  const own = new Map(consoles.map(item => [item.agent_id, item])), talked = new Map(peers.map(item => [item.peer, item.last_at]));
  return agents.filter(agent => agent.agent_id !== 'operator' && (agent.is_active || talked.has(agent.agent_id))).map(agent => ({
    id: agent.agent_id, agent, console: own.get(agent.agent_id) ?? null, lastAt: talked.get(agent.agent_id) ?? null,
    name: own.get(agent.agent_id)?.name ?? String(agent.metadata?.display_name || agent.agent_id),
  })).sort((a, b) => (b.lastAt ?? '').localeCompare(a.lastAt ?? '') || a.name.localeCompare(b.name));
}

export function chatStatus(contact: Contact, messages: Pick<MessageRow, 'from_agent_id' | 'deliveries'>[]): string | null {
  const own = contact.console, last = messages[messages.length - 1];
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
