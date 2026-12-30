// What the person reads about the access of one agent, without ids or flag names.
import type {AgentRow, PresetRow} from './api';

type Access = Pick<AgentRow, 'permissions' | 'preset_id' | 'role' | 'capabilities' | 'tags' | 'comm_scope' | 'policy_audiences'>;

/** ``counts`` is what the stored flags allow, or null while the page does not know them. */
export function permissionSummary(agent: Access, presets: Pick<PresetRow, 'preset_id' | 'name'>[],
  counts: {enabled: number; total: number} | null): string {
  if (agent.permissions == null) return 'Full access';
  const name = presets.find(item => item.preset_id === agent.preset_id)?.name ?? 'Custom';
  return counts ? `${name}: ${counts.enabled} of ${counts.total} allowed` : name;
}

export const ownedCapabilities = (agent: Pick<Access, 'capabilities'>) =>
  Object.entries(agent.capabilities ?? {}).filter(([, owned]) => Boolean(owned)).map(([name]) => name);

export function roleSummary(agent: Access): string {
  return [agent.role, ...ownedCapabilities(agent)].filter(Boolean).join(', ') || 'None';
}

export function audienceSummary(agent: Access): string {
  const tags = Object.entries(agent.tags ?? {}).flatMap(([key, values]) => values.map(value => `${key}: ${value}`));
  return [tags.join(', ') || 'No tags', agent.comm_scope || agent.policy_audiences?.length ? 'reaches only some agents' : 'reaches everyone'].join(' · ');
}

