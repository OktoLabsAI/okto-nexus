import {useCallback, useEffect, useState, type FormEvent, type ReactNode} from 'react';
import {ShieldCheck} from 'lucide-react';
import {agentIdentity} from '../agentIdentity';
import {audienceSummary, ownedCapabilities, permissionSummary, roleSummary} from '../agentAccess';
import {api, type AgentRow, type CapabilityRow, type PermissionFlags, type PresetsPayload, type TagKeyRow} from '../api';
import {AgentActionModal, AgentModalFooter, ModalCancelButton, useAgentModalTransition} from './AgentActionModal';
import {AgentTagsEditor} from './AgentTagsEditor';
import {CapabilityPicker} from './CapabilityPicker';
import {useConfirm} from './Confirm';
import {HarnessCommands} from './ConnectHarness';
import {countEnabled, mergeFlags, PermissionFlagsEditor} from './PermissionFlagsEditor';

const FIELD = 'mt-1 w-full rounded-lg border border-surface-300 bg-white px-3 py-2 text-sm dark:border-surface-600 dark:bg-surface-800';
type Section = 'permissions' | 'role' | 'audience' | 'key';
interface Data {agents: AgentRow[]; presets: PresetsPayload; tags: TagKeyRow[]; capabilities: CapabilityRow[]; styled: boolean}

/** What one agent may do and whom it reaches. One line for each subject, and the editor of one subject at a time. */
export function AgentAccess({agentId, persistent = false, onClose, onChanged}: {
  agentId: string; persistent?: boolean; onClose: () => void; onChanged: () => void;
}) {
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [section, setSection] = useState<Section | null>(null);
  const [key, setKey] = useState('');
  const {confirm, dialog} = useConfirm({agentModal: true});
  const load = useCallback(() => Promise.all([api.agents(), api.presets(), api.tags(), api.capabilities(), api.agentCommunication(agentId)])
    .then(([agents, presets, tags, capabilities, style]) => {
      setData({agents: agents.items, presets, tags: tags.items, capabilities: capabilities.items, styled: !!style.communication}); setError(null);
    }).catch(reason => setError((reason as Error).message)), [agentId]);
  useEffect(() => {void load();}, [load]);
  const changed = () => load().then(onChanged);
  const agent = data?.agents.find(item => item.agent_id === agentId);
  const name = agent ? agentId === 'operator' ? 'You' : agentIdentity(agent).name : agentId;
  const back = () => setSection(null);
  if (data && agent && section === 'permissions') return <Permissions agent={agent} name={name} presets={data.presets} onClose={back} onSaved={changed}/>;
  if (data && agent && section === 'role') return <Role agent={agent} name={name} catalog={data.capabilities} onClose={back} onSaved={() => {back(); void changed();}}/>;
  if (data && agent && section === 'audience') return <AgentActionModal key="audience" title={`Tags and audience of ${name}`} wide onClose={back} testId="agent-audience">
    <AgentTagsEditor agent={agent} catalog={data.tags} agents={data.agents} onSaved={changed} onClose={back}/></AgentActionModal>;
  if (section === 'key') return <AgentActionModal key="key" title={`New key of ${name}`} onClose={back} compact="tall" expandable={false} guardChanges={false} testId="agent-key">
    <HarnessCommands agentId={agentId} apiKey={key} replaces onConnected={onChanged}/>
    <AgentModalFooter><ModalCancelButton onClose={back}>Done</ModalCancelButton></AgentModalFooter></AgentActionModal>;
  const person = agentId === 'operator';
  return <AgentActionModal key="access" title={person ? 'Your access' : `Access of ${name}`} onClose={onClose} compact="tall" expandable={false} testId="agent-access">
    {dialog}
    {error && <p role="alert" className="mb-3 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-800 dark:bg-red-900/30 dark:text-red-200">{error}</p>}
    {!data && !error && <p className="text-sm text-surface-500">Loading…</p>}
    {data && agent && <dl className="divide-y divide-surface-200 text-sm dark:divide-surface-700">
      <Line label="Permissions" value={permissionSummary(agent, data.presets.items, countEnabled(mergeFlags(data.presets.registry, agent.permissions)))}>
        <button className="btn btn-secondary" aria-label="Change permissions" onClick={() => setSection('permissions')}>Change</button></Line>
      <Line label="Tags and audience" value={audienceSummary(agent)}>
        <button className="btn btn-secondary" aria-label="Change tags and audience" onClick={() => setSection('audience')}>Change</button></Line>
      {!person && <Line label="Role and capabilities" value={roleSummary(agent)}>
        <button className="btn btn-secondary" aria-label="Change role and capabilities" onClick={() => setSection('role')}>Change</button></Line>}
      {data.styled && <Line label="Communication style" value="An earlier version of Nexus added one. The agent still receives it with its identity.">
        <button className="btn btn-secondary" onClick={() => confirm({title: 'Remove the communication style?', body: 'The agent follows only its own instructions from now on.',
          onConfirm: async () => {await api.setAgentCommunication(agentId, {}); await changed();}})}>Remove</button></Line>}
      {!person && <Line label="Status" value={agent.is_active ? 'Active' : 'Disabled. It cannot use Nexus.'}>
        <button className="btn btn-secondary" onClick={() => confirm({title: agent.is_active ? `Disable ${name}?` : `Enable ${name}?`,
          body: agent.is_active ? 'It cannot send, receive or work through Nexus until you enable it again.' : 'It can use Nexus again.',
          onConfirm: async () => {await api.updateAgent(agentId, {is_active: !agent.is_active}); await changed();}})}>{agent.is_active ? 'Disable' : 'Enable'}</button></Line>}
      {!person && !persistent && <Line label="Key" value="The harness proves with it who it is.">
        <button className="btn btn-secondary" onClick={() => confirm({title: `New key for ${name}?`, body: 'The present key stops now. You then configure the harness again with the new one.',
          onConfirm: async () => {const result = await api.regenerateKey(agentId); setKey(result.api_key); setSection('key'); onChanged();}})}>New key</button></Line>}
      {!person && !persistent && <Line label="Delete" value="It leaves Nexus and its key stops. The messages stay.">
        <button className="btn btn-danger" onClick={() => confirm({title: `Delete ${name}?`, body: 'The harness loses its access to Nexus. You cannot undo this.',
          onConfirm: async () => {await api.deleteAgent(agentId); onChanged(); onClose();}})}>Delete</button></Line>}
    </dl>}
    <AgentModalFooter><ModalCancelButton onClose={onClose}>Done</ModalCancelButton></AgentModalFooter>
  </AgentActionModal>;
}

/** Opens the access of the agent from its edit form. Changes that are not saved ask first. */
export function AccessButton({onClick}: {onClick: () => void}) {
  const leave = useAgentModalTransition();
  return <button type="button" className="btn btn-secondary mr-auto" onClick={() => leave(onClick)}><ShieldCheck size={15}/>Access</button>;
}

function Line({label, value, children}: {label: string; value: string; children: ReactNode}) {
  return <div className="flex items-center gap-4 py-3"><div className="mr-auto min-w-0"><dt className="font-medium">{label}</dt>
    <dd className="break-words text-surface-500">{value}</dd></div>{children}</div>;
}

function Permissions({agent, name, presets, onClose, onSaved}: {agent: AgentRow; name: string; presets: PresetsPayload; onClose: () => void; onSaved: () => Promise<unknown>}) {
  const [error, setError] = useState<string | null>(null);
  const apply = (body: {preset_id?: string | null; permissions?: PermissionFlags | null}) => {
    setError(null);
    api.updateAgent(agent.agent_id, body).then(onSaved).catch(reason => setError((reason as Error).message));
  };
  return <AgentActionModal title={`Permissions of ${name}`} wide guardChanges={false} onClose={onClose} testId="agent-permissions">
    <div className="space-y-4"><label className="block max-w-xs text-sm font-medium">Preset
      <select className={FIELD} value={agent.preset_id ?? ''} onChange={event => apply({preset_id: event.target.value || null})}>
        <option value="">Full access</option>
        {presets.items.map(item => <option key={item.preset_id} value={item.preset_id}>{item.name}</option>)}</select></label>
    <PermissionFlagsEditor flags={mergeFlags(presets.registry, agent.permissions)} registry={presets.registry} descriptions={presets.descriptions}
      onChange={permissions => apply({permissions})}/>
    {error && <p role="alert" className="text-sm text-red-700 dark:text-red-300">{error}</p>}</div>
    <AgentModalFooter><p className="mr-auto text-xs text-surface-500">Each change applies at once.</p><ModalCancelButton onClose={onClose}>Done</ModalCancelButton></AgentModalFooter>
  </AgentActionModal>;
}

function Role({agent, name, catalog, onClose, onSaved}: {agent: AgentRow; name: string; catalog: CapabilityRow[]; onClose: () => void; onSaved: () => void}) {
  const [role, setRole] = useState(agent.role ?? '');
  const [capabilities, setCapabilities] = useState(() => ownedCapabilities(agent));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    setBusy(true); setError(null);
    api.updateAgent(agent.agent_id, {role: role.trim(), capabilities}).then(onSaved).catch(reason => {setError((reason as Error).message); setBusy(false);});
  };
  return <AgentActionModal title={`Role and capabilities of ${name}`} onClose={onClose} busy={busy} compact="tall" expandable={false} testId="agent-role">
    <form id="agent-role-form" onSubmit={submit} className="space-y-4 text-sm">
      <p className="text-surface-500">Agents can hand over work to a role or to a capability instead of a name. The first agent that has it takes the work.</p>
      <label className="block font-medium">Role<input className={FIELD} value={role} onChange={event => setRole(event.target.value)} placeholder="reviewer"/></label>
      <div><p className="mb-1 font-medium">Capabilities</p>{catalog.length || capabilities.length ? <CapabilityPicker selected={capabilities} catalog={catalog} onChange={setCapabilities}/>
        : <p className="text-surface-500">Create capabilities in Advanced → Rules → Tags and capabilities.</p>}</div>
      {error && <p role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-red-800 dark:bg-red-900/30 dark:text-red-200">{error}</p>}
    </form>
    <AgentModalFooter><ModalCancelButton onClose={onClose}/><button type="submit" form="agent-role-form" className="btn btn-primary" disabled={busy}>Save</button></AgentModalFooter>
  </AgentActionModal>;
}
