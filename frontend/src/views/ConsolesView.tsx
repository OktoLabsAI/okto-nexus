import {useCallback, useEffect, useId, useRef, useState, type ReactNode} from 'react';
import {Laptop, MessageSquare, Pencil, Plug, Plus, SquareTerminal, Trash2, Users} from 'lucide-react';
import {groupNames, groupSections, sectionName, type GroupSection} from '../agentGroups';
import {agentIdentity, consoleIdentity} from '../agentIdentity';
import {api, type AgentRow} from '../api';
import {agentConsoleApi, type ConsoleAgent, type ConsoleList, type MachineList} from '../agentConsoleApi';
import {agentActivity, folderName, isWorking} from '../agentConsolePresentation';
import {AgentActionModal, AgentModalFooter, ModalCancelButton} from '../components/AgentActionModal';
import {AgentAccess} from '../components/AgentAccess';
import {AgentAvatar, HarnessTag} from '../components/AgentAvatar';
import {AgentConsole} from '../components/AgentConsole';
import {AgentDefinitionForm, type ChosenSession} from '../components/AgentDefinitionForm';
import {AgentIdentityForm} from '../components/AgentIdentityForm';
import {ConnectComputer} from '../components/ConnectComputer';
import {ConnectHarness} from '../components/ConnectHarness';
import {FirstAgent} from '../components/FirstAgent';
import {GroupForm} from '../components/GroupForm';
import {consoleState, GroupHeading} from '../components/GroupHeading';
import {OpenAtNexus} from '../components/OpenAtNexus';
import {OtherComputers} from '../components/OtherComputers';
import {useClosedGroups} from '../hooks/useGroupMemory';
import {MCP_CLIENTS, mcpActivity, type McpClient} from '../mcpConnection';

type Panel = {kind: 'connect'; startWith?: McpClient; startOn?: string | null} | {kind: 'computer'}
  | {kind: 'form'; agent: ConsoleAgent | null; from?: ChosenSession; machine?: string} | {kind: 'identity'; agent: AgentRow} | {kind: 'group'; name: string | null} | {kind: 'console' | 'remove' | 'access'; agentId: string} | null;

/** Agents that work in the harnesses of this computer, or of another one, and keep their conversations there. */
export function ConsolesView({projects, open, create, onOpened, onMessage}: {
  projects: string[]; open: string | null; create: boolean; onOpened: () => void; onMessage: (agentId: string) => void;
}) {
  const [data, setData] = useState<ConsoleList | null>(null);
  const [computers, setComputers] = useState<MachineList | null>(null);
  const [connected, setConnected] = useState<AgentRow[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [panel, setPanel] = useState<Panel>(open ? {kind: 'console', agentId: open} : create ? {kind: 'form', agent: null} : null);
  useEffect(() => {if (open || create) onOpened();}, []);
  const request = useRef(0);
  const load = useCallback(() => {
    const id = ++request.current;
    return Promise.all([agentConsoleApi.list(), api.agents()]).then(async ([value, agents]) => {
      const machines = value.allowed ? await agentConsoleApi.machines() : null;
      if (id !== request.current) return;
      setComputers(machines);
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
  // A computer tells its harnesses a moment after it connected.
  const learning = computers?.machines.some(item => item.online && !item.harnesses.length) ?? false;
  useEffect(() => {
    if (!learning) return;
    const timer = window.setInterval(() => void load(), 1000);
    return () => window.clearInterval(timer);
  }, [learning, load]);
  const active = panel && 'agentId' in panel ? data?.items.find(item => item.agent_id === panel.agentId) : undefined;
  // The form stays open for a while, and it says what the agent does now.
  const edited = panel?.kind === 'form' ? data?.items.find(item => item.agent_id === panel.agent?.agent_id) ?? panel.agent : null;
  const items = data?.items ?? [], everyone = [...items, ...connected], machines = computers?.machines ?? [];
  // Connected harnesses without a group have their own list at the end.
  const sections = groupSections<Listed>(everyone, agent => agent.group)
    .map(section => section.name === null ? {...section, agents: section.agents.filter(isOwn)} : section).filter(section => section.agents.length);
  const groups = useClosedGroups('agents', sections.map(section => section.key)), alone = sections.length ? connected.filter(agent => !agent.group) : connected;
  // The same path on two computers is not the same folder.
  const projectsOn = (machine: string | null) => [...new Set([...items.filter(item => (item.machine?.id ?? null) === machine).map(item => item.project), ...(machine ? [] : projects)])];
  const Name = sections.length ? 'h3' : 'h2';
  const connectedRows = (list: AgentRow[]) => list.length > 0 && <ul className="panel divide-y divide-surface-200 dark:divide-surface-700">{list.map(agent => {
      const activity = mcpActivity(agent), identity = agentIdentity(agent);
      return <li key={agent.agent_id} className="flex items-center gap-3 px-4 py-3">
        <AgentAvatar agent={identity} size={40} live={activity.live}/>
        <div className="mr-auto min-w-0"><p className="truncate text-sm font-medium">{identity.name}</p>
          <p className="flex min-w-0"><HarnessTag identity={identity} always><span className="truncate">{identity.harness.label ? '· ' : ''}{activity.text}</span></HarnessTag></p></div>
        <button className="rounded-lg p-2 text-surface-500 hover:bg-surface-100 dark:hover:bg-surface-700" aria-label={`Edit ${identity.name}`} title="Edit"
          onClick={() => setPanel({kind: 'identity', agent})}><Pencil size={15}/></button>
        <button className="btn btn-secondary" onClick={() => onMessage(agent.agent_id)}><MessageSquare size={15}/>Message</button></li>;})}</ul>;
  return <div className="h-full overflow-y-auto p-4 md:p-6" data-testid="consoles-view">
    <header className="mb-5 flex flex-wrap items-center gap-3">
      <div className="mr-auto min-w-0 flex-1 basis-72"><h1 className="font-display text-lg font-semibold">Agents</h1>
        <p className="text-sm text-surface-500">Open an agent to work in its terminal. Its conversation continues where it stopped.</p></div>
      {data && <button className="btn btn-secondary" onClick={() => setPanel({kind: 'connect'})}><Plug size={15}/>Connect a running harness</button>}
      {data?.allowed && <button className="btn btn-secondary" onClick={() => setPanel({kind: 'computer'})}><Laptop size={15}/>Connect a computer</button>}
      {data && everyone.length > 1 && <button className="btn btn-secondary" onClick={() => setPanel({kind: 'group', name: null})}><Users size={15}/>New group</button>}
      {data?.allowed && items.length > 0 && <button className="btn btn-primary" onClick={() => setPanel({kind: 'form', agent: null})}><Plus size={15}/>New agent</button>}
    </header>
    {error && <p role="alert" className="mb-4 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-800 dark:bg-red-900/30 dark:text-red-200">{error}
      <button className="btn btn-secondary ml-3" onClick={() => void load()}>Try again</button></p>}
    {data && !data.allowed && <p className="mb-4 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:bg-amber-900/30 dark:text-amber-100">
      Terminals open only on the computer of Nexus. <OpenAtNexus/></p>}
    {panel?.kind !== 'computer' && computers?.pending.map(item => <p key={item.id} role="status" className="mb-4 flex flex-wrap items-center gap-3 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:bg-amber-900/30 dark:text-amber-100">
      <span className="mr-auto"><b>{item.name}</b> wants to connect to this Nexus.</span><button className="btn btn-secondary" onClick={() => setPanel({kind: 'computer'})}>Review</button></p>)}
    {data?.allowed && data.harnesses.filter(harness => harness.unconfirmed && items.some(item => item.harness === harness.id && !item.machine)).map(harness =>
      <p key={harness.id} role="status" className="mb-4 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:bg-amber-900/30 dark:text-amber-100">
        {harness.label} {harness.version} was not tested with this version of Nexus. Open one of its agents: this note goes away when the harness connects.</p>)}
    {!data && !error && <p className="text-sm text-surface-500">Loading…</p>}
    {data?.allowed && items.length === 0 && <FirstAgent onCreate={() => setPanel({kind: 'form', agent: null})}>
      Choose a harness and a project folder. You work with it in its own terminal.</FirstAgent>}
    <Sections all={sections} closed={groups} onEdit={name => setPanel({kind: 'group', name})} without={items}>{(own, rows) => <>
    {own.length > 0 && <ul className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">{own.map(agent => {
      const activity = agentActivity(agent), identity = consoleIdentity(agent);
      return <li key={agent.agent_id} className="panel flex flex-col p-4">
        <div className="flex items-start gap-1.5">
          <AgentAvatar agent={identity} size={48} working={isWorking(agent)} className={`mr-1.5 ${agent.active ? '' : 'opacity-50 grayscale'}`}/>
          <div className="mr-auto min-w-0 self-center"><Name className="truncate font-semibold">{agent.name}</Name>
            <p className="flex min-w-0" title={agent.project}><HarnessTag identity={identity} always><span className="truncate">· {folderName(agent.project)}</span></HarnessTag></p>
            {agent.machine?.name && <p className="flex items-center gap-1 text-xs text-surface-500"><Laptop size={13} className="shrink-0" aria-hidden="true"/><span className="truncate">{agent.machine.name}</span></p>}
            {agent.created_by && <p className="truncate text-xs text-surface-500">Created by {items.find(item => item.agent_id === agent.created_by)?.name ?? agent.created_by}</p>}</div>
          {data?.allowed && <><button className="rounded-lg p-1.5 text-surface-500 hover:bg-surface-100 dark:hover:bg-surface-700" aria-label={`Edit ${agent.name}`} title="Edit"
            onClick={() => setPanel({kind: 'form', agent})}><Pencil size={15}/></button>
          <button className="rounded-lg p-1.5 text-surface-500 hover:bg-surface-100 dark:hover:bg-surface-700" aria-label={`Delete ${agent.name}`} title="Delete"
            onClick={() => setPanel({kind: 'remove', agentId: agent.agent_id})}><Trash2 size={15}/></button></>}
        </div>
        <div className="mt-4 flex items-center gap-2">
          <p className={`mr-auto inline-flex items-center gap-1.5 text-xs ${activity.asks ? 'font-medium text-amber-700 dark:text-amber-400' : activity.live ? 'text-emerald-700 dark:text-emerald-400' : 'text-surface-500'}`}>
            {activity.live && <span className={`h-2 w-2 rounded-full ${activity.asks ? 'bg-amber-500' : 'bg-emerald-500'}`}/>}{activity.text}</p>
          <button className="btn btn-secondary" disabled={!agent.active} onClick={() => onMessage(agent.agent_id)}><MessageSquare size={15}/>Message</button>
          <button className="btn btn-primary" disabled={!data?.allowed || !agent.active || (!!agent.machine && !agent.machine.online && !(agent.machine.name && agent.open_conversation))}
            onClick={() => setPanel({kind: 'console', agentId: agent.agent_id})}><SquareTerminal size={15}/>Open</button>
        </div>
      </li>;})}</ul>}
      {connectedRows(rows)}</>}</Sections>
    {data?.allowed && <OtherComputers machines={machines} onConnect={() => setPanel({kind: 'computer'})} onChanged={() => void load()}/>}
    {alone.length > 0 && <section className="mt-8"><h2 className="font-semibold">Connected harnesses</h2>
      <p className="mb-3 text-sm text-surface-500">They run in your own terminals and use Nexus to exchange messages.</p>
      {connectedRows(alone)}</section>}
    {panel?.kind === 'connect' && <ConnectHarness others={everyone} harnesses={data?.allowed ? data.harnesses : []} machines={machines} startWith={panel.startWith} startOn={panel.startOn}
      onSession={(machine, harness, session) => setPanel({kind: 'form', agent: null, from: {machine, harness, session}})} onClose={() => {setPanel(null); void load();}} onChanged={load}/>}
    {panel?.kind === 'computer' && <ConnectComputer onClose={() => {setPanel(null); void load();}} onChanged={() => void load()}
      onNewAgent={machine => void load().then(() => setPanel({kind: 'form', agent: null, machine}))}/>}
    {panel?.kind === 'form' && data?.allowed && <AgentDefinitionForm agent={edited} from={panel.from} machine={panel.machine} machines={machines} others={everyone} harnesses={data.harnesses} messageChoice={data.message_choice}
      projects={projectsOn} onClose={() => setPanel(null)} onAccess={agentId => setPanel({kind: 'access', agentId})}
      onOtherSession={() => setPanel({kind: 'connect', startOn: panel.from?.machine, startWith: MCP_CLIENTS.find(item => item.harness === panel.from?.harness)?.id})}
      onSaved={agentId => {const created = !panel.agent; void load().then(() => setPanel(created ? {kind: 'console', agentId} : null));}}/>}
    {panel?.kind === 'identity' && <AgentIdentityForm agent={panel.agent} groups={groupNames(everyone)} onClose={() => setPanel(null)} onAccess={() => setPanel({kind: 'access', agentId: panel.agent.agent_id})} onSaved={() => {setPanel(null); void load();}}/>}
    {panel?.kind === 'group' && <GroupForm group={panel.name} agents={[...items.map(agent => ({agent_id: agent.agent_id, group: agent.group, identity: consoleIdentity(agent)})), ...connected.map(agent => ({agent_id: agent.agent_id, group: agent.group, identity: agentIdentity(agent)}))]}
      onClose={() => {setPanel(null); void load();}} onChanged={() => void load()} onSaved={() => {setPanel(null); void load();}}/>}
    {panel?.kind === 'access' && <AgentAccess agentId={panel.agentId} persistent={!!active} onClose={() => setPanel(null)} onChanged={() => void load()}/>}
    {panel?.kind === 'console' && active && <AgentConsole agent={active} onClose={() => {setPanel(null); void load();}} onChanged={() => void load()}/>}
    {panel?.kind === 'remove' && active && <RemoveAgent agent={active} onClose={() => setPanel(null)} onRemoved={() => {setPanel(null); void load();}}/>}
  </div>;
}

type Listed = ConsoleAgent | AgentRow;
const isOwn = (agent: Listed): agent is ConsoleAgent => 'harness_label' in agent;
/** Each group with its agents below its name. Until a group exists there is only the list `without` them. */
function Sections({all, without, closed, onEdit, children}: {
  all: GroupSection<Listed>[]; without: ConsoleAgent[]; closed: ReturnType<typeof useClosedGroups>; onEdit: (name: string) => void; children: (own: ConsoleAgent[], rows: AgentRow[]) => ReactNode;
}) {
  const id = useId();
  if (!all.length) return <>{children(without, [])}</>;
  return <div>{all.map((section, index) => {
    const open = closed.isOpen(section.key), list = `${id}-${index}`;
    return <section key={section.key} aria-label={sectionName(section)} className={open ? 'mb-6 last:mb-0' : 'mb-1'} data-testid="agent-group">
      <div className="-ml-1 flex min-h-9 items-center gap-1"><h2 className="min-w-0"><GroupHeading section={section} states={section.agents.filter(isOwn).map(consoleState)} open={open} controls={list}
        onToggle={() => closed.change(section.key, !open)}/></h2>
        {section.name !== null && <button type="button" className="shrink-0 rounded-lg p-1.5 text-surface-500 hover:bg-surface-100 dark:hover:bg-surface-700" aria-label={`Edit the group ${section.name}`} title="Edit group"
          onClick={() => onEdit(section.name!)}><Pencil size={15}/></button>}</div>
      <div id={list} hidden={!open} className="mt-2 space-y-3">{open && children(section.agents.filter(isOwn), section.agents.filter((agent): agent is AgentRow => !isOwn(agent)))}</div>
    </section>;
  })}</div>;
}

function RemoveAgent({agent, onClose, onRemoved}: {agent: ConsoleAgent; onClose: () => void; onRemoved: () => void}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  return <AgentActionModal title={`Delete ${agent.name}?`} compact onClose={onClose} busy={busy} expandable={false}>
    <p className="text-sm">The agent leaves Nexus{agent.open_conversation ? ' and its harness stops' : ''}. Its conversations stay in {agent.harness_label}{agent.machine?.name ? ` on ${agent.machine.name}` : ''}, and the project files do not change.</p>
    {error && <p role="alert" className="mt-3 text-sm text-red-700 dark:text-red-300">{error}</p>}
    <AgentModalFooter><ModalCancelButton onClose={onClose}/><button className="btn btn-danger" disabled={busy} onClick={() => {
      setBusy(true);
      agentConsoleApi.remove(agent.agent_id).then(onRemoved).catch(reason => {setError((reason as Error).message); setBusy(false);});
    }}>Delete</button></AgentModalFooter>
  </AgentActionModal>;
}
