import {useEffect, useRef, useState, type FormEvent} from 'react';
import {api} from '../api';
import {GROUP_LENGTH, groupChanges, groupKey, groupMembers, groupName, groupNames, sameGroup, saveGroup, type GroupChange, type GroupedAgent} from '../agentGroups';
import type {AgentIdentity} from '../agentIdentity';
import {AgentActionModal, AgentModalFooter, ModalCancelButton} from './AgentActionModal';
import {AgentAvatar} from './AgentAvatar';

export interface GroupMember {agent_id: string; group?: string | null; identity: AgentIdentity}

/** One group: its name and its agents. `group` is `null` for a new one. */
export function GroupForm({group, agents, onClose, onChanged, onSaved}: {group: string | null; agents: GroupMember[]; onClose: () => void; /** The list of the page can be old. */ onChanged: () => void; onSaved: () => void}) {
  const mine = (agent: GroupMember) => group !== null && groupKey(agent.group) === groupKey(group), [name, setName] = useState(group ?? '');
  // The list of the page changes while the window is open. The rows stay where they are, and what the person sees here is what the choice means.
  // Its own agents are first, then the ones that are free, then the other groups.
  const rank = (agent: GroupMember) => mine(agent) ? '0' : groupKey(agent.group) ? `2 ${groupKey(agent.group)}` : '1';
  const [order] = useState(() => [...agents].sort((a, b) => rank(a).localeCompare(rank(b)) || a.identity.name.localeCompare(b.identity.name)).map(agent => agent.agent_id));
  const place = ({agent_id: id}: GroupMember) => order.includes(id) ? order.indexOf(id) : order.length, people = [...agents].sort((a, b) => place(a) - place(b));
  const [own] = useState(() => new Set(agents.filter(mine).map(agent => agent.agent_id))), [touched, setTouched] = useState<ReadonlyMap<string, boolean>>(new Map());
  const membersOf = (now: readonly GroupedAgent[]) => groupMembers(now, group, own, touched), chosen = membersOf(agents);
  const [removing, setRemoving] = useState(false), [busy, setBusy] = useState(false), [error, setError] = useState<string | null>(null);
  const other = sameGroup(groupNames(agents), group, name), joins = (agent: GroupMember) => other !== null && groupKey(agent.group) === groupKey(other);
  const save = async (changes: (now: readonly GroupedAgent[]) => GroupChange[]) => {
    setBusy(true); setError(null);
    try {
      await saveGroup(() => api.agents().then(({items}) => items), changes, change => api.setGroup(change.agents, change.group));
      onSaved();
    } catch (reason) {setError((reason as Error).message); setBusy(false); onChanged();}
  };
  // The window takes the focus when it opens, so `autoFocus` is too early.
  const first = useRef<HTMLInputElement>(null);
  useEffect(() => {if (group === null) first.current?.focus();}, []);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    void save(now => {
      const members = membersOf(now);
      if (!members.size) throw new Error('None of these agents exists any more.');
      return groupChanges(now, group, name, members);
    });
  };
  const toggle = (id: string) => setTouched(new Map(touched).set(id, !chosen.has(id)));
  return <AgentActionModal title={group === null ? 'New group' : `Edit the group ${group}`} compact={removing || 'picture'} onClose={onClose} busy={busy} expandable={false} testId="group-form">
    {removing ? <div className="text-sm"><p className="font-medium">Remove the group “{group}”?</p><p className="mt-1">The agents stay. Only the group goes away.</p></div>
    : <form id="group-form" onSubmit={submit} className="space-y-4 text-sm">
      <div><label className="block font-medium">Name
        <input className="mt-1 w-full rounded-lg border border-surface-300 bg-white px-3 py-2 text-sm font-normal dark:border-surface-600 dark:bg-surface-800" value={name}
          onChange={event => setName(event.target.value)} maxLength={GROUP_LENGTH} placeholder="Backend" autoComplete="off" ref={first}/></label>
        <p role="status" className="text-xs text-amber-700 dark:text-amber-400">{other !== null && <span className="mt-1 block break-words">{group === null ? `“${other}” exists already. The agents that you choose join it.` : `“${other}” exists already. The two groups become one.`}</span>}</p></div>
      <fieldset className="min-w-0"><legend className="font-medium">Agents</legend>
        <ul className="mt-1 grid gap-x-3 sm:grid-cols-2">{people.map(agent => {
          const on = joins(agent) || chosen.has(agent.agent_id), from = !mine(agent) && agent.group;
          return <li key={agent.agent_id} className="min-w-0"><label className={`flex min-h-11 items-center gap-2.5 rounded-lg px-2 py-1.5 ${joins(agent) ? '' : 'cursor-pointer hover:bg-surface-100 dark:hover:bg-surface-800'}`}>
            <input type="checkbox" className="shrink-0" checked={on} disabled={joins(agent)} onChange={() => toggle(agent.agent_id)}/>
            <AgentAvatar agent={agent.identity} size={28}/>
            <span className="min-w-0"><span className="block truncate" title={agent.identity.name}>{agent.identity.name}</span>
              {from && <span className="block truncate text-xs text-surface-500" title={from}>{on && !joins(agent) ? `Moves from ${from}` : `In ${from}`}</span>}</span></label></li>;
        })}</ul>
        {group !== null && !chosen.size && <p role="status" className="mt-2 text-xs text-surface-500">Choose at least one agent, or remove the group.</p>}</fieldset>
    </form>}
    {error && <p role="alert" className="mt-4 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-800 dark:bg-red-900/30 dark:text-red-200">{error}</p>}
    <AgentModalFooter>{removing ? <><button type="button" className="btn btn-secondary" disabled={busy} autoFocus onClick={() => {setRemoving(false); setError(null);}}>Keep the group</button>
      <button type="button" className="btn btn-danger" disabled={busy} onClick={() => void save(now => groupChanges(now, group, name, new Set()))}>Remove group</button></>
    : <>{group !== null && <button type="button" className="btn btn-secondary mr-auto" disabled={busy} onClick={() => {setRemoving(true); setError(null);}}>Remove group</button>}<ModalCancelButton onClose={onClose}/>
      <button type="submit" form="group-form" className="btn btn-primary" disabled={busy || !groupName(name) || !chosen.size || !groupChanges(agents, group, name, chosen).length}>Save</button></>}</AgentModalFooter>
  </AgentActionModal>;
}
