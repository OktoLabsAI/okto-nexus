import {useCallback, useEffect, useState} from 'react';
import {Activity, Cable, Plus} from 'lucide-react';
import {agentIdentity} from '../agentIdentity';
import {agentConsoleApi} from '../agentConsoleApi';
import {api, type AgentRow} from '../api';
import {AgentActionModal} from '../components/AgentActionModal';
import {AgentAvatar, HarnessTag} from '../components/AgentAvatar';
import {AgentConnectionsPanel} from '../components/AgentConnectionsPanel';
import {AgentRuntimeAdministration} from '../components/AgentRuntimeAdministration';
import {ExternalAgentActivity} from '../components/ExternalObservations';
import {OneShotActivity} from '../components/OneShotActivity';
import {PageContainer} from '../components/PageContainer';
import {RuntimeRecovery} from '../components/RuntimeRecovery';
import {useObservationRead} from '../hooks/useObservationRead';
import {managedConnection} from '../managedConnection';
import {observationRefreshSeconds} from '../observationPresentation';

/** Agents that Nexus starts through a connection: on another machine, in Codex, or on Windows. */
export function RemoteConnectionsView({workspace, onConnect}: {workspace: string; onConnect: () => void}) {
  const [agents, setAgents] = useState<AgentRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [panel, setPanel] = useState<{kind: 'setup' | 'activity'; agent: AgentRow} | null>(null);
  const observations = useObservationRead(workspace === 'all' ? {} : {workspace_id: workspace}, api.externalObservationSummary, observationRefreshSeconds);
  const load = useCallback(() => Promise.all([api.agents(), agentConsoleApi.list()]).then(([all, own]) => {
    const persistent = new Set(['operator', ...own.items.map(item => item.agent_id)]);
    setAgents(all.items.filter(agent => !persistent.has(agent.agent_id))); setError(null);
  }).catch(reason => setError((reason as Error).message)), []);
  useEffect(() => {
    void load();
    const timer = window.setInterval(() => {if (!document.hidden) void load();}, 10_000);
    return () => window.clearInterval(timer);
  }, [load]);
  const managed = agents?.filter(agent => managedConnection(agent)) ?? [], others = agents?.filter(agent => !managedConnection(agent)) ?? [];
  const setup = (agent: AgentRow) => setPanel({kind: 'setup', agent});
  return <PageContainer testId="remote-connections" width="readable" className="space-y-6">
    <header className="flex flex-wrap items-center gap-3"><div className="mr-auto max-w-xl"><h1 className="text-lg font-semibold">Managed connections</h1>
      <p className="mt-1 text-sm text-surface-500">Most agents do not need this page: create them in Agents, also for another computer. Use a managed connection for a harness on Windows, or when each action needs a time limit and an approval.</p></div>
      <button className="btn btn-primary" onClick={onConnect}><Plus size={15}/>New connection</button></header>
    {error && <p role="alert" className="text-sm text-red-700 dark:text-red-300">{error}</p>}
    {managed.filter(agent => agent.connection?.location === 'local' && ['Recovering', 'Needs attention'].includes(agent.connection.status))
      .map(agent => <RuntimeRecovery key={agent.agent_id} agentId={agent.agent_id} onChanged={() => void load()}/>)}
    {agents && managed.length === 0 && <p className="panel p-6 text-center text-sm text-surface-500">No agent uses a connection yet.</p>}
    {managed.length > 0 && <ul className="panel divide-y divide-surface-200 dark:divide-surface-700">{managed.map(agent => {
      const identity = agentIdentity(agent), state = managedConnection(agent)!;
      return <li key={agent.agent_id} className="px-4 py-3"><div className="flex flex-wrap items-center gap-3">
        <AgentAvatar agent={identity} size={40} live={state.live}/>
        <div className="mr-auto min-w-0"><p className="truncate text-sm font-medium">{identity.name}</p>
          <p className="flex min-w-0"><HarnessTag identity={identity} always><span className="truncate">{identity.harness.label ? '· ' : ''}{state.text}</span></HarnessTag></p>
          {state.problem && <p className="mt-1 text-xs text-red-700 dark:text-red-300">{state.problem}</p>}</div>
        {agent.connection?.runtime_integrated && <button className="btn btn-secondary" onClick={() => setPanel({kind: 'activity', agent})}><Activity size={15}/>Activity</button>}
        <button className="btn btn-secondary" onClick={() => setup(agent)}><Cable size={15}/>Set up</button></div>
        <ExternalAgentActivity key={`${agent.agent_id}:${workspace}`} agentId={agent.agent_id} workspace={workspace} summary={observations.state}/>
        <OneShotActivity agentId={agent.agent_id} showCalls={false}/></li>;})}</ul>}
    {others.length > 0 && <label className="block text-sm"><span className="font-medium">Give a connected harness a managed connection too</span>
      <select value="" onChange={event => {const agent = others.find(item => item.agent_id === event.target.value); if (agent) setup(agent);}}
        className="mt-1 block w-full max-w-sm rounded-lg border border-surface-300 bg-white px-3 py-2 dark:border-surface-600 dark:bg-surface-800">
        <option value="">Choose an agent…</option>{others.map(agent => <option key={agent.agent_id} value={agent.agent_id}>{agentIdentity(agent).name}</option>)}</select></label>}
    {panel?.kind === 'setup' && <AgentActionModal title={`Connection of ${agentIdentity(panel.agent).name}`} wide onClose={() => {setPanel(null); void load();}} testId={`agent-action-${panel.agent.agent_id}`}>
      <AgentConnectionsPanel agentId={panel.agent.agent_id} onClose={() => {setPanel(null); void load();}}/></AgentActionModal>}
    {panel?.kind === 'activity' && <AgentRuntimeAdministration agentId={panel.agent.agent_id} onClose={() => setPanel(null)}/>}
  </PageContainer>;
}
