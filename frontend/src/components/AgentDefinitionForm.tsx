import {useState, type FormEvent} from 'react';
import {AgentActionModal, AgentModalFooter, ModalCancelButton} from './AgentActionModal';
import {agentConsoleApi, type ConsoleAgent, type ConsoleHarness, type HarnessSession} from '../agentConsoleApi';
import {conversationLabel, permissionLabel} from '../agentConsolePresentation';
import {agentNameFor, copyAdvice, sessionTitle} from '../harnessSessions';
import {freshLook, type Look} from '../agentLook';
import {harnessId} from '../harnessIdentity';
import {HarnessIcon} from './AgentAvatar';
import {AccessButton} from './AgentAccess';
import {AgentLookFields} from './AgentLookFields';
import {FolderChoice} from './FolderChoice';
import {ModelChoice} from './ModelChoice';

const FIELD = 'mt-1 w-full rounded-lg border border-surface-300 bg-white px-3 py-2 text-sm dark:border-surface-600 dark:bg-surface-800';

/** One form for everything that defines an agent. ``from`` is a session that becomes its first conversation. */
export function AgentDefinitionForm({agent, from, others, harnesses, projects, onClose, onSaved, onAccess, onOtherSession}: {
  agent: ConsoleAgent | null; from?: {harness: string; session: HarnessSession}; others: Parameters<typeof freshLook>[0]; harnesses: ConsoleHarness[]; projects: string[];
  onClose: () => void; onSaved: (agentId: string) => void; onAccess: (agentId: string) => void; onOtherSession?: () => void;
}) {
  const session = from?.session;
  const [name, setName] = useState(agent?.name ?? (session ? agentNameFor(session) : ''));
  const [look, setLook] = useState<Look>(() => agent ? {color: agent.color, avatar: agent.avatar} : freshLook(others));
  const [harness, setHarness] = useState(agent?.harness ?? from?.harness ?? harnesses.find(item => item.available)?.id ?? harnesses[0]?.id ?? '');
  const [project, setProject] = useState(agent?.project ?? session?.folder ?? projects[0] ?? '');
  const [model, setModel] = useState(agent?.model ?? session?.model ?? '');
  const [thinking, setThinking] = useState(agent?.thinking ?? session?.thinking ?? '');
  const [instructions, setInstructions] = useState(agent?.instructions ?? '');
  const [mode, setMode] = useState(agent?.permission_mode ?? session?.permission_mode ?? '');
  const [answers, setAnswers] = useState(agent?.answers_messages ?? false);
  const [calls, setCalls] = useState(agent?.accepts_calls ?? true);
  const [tools, setTools] = useState(agent?.nexus_tools ?? true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const selected = harnesses.find(item => item.id === harness);
  const modes = selected?.permission_modes ?? [];
  const advice = session ? copyAdvice(session, selected?.label ?? 'The harness') : null;
  const [copy, setCopy] = useState(advice?.start ?? false);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    setBusy(true); setError(null);
    const definition = {name: name.trim(), ...look, harness, project_root: project, model: model.trim() || null,
      instructions: instructions.trim() || null, permission_mode: modes.includes(mode) ? mode : null, thinking: thinking || null,
      answers_messages: answers, accepts_calls: calls, nexus_tools: tools};
    (agent ? agentConsoleApi.save(agent.agent_id, definition) : agentConsoleApi.create({...definition, ...(session ? {session: {id: session.id, copy}} : {})}))
      .then(result => onSaved(result.agent_id))
      .catch(reason => {setError((reason as Error).message); setBusy(false);});
  };
  return <AgentActionModal title={agent ? `Edit ${agent.name}` : session ? 'Continue a session' : 'New agent'} onClose={onClose} busy={busy} expandable={false} testId="agent-definition">
    <form id="agent-definition-form" onSubmit={submit} className="space-y-4 text-sm">
      <AgentLookFields id={agent?.agent_id ?? 'new'} name={name} look={look} onName={setName} onLook={setLook} autoFocus={!agent}/>
      {session && advice ? <fieldset className="min-w-0"><legend className="font-medium">Session</legend>
        <div className="mt-1 flex items-center gap-3 rounded-lg border border-surface-300 px-3 py-2 dark:border-surface-600" data-testid="chosen-session">
          <HarnessIcon harness={{id: harnessId(harness), label: selected?.label ?? ''}} size={20}/>
          <p className="mr-auto min-w-0"><span className="block truncate font-medium" title={sessionTitle(session)}>{sessionTitle(session)}</span>
            <span className="block truncate text-xs text-surface-500" title={session.folder}>{conversationLabel(session.used_at)} · {session.folder}</span></p>
          {onOtherSession && <button type="button" className="btn btn-secondary shrink-0" onClick={onOtherSession}>Change</button>}</div>
        <label className="mt-2 flex items-start gap-2"><input type="checkbox" className="mt-1" checked={copy} disabled={advice.required} onChange={event => setCopy(event.target.checked)}/>
          <span><span className="font-medium">Continue in a copy</span><span className="block text-xs text-surface-500">{advice.note}</span></span></label></fieldset>
      : <><fieldset><legend className="font-medium">Harness</legend>
        <div className="mt-1 flex flex-wrap gap-2">{harnesses.map(item => <label key={item.id}
          className={`flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-2 ${harness === item.id
            ? 'border-accent-500 bg-accent-50 dark:bg-accent-900/40' : 'border-surface-300 dark:border-surface-600'} ${item.available ? '' : 'opacity-60'}`}>
          <input type="radio" name="harness" value={item.id} checked={harness === item.id} disabled={!item.available}
            onChange={() => {setHarness(item.id); setModel(''); setThinking('');}}/><HarnessIcon harness={{id: harnessId(item.id), label: item.label}} size={18}/>{item.label}{!item.available && <span className="text-xs text-surface-500">Not installed</span>}
        </label>)}</div></fieldset>
      <FolderChoice folder={project} recent={projects} onChoose={setProject}/></>}
      <label className="block font-medium">Instructions <span className="font-normal text-surface-500">(optional)</span>
        <textarea className={FIELD} rows={5} value={instructions} onChange={event => setInstructions(event.target.value)}
          placeholder="What this agent does and how it should work."/></label>
      <div className="grid gap-4 sm:grid-cols-2">
        {selected?.available && <ModelChoice harness={harness} label={selected.label} model={model} thinking={thinking} onModel={setModel} onThinking={setThinking}/>}
        {modes.length > 0 && <label className="block font-medium">Permissions
          <select className={FIELD} value={modes.includes(mode) ? mode : ''} onChange={event => setMode(event.target.value)}>
            <option value="">Harness default</option>
            {modes.map(item => <option key={item} value={item}>{permissionLabel(item)}</option>)}</select></label>}
      </div>
      <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" checked={tools} onChange={event => setTools(event.target.checked)}/>
        <span><span className="font-medium">Work with other agents</span>
          <span className="block text-xs text-surface-500">It can send messages, share files and hand over work through Nexus, without asking you each time.</span></span></label>
      <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" checked={answers} onChange={event => setAnswers(event.target.checked)}/>
        <span><span className="font-medium">Receive messages at once</span>
          <span className="block text-xs text-surface-500">A message from you or from another agent enters its conversation, even while it works. With the terminal closed, the agent runs to answer. This uses your account, up to 60 messages per hour. Otherwise messages wait in its inbox until it looks.</span></span></label>
      <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" checked={calls} onChange={event => setCalls(event.target.checked)}/>
        <span><span className="font-medium">Accept tasks in a separate session</span>
          <span className="block text-xs text-surface-500">Every agent can already send messages to this one, unless a rule prevents it. With this option they can also give it a task in a new session, which starts without its conversation, answers and ends. An answer to a message that this agent sent still goes to its conversation. This uses your account and the same hourly limit.</span></span></label>
      {agent?.open_conversation && <p className="text-xs text-surface-500">The harness is running now. Stop it and open it again to use the changes.</p>}
      {error && <p role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-red-800 dark:bg-red-900/30 dark:text-red-200">{error}</p>}
    </form>
    <AgentModalFooter>{agent && <AccessButton onClick={() => onAccess(agent.agent_id)}/>}<ModalCancelButton onClose={onClose}/>
      <button type="submit" form="agent-definition-form" className="btn btn-primary" disabled={busy || !name.trim() || !project || !selected?.available}>
        {agent ? 'Save' : 'Create and open'}</button></AgentModalFooter>
  </AgentActionModal>;
}
