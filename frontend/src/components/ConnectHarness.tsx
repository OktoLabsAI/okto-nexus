import {useEffect, useRef, useState, type FormEvent} from 'react';
import {Check, Copy} from 'lucide-react';
import {api} from '../api';
import type {ConsoleHarness, ConsoleMachine, HarnessSession} from '../agentConsoleApi';
import {connectionId, MCP_CLIENTS, mcpCommand, mcpInstruction, type McpClient} from '../mcpConnection';
import {freshLook, type Look} from '../agentLook';
import {HarnessIcon} from './AgentAvatar';
import {AgentLookFields} from './AgentLookFields';
import {AgentActionModal, AgentModalFooter, ModalCancelButton} from './AgentActionModal';
import {ComputerChoice} from './ComputerChoice';
import {SessionChoice} from './SessionChoice';

const WAYS = [
  {id: 'here', title: 'Continue a session here', text: 'Nexus opens one of its sessions, with the history and the settings that it has.'},
  {id: 'there', title: 'Keep it in its own terminal', text: 'It reads and sends messages through Nexus, and its console stays where it is.'},
] as const;

/** Bring in a harness that the person uses in their own terminal. ``harnesses`` are those that Nexus can open. */
export function ConnectHarness({others, harnesses, machines, startWith = 'claude', startOn = null, onSession, onClose, onChanged}: {
  others: Parameters<typeof freshLook>[0]; harnesses: ConsoleHarness[]; machines: ConsoleMachine[]; startWith?: McpClient; startOn?: string | null;
  onSession: (machine: string | null, harness: string, session: HarnessSession) => void; onClose: () => void; onChanged: () => void;
}) {
  const [name, setName] = useState('');
  const [look, setLook] = useState<Look>(() => freshLook(others));
  const [client, setClient] = useState<McpClient>(startWith);
  const [way, setWay] = useState<'here' | 'there'>('here');
  const [created, setCreated] = useState<{id: string; key: string} | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const harness = MCP_CLIENTS.find(item => item.id === client)?.harness;
  const [machine, setMachine] = useState(startOn);
  const connected = machines.filter(item => !item.removed), offered = machine === null ? harnesses : connected.find(item => item.id === machine && item.online)?.harnesses ?? [];
  const local = offered.find(item => item.id === harness && item.available);
  const here = !!local && way === 'here';
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (here) return;
    setBusy(true); setError(null);
    api.createAgent({agent_id: connectionId(name), metadata: {display_name: name.trim(), ...(harness ? {harness} : {})}, ...look})
      .then(result => {setCreated({id: result.agent_id, key: result.api_key}); onChanged();})
      .catch(reason => setError((reason as Error).message)).finally(() => setBusy(false));
  };
  return <AgentActionModal title="Connect a running harness" onClose={onClose} busy={busy} compact={created ? 'tall' : false} expandable={false} guardChanges={false} testId="connect-harness">
    {!created ? <form id="connect-harness-form" onSubmit={submit} className="space-y-4 text-sm">
      <fieldset><legend className="font-medium">Harness</legend><div className="mt-1 flex flex-wrap gap-2">{MCP_CLIENTS.map(item => <label key={item.id}
        className={`flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-2 ${client === item.id ? 'border-accent-500 bg-accent-50 dark:bg-accent-900/40' : 'border-surface-300 dark:border-surface-600'}`}>
        <input type="radio" name="client" checked={client === item.id} onChange={() => setClient(item.id)}/><HarnessIcon harness={{id: item.harness, label: item.label}} size={18}/>{item.label}</label>)}</div></fieldset>
      {local && <fieldset><legend className="font-medium">How</legend><div className="mt-1 grid gap-2 sm:grid-cols-2">{WAYS.map(item => <label key={item.id}
        className={`flex cursor-pointer items-start gap-2 rounded-lg border px-3 py-2 ${way === item.id ? 'border-accent-500 bg-accent-50 dark:bg-accent-900/40' : 'border-surface-300 dark:border-surface-600'}`}>
        <input type="radio" name="way" className="mt-1" checked={way === item.id} onChange={() => setWay(item.id)}/><span><span className="font-medium">{item.title}</span>
          <span className="block text-xs text-surface-500">{item.text}</span></span></label>)}</div></fieldset>}
      {(here || (way === 'here' && machine !== null)) && <ComputerChoice machines={connected} chosen={machine} onChoose={setMachine}/>}
      {here ? <SessionChoice key={`${machine}:${local.id}`} machine={machine} harness={local.id} label={local.label} onChoose={session => onSession(machine, local.id, session)}/> : <>
        {!local && <p className="text-surface-500">{WAYS[1].text}</p>}
        <AgentLookFields id="new" name={name} look={look} onName={setName} onLook={setLook} placeholder="My laptop"/></>}
      {error && <p role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-red-800 dark:bg-red-900/30 dark:text-red-200">{error}</p>}
    </form> : <HarnessCommands agentId={created.id} apiKey={created.key} startWith={client} onConnected={onChanged}/>}
    <AgentModalFooter><ModalCancelButton onClose={onClose}>{created ? 'Done' : 'Cancel'}</ModalCancelButton>
      {!created && !here && <button type="submit" form="connect-harness-form" className="btn btn-primary" disabled={busy || !connectionId(name)}>Continue</button>}</AgentModalFooter>
  </AgentActionModal>;
}

/** What the person runs in the harness, and whether it arrived. The key is shown only here. */
export function HarnessCommands({agentId, apiKey, startWith = 'claude', replaces = false, onConnected}: {
  agentId: string; apiKey: string; startWith?: McpClient; replaces?: boolean; onConnected: () => void;
}) {
  const [client, setClient] = useState<McpClient>(startWith);
  const [connected, setConnected] = useState(false);
  const [copied, setCopied] = useState(false);
  // Only a new contact counts: the harness may have used its old key a moment ago.
  const before = useRef<string | null | undefined>(undefined);
  useEffect(() => {
    if (connected) return;
    const look = () => {
      api.agents().then(result => {
        const contact = result.items.find(item => item.agent_id === agentId)?.mcp?.at ?? null;
        if (before.current === undefined) before.current = contact;
        else if (contact !== before.current) {setConnected(true); onConnected();}
      }).catch(() => undefined);
    };
    look();
    const timer = window.setInterval(look, 2000);
    return () => window.clearInterval(timer);
  }, [agentId, connected, onConnected]);
  const command = mcpCommand(client, window.location.origin, apiKey);
  return <div className="space-y-4 text-sm">
    <div role="tablist" aria-label="Client" className="flex flex-wrap gap-2">{MCP_CLIENTS.map(item => <button key={item.id} type="button" role="tab" aria-selected={client === item.id}
      className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 ${client === item.id ? 'border-accent-500 bg-accent-50 dark:bg-accent-900/40' : 'border-surface-300 dark:border-surface-600'}`}
      onClick={() => {setClient(item.id); setCopied(false);}}><HarnessIcon harness={{id: item.harness, label: item.label}} size={16}/>{item.label}</button>)}</div>
    <p>{replaces && 'Remove the old okto-nexus entry of the harness first. '}{mcpInstruction(client)}</p>
    <div className="relative"><pre data-testid="mcp-command" className="overflow-x-auto whitespace-pre-wrap break-all rounded-lg bg-surface-100 p-3 pr-12 font-mono text-xs dark:bg-surface-800">{command}</pre>
      <button type="button" aria-label="Copy" title="Copy" className="absolute right-2 top-2 rounded-lg p-2 text-surface-500 hover:bg-surface-200 dark:hover:bg-surface-700"
        onClick={() => {void navigator.clipboard.writeText(command).then(() => setCopied(true));}}>{copied ? <Check size={15}/> : <Copy size={15}/>}</button></div>
    <p className="text-xs text-surface-500">It has the private key of this harness and is shown only now.</p>
    <p role="status" className={connected ? 'font-medium text-emerald-700 dark:text-emerald-400' : 'text-surface-500'}>{connected ? 'Connected.' : 'Waiting for the harness…'}</p>
  </div>;
}
