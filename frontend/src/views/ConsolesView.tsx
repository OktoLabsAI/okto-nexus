import {useCallback, useEffect, useRef, useState} from 'react';
import {MessageSquare, Pencil, Plug, Plus, SquareTerminal, Trash2} from 'lucide-react';
import {agentIdentity, consoleIdentity} from '../agentIdentity';
import {api, type AgentRow} from '../api';
import {agentConsoleApi, type ConsoleAgent, type ConsoleList, type HarnessSession} from '../agentConsoleApi';
import {agentActivity, folderName, isWorking} from '../agentConsolePresentation';
import {AgentActionModal, AgentModalFooter, ModalCancelButton} from '../components/AgentActionModal';
import {AgentAccess} from '../components/AgentAccess';
import {AgentAvatar, HarnessTag} from '../components/AgentAvatar';
import {AgentConsole} from '../components/AgentConsole';
import {AgentDefinitionForm} from '../components/AgentDefinitionForm';
import {AgentIdentityForm} from '../components/AgentIdentityForm';
import {ConnectHarness} from '../components/ConnectHarness';
import {MCP_CLIENTS, mcpActivity, type McpClient} from '../mcpConnection';

type Panel = {kind: 'connect'; startWith?: McpClient} | {kind: 'form'; agent: ConsoleAgent | null; from?: {harness: string; session: HarnessSession}} | {kind: 'identity'; agent: AgentRow} | {kind: 'console' | 'remove' | 'access'; agentId: string} | null;

/** Agents that work in this machine's harnesses and keep their conversations there. */
export function ConsolesView({projects, open, onOpened, onMessage}: {
  projects: string[]; open: string | null; onOpened: () => void; onMessage: (agentId: string) => void;
}) {
  const [data, setData] = useState<ConsoleList | null>(null);
  const [connected, setConnected] = useState<AgentRow[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [panel, setPanel] = useState<Panel>(open ? {kind: 'console', agentId: open} : null);
  useEffect(() => {if (open) onOpened();}, []);
  const request = useRef(0);
  const load = useCallback(() => {
    const id = ++request.current;
    return Promise.all([agentConsoleApi.list(), api.agents()]).then(([value, agents]) => {
      if (id !== request.current) return;
      const own = new Set(['operator', ...value.items.map(item => item.agent_id)]);
      setData(value); setConnected(agents.items.filter(agent => !own.has(agent.agent_id))); setError(null);
    })
      .catch(reason => {if (id === request.current) setError((reason as Error).message);});
  }, []);
  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(), 10_000);
    return () => {window.clearInterval(timer); request.current++;};
  }, [load]);
  const active = panel && 'agentId' in panel ? data?.items.find(item => item.agent_id === panel.agentId) : undefined;
  const items = data?.items ?? [], everyone = [...items, ...connected];
  return <div className="h-full overflow-y-auto p-4 md:p-6" data-testid="consoles-view">
    <header className="mb-5 flex flex-wrap items-center gap-3">
      <div className="mr-auto"><h1 className="font-display text-lg font-semibold">Agents</h1>
        <p className="text-sm text-surface-500">Open an agent to work in its terminal. Its conversation continues where it stopped.</p></div>
      {data && <button className="btn btn-secondary" onClick={() => setPanel({kind: 'connect'})}><Plug size={15}/>Connect a running harness</button>}
      {data?.allowed && items.length > 0 && <button className="btn btn-primary" onClick={() => setPanel({kind: 'form', agent: null})}><Plus size={15}/>New agent</button>}
    </header>
    {error && <p role="alert" className="mb-4 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-800 dark:bg-red-900/30 dark:text-red-200">{error}
      <button className="btn btn-secondary ml-3" onClick={() => void load()}>Try again</button></p>}
    {data && !data.allowed && <p className="mb-4 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:bg-amber-900/30 dark:text-amber-100">
      Terminals open only on the machine where Nexus runs. Its administrator can allow other machines in the Server settings.</p>}
    {data?.allowed && data.harnesses.filter(harness => harness.unconfirmed && items.some(item => item.harness === harness.id)).map(harness =>
      <p key={harness.id} role="status" className="mb-4 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:bg-amber-900/30 dark:text-amber-100">
        {harness.label} {harness.version} was not tested with this version of Nexus. Open one of its agents: this note goes away when the harness connects.</p>)}
    {!data && !error && <p className="text-sm text-surface-500">Loading…</p>}
    {data?.allowed && items.length === 0 && <div className="panel mx-auto mt-10 max-w-md p-8 text-center">
      <div className="mb-3 flex justify-center gap-2" aria-hidden="true"><AgentAvatar agent={{id: 'a', color: '#0ea5e9', avatar: 'face:hub'}} size={44}/>
        <AgentAvatar agent={{id: 'b', color: '#8b5cf6', avatar: 'face:okto'}} size={56}/><AgentAvatar agent={{id: 'c', color: '#f97316', avatar: 'face:visor'}} size={44}/></div>
      <h2 className="font-semibold">Create your first agent</h2>
      <p className="mb-5 mt-1 text-sm text-surface-500">Choose a harness and a project folder. You work with it in its own terminal.</p>
      <button className="btn btn-primary" onClick={() => setPanel({kind: 'form', agent: null})}><Plus size={15}/>New agent</button></div>}
    <ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">{items.map(agent => {
      const activity = agentActivity(agent), identity = consoleIdentity(agent);
      return <li key={agent.agent_id} className="panel flex flex-col p-4">
        <div className="flex items-start gap-1.5">
          <AgentAvatar agent={identity} size={48} working={isWorking(agent)} className={`mr-1.5 ${agent.active ? '' : 'opacity-50 grayscale'}`}/>
          <div className="mr-auto min-w-0 self-center"><h2 className="truncate font-semibold">{agent.name}</h2>
            <p className="flex min-w-0" title={agent.project}><HarnessTag identity={identity} always><span className="truncate">· {folderName(agent.project)}</span></HarnessTag></p></div>
          {data?.allowed && <><button className="rounded-lg p-1.5 text-surface-500 hover:bg-surface-100 dark:hover:bg-surface-700" aria-label={`Edit ${agent.name}`} title="Edit"
            onClick={() => setPanel({kind: 'form', agent})}><Pencil size={15}/></button>
          <button className="rounded-lg p-1.5 text-surface-500 hover:bg-surface-100 dark:hover:bg-surface-700" aria-label={`Delete ${agent.name}`} title="Delete"
            onClick={() => setPanel({kind: 'remove', agentId: agent.agent_id})}><Trash2 size={15}/></button></>}
        </div>
        <div className="mt-4 flex items-center gap-2">
          <p className={`mr-auto inline-flex items-center gap-1.5 text-xs ${activity.asks ? 'font-medium text-amber-700 dark:text-amber-400' : activity.live ? 'text-emerald-700 dark:text-emerald-400' : 'text-surface-500'}`}>
            {activity.live && <span className={`h-2 w-2 rounded-full ${activity.asks ? 'bg-amber-500' : 'bg-emerald-500'}`}/>}{activity.text}</p>
          <button className="btn btn-secondary" disabled={!agent.active} onClick={() => onMessage(agent.agent_id)}><MessageSquare size={15}/>Message</button>
          <button className="btn btn-primary" disabled={!data?.allowed || !agent.active}
            onClick={() => setPanel({kind: 'console', agentId: agent.agent_id})}><SquareTerminal size={15}/>Open</button>
        </div>
      </li>;})}</ul>
    {connected.length > 0 && <section className="mt-8"><h2 className="font-semibold">Connected harnesses</h2>
      <p className="mb-3 text-sm text-surface-500">They run in your own terminals and use Nexus to exchange messages.</p>
      <ul className="panel divide-y divide-surface-200 dark:divide-surface-700">{connected.map(agent => {
        const activity = mcpActivity(agent), identity = agentIdentity(agent);
        return <li key={agent.agent_id} className="flex items-center gap-3 px-4 py-3">
          <AgentAvatar agent={identity} size={40} live={activity.live}/>
          <div className="mr-auto min-w-0"><p className="truncate text-sm font-medium">{identity.name}</p>
            <p className="flex min-w-0"><HarnessTag identity={identity} always><span className="truncate">{identity.harness.label ? '· ' : ''}{activity.text}</span></HarnessTag></p></div>
          <button className="rounded-lg p-2 text-surface-500 hover:bg-surface-100 dark:hover:bg-surface-700" aria-label={`Edit ${identity.name}`} title="Edit"
            onClick={() => setPanel({kind: 'identity', agent})}><Pencil size={15}/></button>
          <button className="btn btn-secondary" onClick={() => onMessage(agent.agent_id)}><MessageSquare size={15}/>Message</button></li>;})}</ul></section>}
    {panel?.kind === 'connect' && <ConnectHarness others={everyone} harnesses={data?.allowed ? data.harnesses : []} startWith={panel.startWith}
      onSession={(harness, session) => setPanel({kind: 'form', agent: null, from: {harness, session}})} onClose={() => {setPanel(null); void load();}} onChanged={load}/>}
    {panel?.kind === 'form' && data && <AgentDefinitionForm agent={panel.agent} from={panel.from} others={everyone} harnesses={data.harnesses}
      projects={[...new Set([...items.map(item => item.project), ...projects])]} onClose={() => setPanel(null)} onAccess={agentId => setPanel({kind: 'access', agentId})}
      onOtherSession={() => setPanel({kind: 'connect', startWith: MCP_CLIENTS.find(item => item.harness === panel.from?.harness)?.id})}
      onSaved={agentId => {const created = !panel.agent; void load().then(() => setPanel(created ? {kind: 'console', agentId} : null));}}/>}
    {panel?.kind === 'identity' && <AgentIdentityForm agent={panel.agent} onClose={() => setPanel(null)} onAccess={() => setPanel({kind: 'access', agentId: panel.agent.agent_id})} onSaved={() => {setPanel(null); void load();}}/>}
    {panel?.kind === 'access' && <AgentAccess agentId={panel.agentId} persistent={!!active} onClose={() => setPanel(null)} onChanged={() => void load()}/>}
    {panel?.kind === 'console' && active && <AgentConsole agent={active} onClose={() => setPanel(null)} onChanged={() => void load()}/>}
    {panel?.kind === 'remove' && active && <RemoveAgent agent={active} onClose={() => setPanel(null)} onRemoved={() => {setPanel(null); void load();}}/>}
  </div>;
}

function RemoveAgent({agent, onClose, onRemoved}: {agent: ConsoleAgent; onClose: () => void; onRemoved: () => void}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  return <AgentActionModal title={`Delete ${agent.name}?`} compact onClose={onClose} busy={busy} expandable={false}>
    <p className="text-sm">The agent leaves Nexus{agent.open_conversation ? ' and its harness stops' : ''}. Its conversations stay in {agent.harness_label}, and the project files do not change.</p>
    {error && <p role="alert" className="mt-3 text-sm text-red-700 dark:text-red-300">{error}</p>}
    <AgentModalFooter><ModalCancelButton onClose={onClose}/><button className="btn btn-danger" disabled={busy} onClick={() => {
      setBusy(true);
      agentConsoleApi.remove(agent.agent_id).then(onRemoved).catch(reason => {setError((reason as Error).message); setBusy(false);});
    }}>Delete</button></AgentModalFooter>
  </AgentActionModal>;
}
