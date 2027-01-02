import {useState, type FormEvent} from 'react';
import {api, type AgentRow} from '../api';
import {agentIdentity} from '../agentIdentity';
import type {Look} from '../agentLook';
import {changedGroup} from '../agentGroups';
import {AgentActionModal, AgentModalFooter, ModalCancelButton} from './AgentActionModal';
import {AccessButton} from './AgentAccess';
import {AgentLookFields} from './AgentLookFields';
import {GroupField} from './GroupField';

/** Name, look and group of a harness that runs in the person's own terminal. */
export function AgentIdentityForm({agent, groups, onClose, onSaved, onAccess}: {agent: AgentRow; groups: string[]; onClose: () => void; onSaved: () => void; onAccess: () => void}) {
  const [name, setName] = useState(agentIdentity(agent).name);
  const [look, setLook] = useState<Look>({color: agent.color, avatar: agent.avatar});
  const [group, setGroup] = useState(agent.group ?? '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    setBusy(true); setError(null);
    api.updateAgent(agent.agent_id, {metadata: {...agent.metadata, display_name: name.trim()}, ...look, ...changedGroup(agent.group, group)}).then(onSaved)
      .catch(reason => {setError((reason as Error).message); setBusy(false);});
  };
  return <AgentActionModal title={`Edit ${agentIdentity(agent).name}`} onClose={onClose} busy={busy} compact="tall" expandable={false} testId="agent-identity">
    <form id="agent-identity-form" onSubmit={submit} className="space-y-4 text-sm">
      <AgentLookFields id={agent.agent_id} name={name} look={look} onName={setName} onLook={setLook} startOpen/>
      <GroupField value={group} groups={groups} onChange={setGroup}/>
      {error && <p role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-red-800 dark:bg-red-900/30 dark:text-red-200">{error}</p>}
    </form>
    <AgentModalFooter><AccessButton onClick={onAccess}/><ModalCancelButton onClose={onClose}/>
      <button type="submit" form="agent-identity-form" className="btn btn-primary" disabled={busy || !name.trim()}>Save</button></AgentModalFooter>
  </AgentActionModal>;
}
