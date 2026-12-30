import {useState, type FormEvent} from 'react';
import {AgentActionModal, AgentModalFooter, ModalCancelButton} from './AgentActionModal';
import {agentConsoleApi, type ConsoleAgent, type ConsoleHarness} from '../agentConsoleApi';
import {permissionLabel} from '../agentConsolePresentation';
import {freshLook, type Look} from '../agentLook';
import {harnessId} from '../harnessIdentity';
import {HarnessIcon} from './AgentAvatar';
import {AccessButton} from './AgentAccess';
import {AgentLookFields} from './AgentLookFields';
import {ModelChoice} from './ModelChoice';

const FIELD = 'mt-1 w-full rounded-lg border border-surface-300 bg-white px-3 py-2 text-sm dark:border-surface-600 dark:bg-surface-800';

/** One form for everything that defines an agent. */
export function AgentDefinitionForm({agent, others, harnesses, projects, onClose, onSaved, onAccess}: {
  agent: ConsoleAgent | null; others: Parameters<typeof freshLook>[0]; harnesses: ConsoleHarness[]; projects: string[];
  onClose: () => void; onSaved: (agentId: string) => void; onAccess: (agentId: string) => void;
}) {
  const [name, setName] = useState(agent?.name ?? '');
  const [look, setLook] = useState<Look>(() => agent ? {color: agent.color, avatar: agent.avatar} : freshLook(others));
  const [harness, setHarness] = useState(agent?.harness ?? harnesses.find(item => item.available)?.id ?? harnesses[0]?.id ?? '');
  const [project, setProject] = useState(agent?.project ?? projects[0] ?? '');
  const [model, setModel] = useState(agent?.model ?? '');
  const [thinking, setThinking] = useState(agent?.thinking ?? '');
  const [instructions, setInstructions] = useState(agent?.instructions ?? '');
  const [mode, setMode] = useState(agent?.permission_mode ?? '');
  const [answers, setAnswers] = useState(agent?.answers_messages ?? false);
  const [calls, setCalls] = useState(agent?.accepts_calls ?? true);
  const [tools, setTools] = useState(agent?.nexus_tools ?? true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const selected = harnesses.find(item => item.id === harness);
  const modes = selected?.permission_modes ?? [];
  const submit = (event: FormEvent) => {
    event.preventDefault();
    setBusy(true); setError(null);
    const definition = {name: name.trim(), ...look, harness, project_root: project.trim(), model: model.trim() || null,
      instructions: instructions.trim() || null, permission_mode: modes.includes(mode) ? mode : null, thinking: thinking || null,
      answers_messages: answers, accepts_calls: calls, nexus_tools: tools};
    (agent ? agentConsoleApi.save(agent.agent_id, definition) : agentConsoleApi.create(definition))
      .then(result => onSaved(result.agent_id))
      .catch(reason => {setError((reason as Error).message); setBusy(false);});
  };
  return <AgentActionModal title={agent ? `Edit ${agent.name}` : 'New agent'} onClose={onClose} busy={busy} expandable={false} testId="agent-definition">
    <form id="agent-definition-form" onSubmit={submit} className="space-y-4 text-sm">
      <AgentLookFields id={agent?.agent_id ?? 'new'} name={name} look={look} onName={setName} onLook={setLook} autoFocus={!agent}/>
      <fieldset><legend className="font-medium">Harness</legend>
        <div className="mt-1 flex flex-wrap gap-2">{harnesses.map(item => <label key={item.id}
          className={`flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-2 ${harness === item.id
            ? 'border-accent-500 bg-accent-50 dark:bg-accent-900/40' : 'border-surface-300 dark:border-surface-600'} ${item.available ? '' : 'opacity-60'}`}>
          <input type="radio" name="harness" value={item.id} checked={harness === item.id} disabled={!item.available}
            onChange={() => {setHarness(item.id); setModel(''); setThinking('');}}/><HarnessIcon harness={{id: harnessId(item.id), label: item.label}} size={18}/>{item.label}{!item.available && <span className="text-xs text-surface-500">Not installed</span>}
        </label>)}</div></fieldset>
      <label className="block font-medium">Project folder
        <input className={`${FIELD} font-mono`} value={project} onChange={event => setProject(event.target.value)} required list="agent-projects" placeholder="/Users/you/projects/shop" spellCheck={false}/>
        <datalist id="agent-projects">{projects.map(item => <option key={item} value={item}/>)}</datalist></label>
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
        <span><span className="font-medium">Other agents can call this agent</span>
          <span className="block text-xs text-surface-500">Each call starts a new session that does one task, answers and ends. The conversation of the agent does not change. This also uses your account and the same hourly limit.</span></span></label>
      {agent?.open_conversation && <p className="text-xs text-surface-500">The harness is running now. Stop it and open it again to use the changes.</p>}
      {error && <p role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-red-800 dark:bg-red-900/30 dark:text-red-200">{error}</p>}
    </form>
    <AgentModalFooter>{agent && <AccessButton onClick={() => onAccess(agent.agent_id)}/>}<ModalCancelButton onClose={onClose}/>
      <button type="submit" form="agent-definition-form" className="btn btn-primary" disabled={busy || !name.trim() || !selected?.available}>
        {agent ? 'Save' : 'Create and open'}</button></AgentModalFooter>
  </AgentActionModal>;
}
