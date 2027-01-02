// Groups of agents: one name that puts agents together in every list. It changes nothing that an agent does.
// The phone app has a copy of this file, so nothing here needs a browser.
import type {MessageRow} from './api';
import type {Moment} from './teamMoments';
import type {TeamLink} from './teamPresentation';

export const GROUP_LENGTH = 40, WITHOUT_GROUP = 'Without a group', ALL_GROUPS = 'All groups';
/** An older Nexus does not send the field. */
export interface InGroup {group?: string | null}
export interface GroupedAgent extends InGroup {agent_id: string}

/** The form that Nexus keeps. An empty name is no group. */
export const groupName = (text: string): string => text.trim().replace(/\s+/g, ' ').normalize('NFC');
/** Characters that leave no mark. Some words and emoji need them, but they do not make another group. */
const UNSEEN = /[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180d\u180f\u200c\u200d\u2065\u2800\u3164\ufe00-\ufe0f\uffa0\ufff0-\ufff8\u{e0000}-\u{e0fff}]/gu;
/** `backend` and `Backend` are one group. The agents without a group have the empty key. It is the rule of Nexus (`group_key`), so a form
 * says before the save what happens: `ß` is `SS` in large letters, and only the `ı` of Turkish stays another letter than `i`. */
export const groupKey = (name: string | null | undefined): string => groupName((name ?? '').replace(UNSEEN, '')).normalize('NFD').toLowerCase()
  .replace(/[^ı]+/g, part => part.toUpperCase().toLowerCase()).normalize('NFC');

/** `name` is `null` for the agents without a group. */
export interface GroupSection<T> {key: string; name: string | null; agents: T[]}
/** The groups by name, and the agents without one at the end. Inside a group the agents keep their order.
 * Without any group there is nothing to divide, so the answer is empty and a page looks as if groups did not exist. */
export function groupSections<T>(agents: readonly T[], groupOf: (agent: T) => string | null | undefined): GroupSection<T>[] {
  const sections = new Map<string, GroupSection<T>>();
  for (const agent of agents) {
    const name = groupOf(agent) ?? null, key = groupKey(name), section = sections.get(key);
    if (section) section.agents.push(agent); else sections.set(key, {key, name: key ? name : null, agents: [agent]});
  }
  const last = sections.get('');
  sections.delete('');
  if (!sections.size) return [];
  return [...sections.values()].sort((a, b) => a.key.localeCompare(b.key, undefined, {numeric: true})).concat(last ?? []);
}
export const sectionName = (section: Pick<GroupSection<unknown>, 'name'>): string => section.name ?? WITHOUT_GROUP;
/** The names of the groups that exist, for a list of suggestions. */
export const groupNames = (agents: readonly InGroup[]): string[] => groupSections(agents, agent => agent.group).flatMap(section => section.name ?? []);
/** What can complete the text of the person. A name that is complete offers the other groups again. */
export function suggestedGroups(names: string[], text: string): string[] {
  const key = groupKey(text);
  return names.some(name => groupKey(name) === key) ? names : names.filter(name => groupKey(name).includes(key));
}

/** What a closed group says about the agents inside. Who waits for the person comes before who works. */
export function groupState(agents: readonly {asks?: boolean; working?: boolean}[]): {text: string; asks: boolean} | null {
  const asks = agents.filter(agent => agent.asks).length, working = agents.filter(agent => agent.working).length;
  if (asks) return {text: asks === 1 ? '1 waits for you' : `${asks} wait for you`, asks: true};
  return working ? {text: `${working} working`, asks: false} : null;
}

/** The chosen groups that still exist. To choose all of them is the same as to choose none. */
export function groupChoice(chosen: readonly string[], sections: readonly Pick<GroupSection<unknown>, 'key'>[]): string[] {
  const kept = sections.map(section => section.key).filter(key => chosen.includes(key));
  return kept.length === sections.length ? [] : kept;
}
export const toggleGroup = (chosen: readonly string[], key: string, sections: readonly Pick<GroupSection<unknown>, 'key'>[]): string[] =>
  groupChoice(chosen.includes(key) ? chosen.filter(item => item !== key) : [...chosen, key], sections);

type Inside = (agentId: string) => boolean;
/** A message counts when both sides are in view. */
export const messageInView = (message: Pick<MessageRow, 'from_agent_id' | 'deliveries'>, inside: Inside): boolean =>
  inside(message.from_agent_id) && message.deliveries.some(item => inside(item.recipient_agent_id));
/** The person is never on the map, so only the agents decide. */
export const momentInView = ({from, to}: Pick<Moment, 'from' | 'to'>, inside: Inside): boolean =>
  [from, to].every(id => id === null || id === 'operator' || inside(id));
/** The messages between an agent in view and one that is not. `known` leaves out the person and agents that were removed. */
export const messagesOutside = (links: readonly TeamLink[], inside: Inside, known: Inside): number =>
  links.reduce((sum, link) => sum + (known(link.from) && known(link.to) && inside(link.from) !== inside(link.to) ? link.count : 0), 0);

/** What a form of one agent sends. A group that the person did not touch stays out: it can have another name by now. */
export const changedGroup = (before: string | null | undefined, text: string): {group?: string | null} =>
  groupName(text) === (before ?? '') ? {} : {group: groupName(text) || null};

/** One change of the group of some agents. `null` takes them out of their group. */
export interface GroupChange {agents: string[]; group: string | null}
/** The group that would take in this one, because it already has the new name. `old` is the group that the person edits. */
export const sameGroup = (names: string[], old: string | null, name: string): string | null =>
  names.find(item => groupKey(item) === groupKey(name) && groupKey(item) !== groupKey(old)) ?? null;
/** Who has a check mark in the window of the group `old`. `first`: its agents when the window opened, and `touched`: what the person changed.
 * So the window keeps what the person saw there, and an agent that somebody else puts into the group meanwhile comes along. */
export const groupMembers = (agents: readonly GroupedAgent[], old: string | null, first: ReadonlySet<string>, touched: ReadonlyMap<string, boolean>): Set<string> =>
  new Set(agents.filter(({agent_id: id, group}) => touched.get(id) ?? (first.has(id) || (old !== null && groupKey(group) === groupKey(old)))).map(agent => agent.agent_id));
/** What changes when the group `old` (or a new one) gets this name and these agents. Who leaves goes first:
 * a group that still has another agent keeps its spelling. Without agents the group goes away. */
export function groupChanges(agents: readonly GroupedAgent[], old: string | null, name: string, chosen: ReadonlySet<string>): GroupChange[] {
  const group = sameGroup(groupNames(agents), old, name) ?? groupName(name);
  const leave = old === null ? [] : agents.filter(agent => groupKey(agent.group) === groupKey(old) && !chosen.has(agent.agent_id));
  const enter = agents.filter(agent => chosen.has(agent.agent_id) && agent.group !== group);
  return [{agents: leave.map(agent => agent.agent_id), group: null}, {agents: enter.map(agent => agent.agent_id), group}].filter(change => change.agents.length);
}
/** Makes the group as the window shows it. Somebody else can have changed the agents in the meantime, so `changes` gets them as they are now.
 * After a problem it looks again: an answer that got lost is no problem when everything is done. */
export async function saveGroup<T>(read: () => Promise<T[]>, changes: (agents: T[]) => GroupChange[], send: (change: GroupChange) => Promise<unknown>): Promise<void> {
  let sent = false;
  try {
    for (const change of changes(await read())) {await send(change); sent = true;}
  } catch (reason) {
    const left = await read().then(changes).catch(() => null);
    if (left?.length !== 0) throw sent ? new Error('Only a part of the change was saved. Save again for the rest.') : reason;
  }
}
