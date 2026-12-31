import {useState, type FormEvent} from 'react';
import {Laptop, Pencil, Trash2} from 'lucide-react';
import {agentConsoleApi, type ConsoleMachine} from '../agentConsoleApi';
import {agentCount, machineDetails, machineName, machineState} from '../machines';
import {AgentActionModal, AgentModalFooter, ModalCancelButton} from './AgentActionModal';

export const ICON = 'rounded-lg p-2 text-surface-500 hover:bg-surface-100 dark:hover:bg-surface-700';

/** The computers that the person connected, with what they can do about each one. */
export function OtherComputers({machines, onConnect, onChanged}: {machines: ConsoleMachine[]; onConnect: () => void; onChanged: () => void}) {
  const [panel, setPanel] = useState<{kind: 'rename' | 'remove'; machine: ConsoleMachine} | null>(null);
  const close = () => setPanel(null), changed = () => {close(); onChanged();};
  if (!machines.length) return null;
  return <section className="mt-8" data-testid="other-computers"><h2 className="font-semibold">Other computers</h2>
    <p className="mb-3 text-sm text-surface-500">Agents can work there as on this one. Choose the computer when you create or edit an agent.</p>
    <ul className="panel divide-y divide-surface-200 dark:divide-surface-700">{machines.map(machine => <li key={machine.id} className="flex items-center gap-3 px-4 py-3">
      <Laptop size={26} className={machine.online ? 'shrink-0 text-emerald-600 dark:text-emerald-400' : 'shrink-0 text-surface-400'} aria-hidden="true"/>
      <div className="mr-auto min-w-0"><p className="truncate text-sm font-medium">{machine.name} <span className="font-normal text-surface-500">{machineDetails(machine)}</span></p>
        <p className="text-xs text-surface-500">{machineState(machine)}{machine.removed ? '' : ` · ${agentCount(machine.agents)}`}</p></div>
      {machine.removed ? <button className="btn btn-secondary" onClick={onConnect}>Connect again</button> : <>
        <button className={ICON} aria-label={`Rename ${machine.name}`} title="Rename" onClick={() => setPanel({kind: 'rename', machine})}><Pencil size={15}/></button>
        <button className={ICON} aria-label={`Remove ${machine.name}`} title="Remove" onClick={() => setPanel({kind: 'remove', machine})}><Trash2 size={15}/></button></>}</li>)}</ul>
    {panel?.kind === 'rename' && <Rename machine={panel.machine} onClose={close} onDone={changed}/>}
    {panel?.kind === 'remove' && <Remove machine={panel.machine} onClose={close} onDone={changed}/>}
  </section>;
}

interface PanelProps {machine: ConsoleMachine; onClose: () => void; onDone: () => void}
/** One change of a panel: it closes after success and shows why it failed. */
export function useChange(onDone: () => void) {
  const [busy, setBusy] = useState(false), [error, setError] = useState<string | null>(null);
  const run = (work: Promise<unknown>) => {setBusy(true); setError(null); work.then(onDone).catch(reason => {setError((reason as Error).message); setBusy(false);});};
  return {busy, run, problem: error && <p role="alert" className="mt-3 text-sm text-red-700 dark:text-red-300">{error}</p>};
}

function Rename({machine, onClose, onDone}: PanelProps) {
  const [name, setName] = useState(machine.name), {busy, run, problem} = useChange(onDone), next = machineName(name);
  const submit = (event: FormEvent) => {event.preventDefault(); run(agentConsoleApi.renameMachine(machine.id, next));};
  return <AgentActionModal title={`Rename ${machine.name}`} compact onClose={onClose} busy={busy} expandable={false}>
    <form id="rename-computer" onSubmit={submit}><label className="block text-sm font-medium">Name
      <input className="mt-1 w-full rounded-lg border border-surface-300 bg-white px-3 py-2 text-sm dark:border-surface-600 dark:bg-surface-800" value={name}
        onChange={event => setName(event.target.value)} maxLength={40} spellCheck={false} autoFocus/></label>
      {next !== name.trim() && next && <p className="mt-1 text-xs text-surface-500">Nexus saves it as {next}.</p>}{problem}</form>
    <AgentModalFooter><ModalCancelButton onClose={onClose}/><button type="submit" form="rename-computer" className="btn btn-primary" disabled={busy || !next || next === machine.name}>Save</button></AgentModalFooter>
  </AgentActionModal>;
}

function Remove({machine, onClose, onDone}: PanelProps) {
  const {busy, run, problem} = useChange(onDone);
  return <AgentActionModal title={`Remove ${machine.name}?`} compact onClose={onClose} busy={busy} expandable={false}>
    <p className="text-sm">Nexus closes its terminals there and the computer loses its access. {machine.agents > 0
      ? `${machine.agents === 1 ? 'Its agent stays' : 'Its agents stay'} in Nexus, but cannot work until you connect the computer again or choose another one.` : ''} The conversations stay in the harnesses.</p>{problem}
    <AgentModalFooter><ModalCancelButton onClose={onClose}/><button className="btn btn-danger" disabled={busy} onClick={() => run(agentConsoleApi.removeMachine(machine.id))}>Remove</button></AgentModalFooter>
  </AgentActionModal>;
}
