import {useCallback, useEffect, useState} from 'react';
import {audienceSummary, permissionSummary} from '../agentAccess';
import {agentIdentity} from '../agentIdentity';
import {agentConsoleApi} from '../agentConsoleApi';
import {api, type AgentRow, type PresetsPayload} from '../api';
import {AgentAccess} from '../components/AgentAccess';
import {AgentAvatar} from '../components/AgentAvatar';
import {PageContainer} from '../components/PageContainer';
import {countEnabled, mergeFlags} from '../components/PermissionFlagsEditor';
import {PermissionPresets} from '../components/PermissionPresets';

/** Who may do what, and the presets that give several permissions at once. */
export function PermissionsView() {
  const [agents, setAgents] = useState<AgentRow[] | null>(null);
  const [persistent, setPersistent] = useState<ReadonlySet<string>>(new Set());
  const [presets, setPresets] = useState<PresetsPayload | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const load = useCallback(() => Promise.all([api.agents(), api.presets(), agentConsoleApi.list()]).then(([all, sets, own]) => {
    setAgents(all.items); setPresets(sets); setPersistent(new Set(own.items.map(item => item.agent_id))); setError(null);
  }).catch(reason => setError((reason as Error).message)), []);
  useEffect(() => {void load();}, [load]);
  return <PageContainer testId="permissions-view" className="space-y-8">
    <section><h2 className="font-semibold">Agents</h2>
      <p className="mb-3 text-sm text-surface-500">A new agent has full access to Nexus. The access to your files belongs to the harness, and you choose it when you edit the agent.</p>
      {error && <p role="alert" className="mb-3 text-sm text-red-700 dark:text-red-300">{error}</p>}
      <ul className="panel divide-y divide-surface-200 dark:divide-surface-700">{agents?.map(agent => {
        const person = agent.agent_id === 'operator', identity = agentIdentity(agent), name = person ? 'You' : identity.name;
        return <li key={agent.agent_id} className="flex items-center gap-3 px-4 py-3">
          {!person && <AgentAvatar agent={identity} size={36} className={agent.is_active ? '' : 'opacity-50 grayscale'}/>}
          <div className="mr-auto min-w-0 text-sm"><p className="truncate font-medium">{name}{!agent.is_active && <span className="font-normal text-surface-500"> · Disabled</span>}</p>
            <p className="truncate text-xs text-surface-500">{permissionSummary(agent, presets?.items ?? [], presets && countEnabled(mergeFlags(presets.registry, agent.permissions)))} · {audienceSummary(agent)}</p></div>
          <button className="btn btn-secondary" aria-label={`Change the access of ${name}`} onClick={() => setOpen(agent.agent_id)}>Change</button></li>;})}</ul></section>
    <PermissionPresets presets={presets} reload={load}/>
    {open && <AgentAccess agentId={open} persistent={persistent.has(open)} onClose={() => setOpen(null)} onChanged={() => void load()}/>}
  </PageContainer>;
}
