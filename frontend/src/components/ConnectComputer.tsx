import {useCallback, useEffect, useRef, useState} from 'react';
import {Check, Copy, Laptop} from 'lucide-react';
import {agentConsoleApi, type MachineList, type PendingMachine} from '../agentConsoleApi';
import {connectCommand, machineDetails, machineName} from '../machines';
import {AgentActionModal, AgentModalFooter, ModalCancelButton} from './AgentActionModal';

const FIELD = 'mt-1 w-full rounded-lg border border-surface-300 bg-white px-3 py-2 text-sm dark:border-surface-600 dark:bg-surface-800';

/** Nexus opens its port, the person runs one command on the other computer, and both screens show one code. */
export function ConnectComputer({onClose, onChanged, onNewAgent}: {onClose: () => void; onChanged: () => void; onNewAgent: (machine: string) => void}) {
  const [list, setList] = useState<MachineList | null>(null);
  const [name, setName] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<{id: string; name: string} | null>(null);
  const changed = useRef(onChanged); changed.current = onChanged;
  const look = useCallback((signal?: AbortSignal) => agentConsoleApi.machines(signal)
    .then(value => {setList(value); setError(null);}).catch(reason => {if (!signal?.aborted) setError((reason as Error).message);}), []);
  const expect = useCallback((signal?: AbortSignal) => agentConsoleApi.expectMachine().then(() => look(signal), reason => {
    // A computer that already waits needs an answer, even when the port has a problem.
    void look(signal).then(() => {if (!signal?.aborted) setError((reason as Error).message);});
  }), [look]);
  useEffect(() => {
    const abort = new AbortController();
    void expect(abort.signal);
    return () => abort.abort();
  }, [expect]);
  useEffect(() => {
    if (!list || done || busy) return;
    const abort = new AbortController(), timer = window.setTimeout(() => void look(abort.signal), 1500);
    return () => {window.clearTimeout(timer); abort.abort();};
  }, [list, done, busy, look]);
  const decide = (item: PendingMachine, allow: boolean) => {
    setBusy(true); setError(null);
    agentConsoleApi.decideMachine(item.id, allow)
      .then(result => {changed.current(); if (allow && result) setDone({id: result.id, name: item.name}); else return expect();})
      .catch(reason => {void look().then(() => setError((reason as Error).message));}).finally(() => setBusy(false));
  };
  const failure = error ?? list?.problem;
  const waiting = !!list && (list.expects_seconds > 0 || list.pending.length > 0);
  return <AgentActionModal title="Connect a computer" onClose={onClose} busy={busy} compact="tall" expandable={false} guardChanges={false} testId="connect-computer">
    <div className="space-y-4 text-sm">
      {done ? <p role="status" className="flex items-center gap-2 text-base"><Check size={20} className="text-emerald-600 dark:text-emerald-400" aria-hidden="true"/>
          <span><b>{done.name}</b> can now run agents of this Nexus.</span></p>
        : list?.pending.length ? list.pending.map(item => <Waiting key={item.id} item={item} busy={busy} onDecide={allow => decide(item, allow)}/>)
        : <><p className="text-surface-600 dark:text-surface-300">Your agents can then use the harnesses, the folders and the sessions of that computer. It needs macOS or Linux, and a harness that you already use there.</p>
          <label className="block font-medium">Name of the computer <span className="font-normal text-surface-500">(optional)</span>
            <input className={FIELD} value={name} onChange={event => setName(event.target.value)} placeholder="studio" maxLength={40} spellCheck={false} autoFocus/></label>
          <ol className="space-y-3">
            <li><p className="font-medium">1. Install the Connector on that computer</p><Command text="uv tool install okto-nexus-connector"/></li>
            <li><p className="font-medium">2. Run this there</p>{list ? <Command text={connectCommand(list.address, machineName(name))} testId="connect-command"/> : <p className="mt-1 text-surface-500">Opening the port…</p>}</li></ol>
          {list && !failure && <p role="status" className="text-surface-500">{waiting ? 'Waiting for the computer…' : 'Nexus stopped waiting, because no computer came.'}
            {!waiting && <button type="button" className="btn btn-secondary ml-3" onClick={() => void expect()}>Wait again</button>}</p>}</>}
      {failure && <p role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-red-800 dark:bg-red-900/30 dark:text-red-200">{failure}
        {!list?.pending.length && <button type="button" className="btn btn-secondary ml-3" onClick={() => {setError(null); void expect();}}>Try again</button>}</p>}
    </div>
    <AgentModalFooter><ModalCancelButton onClose={onClose}>{done ? 'Done' : 'Close'}</ModalCancelButton>
      {done && <button type="button" className="btn btn-primary" onClick={() => onNewAgent(done.id)}>New agent on {done.name}</button>}</AgentModalFooter>
  </AgentActionModal>;
}

function Waiting({item, busy, onDecide}: {item: PendingMachine; busy: boolean; onDecide: (allow: boolean) => void}) {
  return <section className="rounded-xl border border-surface-300 p-4 dark:border-surface-600" data-testid="pending-computer">
    <p className="flex items-center gap-2"><Laptop size={18} className="text-surface-500" aria-hidden="true"/><span><b>{item.name}</b> wants to connect</span></p>
    <p className="ml-[26px] text-xs text-surface-500">{[machineDetails(item), item.address].filter(Boolean).join(' · ')}</p>
    <p className="my-3 text-center font-mono text-3xl font-semibold tracking-widest" aria-label={`Code ${item.code}`}>{item.code}</p>
    <p className="text-surface-600 dark:text-surface-300">Allow it only when that computer shows the same code. Agents then work there with your user account.</p>
    <div className="mt-3 flex justify-end gap-2"><button type="button" className="btn btn-secondary" disabled={busy} onClick={() => onDecide(false)}>Refuse</button>
      <button type="button" className="btn btn-primary" disabled={busy} onClick={() => onDecide(true)}>Allow</button></div>
  </section>;
}

function Command({text, testId}: {text: string; testId?: string}) {
  const [copied, setCopied] = useState(false);
  useEffect(() => setCopied(false), [text]);
  return <div className="relative mt-1"><pre data-testid={testId} className="overflow-x-auto whitespace-pre-wrap break-all rounded-lg bg-surface-100 p-3 pr-12 font-mono text-xs dark:bg-surface-800">{text}</pre>
    <button type="button" aria-label="Copy" title="Copy" className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded-lg p-2 text-surface-500 hover:bg-surface-200 dark:hover:bg-surface-700"
      onClick={() => {void navigator.clipboard.writeText(text).then(() => setCopied(true));}}>{copied ? <Check size={15}/> : <Copy size={15}/>}</button></div>;
}
