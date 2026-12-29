// How an agent is recognised on every screen: name, color, face and harness.
import type {AgentRow} from './api';
import type {ConsoleAgent} from './agentConsoleApi';
import {agentHarness, harnessId, type HarnessId} from './harnessIdentity';

export interface AgentHarness {id: HarnessId | null; label: string | null}
export interface AgentIdentity {id: string; name: string; color: string | null; avatar: string | null; harness: AgentHarness}

export const consoleIdentity = (agent: ConsoleAgent): AgentIdentity => ({id: agent.agent_id, name: agent.name, color: agent.color, avatar: agent.avatar,
  harness: {id: harnessId(agent.harness), label: agent.harness_label}});

export const agentIdentity = (agent: AgentRow): AgentIdentity => ({id: agent.agent_id, name: String(agent.metadata?.display_name || agent.agent_id),
  color: agent.color, avatar: agent.avatar, harness: agentHarness(agent)});

/** An agent that was removed keeps its messages, so it still gets a face from its id. */
export function identities(agents: AgentRow[], consoles: ConsoleAgent[] = []): (id: string) => AgentIdentity {
  const known = new Map(agents.map(agent => [agent.agent_id, agentIdentity(agent)]));
  for (const agent of consoles) known.set(agent.agent_id, consoleIdentity(agent));
  return id => known.get(id) ?? {id, name: id === 'operator' ? 'You' : id, color: null, avatar: null, harness: {id: null, label: null}};
}

/** The name of the harness adds nothing when the agent has the same one. */
export const harnessText = (identity: Pick<AgentIdentity, 'name' | 'harness'>): string | null =>
  identity.harness.label && identity.harness.label.toLowerCase() !== identity.name.toLowerCase() ? identity.harness.label : null;
