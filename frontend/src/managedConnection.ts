// The state of an agent that Nexus starts through a connection, in one line.
import type {AgentRow} from './api';

/** Null for an agent that has no connection of this kind. */
export function managedConnection(agent: Pick<AgentRow, 'is_active' | 'connection' | 'runtime_blocked'>): {text: string; live: boolean; problem: string | null} | null {
  const connection = agent.connection;
  if (!connection || !(connection.runtime_integrated || connection.location === 'remote')) return null;
  const place = connection.location === 'remote' ? connection.hosts.map(host => host.label).filter(Boolean).join(', ') || 'Remote machine' : 'This machine';
  const ready = agent.is_active && ['Ready', 'Connected'].includes(connection.status);
  return {text: `${place} · ${!agent.is_active ? 'Disabled' : ready ? 'Ready' : connection.status === 'MCP only' ? 'Turned off' : connection.status}`, live: ready,
    problem: agent.is_active && agent.runtime_blocked ? [agent.runtime_blocked.reason, agent.runtime_blocked.repair].filter(Boolean).join(' ') : null};
}
