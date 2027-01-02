import {useState, type FormEvent} from 'react';
import {AgentActionModal, AgentModalFooter, ModalCancelButton} from './AgentActionModal';
import {agentConsoleApi, type ConsoleAgent, type ConsoleHarness, type ConsoleMachine, type HarnessHistory, type HarnessSession} from '../agentConsoleApi';
import {conversationLabel, permissionLabel} from '../agentConsolePresentation';
import {terminalNote} from '../harnessHistory';
import {agentNameFor, copyAdvice, sessionTitle} from '../harnessSessions';
import {freshLook, type Look} from '../agentLook';
import {harnessId} from '../harnessIdentity';
import {changedGroup, groupNames, type InGroup} from '../agentGroups';
import {HarnessIcon} from './AgentAvatar';
import {AccessButton} from './AgentAccess';
import {AgentLookFields} from './AgentLookFields';
import {ComputerChoice} from './ComputerChoice';
import {FolderChoice} from './FolderChoice';
import {GroupField} from './GroupField';
import {HarnessHistoryChoice} from './HarnessHistoryChoice';
import {ModelChoice} from './ModelChoice';

/** ``machine``: `null` is the computer of Nexus. */
export interface ChosenSession {machine: string | null; harness: string; session: HarnessSession}
const FIELD = 'mt-1 w-full rounded-lg border border-surface-300 bg-white px-3 py-2 text-sm dark:border-surface-600 dark:bg-surface-800';

/** One form for everything that defines an agent. ``from`` is a session that becomes its first conversation. */
export function AgentDefinitionForm({agent, from, machine: startOn = null, machines, others, harnesses: here, messageChoice, projects, onClose, onSaved, onAccess, onOtherSession}: {
  agent: ConsoleAgent | null; from?: ChosenSession; machine?: string | null; machines: ConsoleMachine[]; others: (Parameters<typeof freshLook>[0][number] & InGroup)[]; harnesses: ConsoleHarness[];
  /** System settings can show when messages reach the agent. A new one receives them at once. */
  messageChoice: boolean;
  projects: (machine: string | null) => string[];
  onClose: () => void; onSaved: (agentId: string) => void; onAccess: (agentId: string) => void; onOtherSession?: () => void;
}) {
  const session = from?.session;
  const [name, setName] = useState(agent?.name ?? (session ? agentNameFor(session) : ''));
  const [look, setLook] = useState<Look>(() => agent ? {color: agent.color, avatar: agent.avatar} : freshLook(others));
  const [group, setGroup] = useState(agent?.group ?? '');
  const [machine, setMachine] = useState(agent ? agent.machine?.id ?? null : from ? from.machine : startOn);
  const computer = machines.find(item => item.id === machine), harnesses = machine === null ? here : computer?.harnesses ?? [];
  const [wanted, setWanted] = useState(agent?.harness ?? from?.harness ?? '');
  // The list of another computer arrives a moment after it connected.
  const harness = harnesses.some(item => item.id === wanted) ? wanted : harnesses.find(item => item.available)?.id ?? harnesses[0]?.id ?? wanted;
  const [project, setProject] = useState(agent?.project ?? session?.folder ?? projects(machine)[0] ?? '');
  const [model, setModel] = useState(agent?.model ?? session?.model ?? '');
  const [thinking, setThinking] = useState(agent?.thinking ?? session?.thinking ?? '');
  const [instructions, setInstructions] = useState(agent?.instructions ?? '');
  const [mode, setMode] = useState(agent?.permission_mode ?? session?.permission_mode ?? '');
  const [answers, setAnswers] = useState(agent?.answers_messages ?? true);
  const [calls, setCalls] = useState(agent?.accepts_calls ?? true);
  const [tools, setTools] = useState(agent?.nexus_tools ?? true);
  const [creates, setCreates] = useState(agent?.creates_agents ?? false);
  const [elsewhere, setElsewhere] = useState(agent?.creates_elsewhere ?? false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const selected = harnesses.find(item => item.id === harness);
  const modes = selected?.permission_modes ?? [];
  const moves = !!agent && !!selected && harness !== agent.harness;
  const [history, setHistory] = useState<HarnessHistory | null>();
  const ends = moves && !!history, note = terminalNote(agent, ends);
  const advice = session ? copyAdvice(session, selected?.label ?? 'The harness') : null;
  const [copy, setCopy] = useState(advice?.start ?? false);
  const chooseHarness = (next: string) => {setWanted(next); setModel(''); setThinking('');};
  const chooseMachine = (next: string | null) => {
    const offered = next === null ? here : machines.find(item => item.id === next)?.harnesses ?? [];
    setMachine(next); setProject(projects(next)[0] ?? '');
    chooseHarness(offered.find(item => item.id === harness && item.available)?.id ?? offered.find(item => item.available)?.id ?? '');
  };
  const submit = (event: FormEvent) => {
    event.preventDefault();
    setBusy(true); setError(null);
    const definition = {name: name.trim(), ...look, ...changedGroup(agent?.group, group), harness, project_root: project, model: model.trim() || null,
      instructions: instructions.trim() || null, permission_mode: modes.includes(mode) ? mode : null, thinking: thinking || null,
      answers_messages: answers, accepts_calls: calls, nexus_tools: tools, creates_agents: creates && tools, creates_elsewhere: creates && tools && elsewhere, machine_id: machine,
      ...(moves && history ? {history} : {})};
    (agent ? agentConsoleApi.save(agent.agent_id, definition) : agentConsoleApi.create({...definition, ...(session ? {session: {id: session.id, copy}} : {})}))
      .then(result => onSaved(result.agent_id))
      .catch(reason => {setError((reason as Error).message); setBusy(false);});
  };
  return <AgentActionModal title={agent ? `Edit ${agent.name}` : session ? 'Continue a session' : 'New agent'} onClose={onClose} busy={busy} expandable={false} testId="agent-definition">
    <form id="agent-definition-form" onSubmit={submit} className="space-y-4 text-sm">
      <AgentLookFields id={agent?.agent_id ?? 'new'} name={name} look={look} onName={setName} onLook={setLook} autoFocus={!agent}/>
      <GroupField value={group} groups={groupNames(others)} onChange={setGroup}/>
      {session && advice ? <fieldset className="min-w-0"><legend className="font-medium">Session</legend>
        <div className="mt-1 flex items-center gap-3 rounded-lg border border-surface-300 px-3 py-2 dark:border-surface-600" data-testid="chosen-session">
          <HarnessIcon harness={{id: harnessId(harness), label: selected?.label ?? ''}} size={20}/>
          <p className="mr-auto min-w-0"><span className="block truncate font-medium" title={sessionTitle(session)}>{sessionTitle(session)}</span>
            <span className="block truncate text-xs text-surface-500" title={session.folder}>{conversationLabel(session.used_at)} · {session.folder}{computer ? ` on ${computer.name}` : ''}</span></p>
          {onOtherSession && <button type="button" className="btn btn-secondary shrink-0" onClick={onOtherSession}>Change</button>}</div>
        <label className="mt-2 flex items-start gap-2"><input type="checkbox" className="mt-1" checked={copy} disabled={advice.required} onChange={event => setCopy(event.target.checked)}/>
          <span><span className="font-medium">Continue in a copy</span><span className="block text-xs text-surface-500">{advice.note}</span></span></label></fieldset>
      : <><ComputerChoice machines={machines} chosen={machine} onChoose={chooseMachine}/>
      <fieldset><legend className="font-medium">Harness</legend>
        {machine !== null && !harnesses.length && <p className="mt-1 text-surface-500">{computer?.online ? `Looking for the harnesses of ${computer.name}…` : agent?.harness_label}</p>}
        <div className="mt-1 flex flex-wrap gap-2">{harnesses.map(item => <label key={item.id}
          className={`flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-2 ${harness === item.id
            ? 'border-accent-500 bg-accent-50 dark:bg-accent-900/40' : 'border-surface-300 dark:border-surface-600'} ${item.available ? '' : 'opacity-60'}`}>
          <input type="radio" name="harness" value={item.id} checked={harness === item.id} disabled={!item.available}
            onChange={() => chooseHarness(item.id)}/><HarnessIcon harness={{id: harnessId(item.id), label: item.label}} size={18}/>{item.label}{!item.available && <span className="text-xs text-surface-500">Not installed</span>}
        </label>)}</div>
        {computer?.online && harnesses.length > 0 && !harnesses.some(item => item.available) && <p className="mt-1 text-xs text-surface-500">Install a harness on {computer.name} and sign in to it there.</p>}</fieldset>
      {moves && <HarnessHistoryChoice agent={agent} history={history} onChoose={setHistory}/>}
      {(machine === null || computer?.online) ? <FolderChoice key={machine ?? 'here'} machine={machine} folder={project} recent={projects(machine)} onChoose={setProject}/>
        : <p className="text-surface-500">Project folder: {project}</p>}</>}
      {machine !== null && !computer?.online && <p role="status" className="rounded-lg bg-amber-50 px-3 py-2 text-amber-900 dark:bg-amber-900/30 dark:text-amber-100">
        {!computer || computer.removed ? 'The computer of this agent was removed. Choose another one, or connect it again.' : `${computer.name} is not connected now. You can save when it is back.`}</p>}
      <label className="block font-medium">Instructions <span className="font-normal text-surface-500">(optional)</span>
        <textarea className={FIELD} rows={5} value={instructions} onChange={event => setInstructions(event.target.value)}
          placeholder="What this agent does and how it should work."/></label>
      <div className="grid gap-4 sm:grid-cols-2">
        {selected?.available && (machine === null || computer?.online) && <ModelChoice machine={machine} harness={harness} label={selected.label} model={model} thinking={thinking} onModel={setModel} onThinking={setThinking}/>}
        {modes.length > 0 && <label className="block font-medium">Permissions
          <select className={FIELD} value={modes.includes(mode) ? mode : ''} onChange={event => setMode(event.target.value)}>
            <option value="">Harness default</option>
            {modes.map(item => <option key={item} value={item}>{permissionLabel(item)}</option>)}</select></label>}
      </div>
      <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" checked={tools} onChange={event => setTools(event.target.checked)}/>
        <span><span className="font-medium">Work with other agents</span>
          <span className="block text-xs text-surface-500">It can send messages, share files and hand over work through Nexus, without asking you each time.</span></span></label>
      {messageChoice && <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" checked={answers} onChange={event => setAnswers(event.target.checked)}/>
        <span><span className="font-medium">Receive messages at once</span>
          <span className="block text-xs text-surface-500">A message from you or from another agent enters its conversation, even while it works. With the terminal closed, the agent runs to answer. This uses your account, up to 60 messages per hour. Otherwise messages wait in its inbox until it looks.</span></span></label>}
      <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" checked={calls} onChange={event => setCalls(event.target.checked)}/>
        <span><span className="font-medium">Accept tasks in a separate session</span>
          <span className="block text-xs text-surface-500">Every agent can already send messages to this one, unless a rule prevents it. With this option they can also give it a task in a new session, which starts without its conversation, answers and ends. An answer to a message that this agent sent still goes to its conversation. This uses your account and the same hourly limit.</span></span></label>
      <label className={`flex items-start gap-2 ${tools ? '' : 'opacity-60'}`}><input type="checkbox" className="mt-1" checked={creates && tools} disabled={!tools} onChange={event => setCreates(event.target.checked)}/>
        <span><span className="font-medium">Create other agents</span>
          <span className="block text-xs text-surface-500">It can add up to 10 agents with its own access, and change them later. They stay until you delete them, and they cannot create more.</span></span></label>
      {creates && tools && <label className="ml-6 flex items-start gap-2"><input type="checkbox" className="mt-1" checked={elsewhere} onChange={event => setElsewhere(event.target.checked)}/>
        <span><span className="font-medium">Also in other projects</span>
          <span className="block text-xs text-surface-500">Without this option, the new agents work in the folder of this agent or inside it. With it, they can also work in the folder of every agent that this one reaches, on all your computers.</span></span></label>}
      {note && !ends && <p className="text-xs text-surface-500">{note}</p>}
    </form>
    {/* The error and the note are here and not in the form, because the end of the form is often out of view. */}
    <AgentModalFooter>{error && <p role="alert" className="order-first basis-full break-words rounded-lg bg-red-50 px-3 py-2 text-sm text-red-800 dark:bg-red-900/30 dark:text-red-200">{error}</p>}
      {agent && <AccessButton onClick={() => onAccess(agent.agent_id)}/>}
      <span role="status" className={note && ends ? 'max-sm:order-first max-sm:basis-full' : ''}>{ends && note}</span><ModalCancelButton onClose={onClose}/>
      <button type="submit" form="agent-definition-form" className="btn btn-primary" disabled={busy || !name.trim() || !project || !selected?.available || (machine !== null && !computer?.online) || (moves && history === undefined)}>
        {agent ? 'Save' : 'Create and open'}</button></AgentModalFooter>
  </AgentActionModal>;
}
