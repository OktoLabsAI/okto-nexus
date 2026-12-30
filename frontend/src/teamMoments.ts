// What just happened between two readings of the start page, so that the page can show it once.
import type {TeamSnapshot} from './api';
import type {TeamRow, TeamWork} from './teamPresentation';

export type MomentKind = 'message' | 'handoff' | 'taken' | 'done' | 'stopped' | 'asks' | 'ready' | 'joined';
/** `to` is the agent that receives or works. `null` is any agent. */
export interface Moment {key: string; kind: MomentKind; from: string | null; to: string | null; count: number; at: string}
/** How a row of a list shows that it changed. */
export type Mark = 'new' | 'work' | 'done' | 'asks' | 'stopped';
export interface Changes {moments: Moment[]; marks: Record<string, Mark>}

/** The map shows only what is recent. The lists mark everything that is new. */
const RECENT_MS = 60_000;
/** A record gets its time a moment before a reading can see it. */
const SLACK_MS = 5_000;
const ENDED = ['COMPLETED', 'REJECTED', 'CANCELLED', 'EXPIRED'];
const works = (team: TeamSnapshot) => [...team.work.active, ...team.work.ended];

export function teamChanges(before: TeamSnapshot, after: TeamSnapshot): Changes {
  const since = Date.parse(before.generated_at) - SLACK_MS, now = Date.parse(after.generated_at);
  // A shorter list can show an old record again. That record is not news.
  const later = (at: string) => Date.parse(at) > since, moments: Moment[] = [], marks: Changes['marks'] = {};
  const add = (kind: MomentKind, id: string, from: string, to: string | null, at: string, count = 1) => moments.push({key: `${kind} ${id} ${at}`, kind, from, to, count, at});

  const known = new Map(works(before).map(work => [work.handoff_id, work]));
  const change = (work: TeamWork, old: TeamWork | undefined) => {
    const {handoff_id: id, from, to} = work;
    if (!old && later(work.created_at)) {marks[id] = 'new'; add('handoff', id, from, to, work.created_at);}
    if (old ? old.status === work.status : !later(work.updated_at)) return;
    if (ENDED.includes(work.status)) {
      const kind = work.status === 'COMPLETED' ? 'done' : 'stopped';
      marks[id] = kind; add(kind, id, from, to, work.updated_at);
    } else if (old) {
      marks[id] = 'work';
      if (old.status === 'OPEN' && to) add('taken', id, from, to, work.updated_at);
    }
  };
  for (const work of works(after)) change(work, known.get(work.handoff_id));

  const read = new Set(before.exchanges.map(message => message.message_id));
  const fresh = after.exchanges.filter(message => !read.has(message.message_id) && later(message.created_at));
  for (const message of fresh) marks[message.message_id] = 'new';
  const links = new Map(before.links.map(link => [JSON.stringify([link.from, link.to]), link]));
  for (const link of after.links) {
    const old = links.get(JSON.stringify([link.from, link.to]));
    if (link.from === link.to || (old ? link.last_at <= old.last_at : !later(link.last_at))) continue;
    const seen = fresh.filter(message => message.from_agent_id === link.from && message.deliveries.some(item => item.recipient_agent_id === link.to));
    // The notice of a handoff is also a message. The handoff already tells it.
    const notices = seen.filter(message => message.handoff).length;
    const count = Math.max(seen.length - notices, link.count - (old?.count ?? 0) - notices, seen.length ? 0 : 1);
    if (count > 0) add('message', `${link.from} ${link.to}`, link.from, link.to, link.last_at, count);
  }
  if (moments.some(moment => moment.kind === 'message' || moment.kind === 'done')) marks.numbers = 'new';
  return {marks, moments: moments.filter(moment => now - Date.parse(moment.at) < RECENT_MS).sort((a, b) => a.at.localeCompare(b.at))};
}

export const agentRow = (id: string) => `agent ${id}`;
export function agentChanges(before: TeamRow[], after: TeamRow[], at = new Date().toISOString()): Changes {
  const old = new Map(before.map(row => [row.id, row.doing])), moments: Moment[] = [], marks: Changes['marks'] = {};
  for (const {id, doing} of after) {
    const was = old.get(id), add = (kind: MomentKind) => moments.push({key: `${kind} ${id} ${at}`, kind, from: null, to: id, count: 1, at});
    if (was === doing) continue;
    if (was === undefined) {marks[agentRow(id)] = 'new'; add('joined');}
    else if (doing === 'asks') {marks[agentRow(id)] = 'asks'; add('asks');}
    else if (doing === 'working') marks[agentRow(id)] = 'work';
    else if (was === 'working') marks[agentRow(id)] = 'done';
    else if (doing === 'ready' && was === 'away') {marks[agentRow(id)] = 'new'; add('ready');}
  }
  return {moments, marks};
}

/** One sentence. It also tells the news to a person who does not see the movement. */
export function momentWords({kind, from, to, count}: Moment, name: (id: string) => string): string {
  const word = (id: string | null) => id === null ? 'any agent' : id === 'operator' ? 'you' : name(id);
  const upper = (text: string) => from === 'operator' || to === 'operator' ? text[0].toUpperCase() + text.slice(1) : text;
  const work = from === 'operator' ? 'your handoff' : `the handoff from ${word(from)}`;
  switch (kind) {
    case 'message': return upper(`${word(from)} sent ${count === 1 ? 'a message' : `${count} messages`} to ${word(to)}.`);
    case 'handoff': return upper(to === null ? `${word(from)} created a handoff for any agent.` : `${word(from)} gave ${word(to)} a handoff.`);
    case 'taken': return upper(`${word(to)} started ${work}.`);
    case 'done': return to === null ? upper(`${work} is complete.`) : upper(`${word(to)} completed ${work}.`);
    case 'stopped': return `${work[0].toUpperCase()}${work.slice(1)} ended without a result.`;
    case 'asks': return `${word(to)} waits for your answer.`;
    case 'ready': return `${word(to)} is ready.`;
    case 'joined': return `${word(to)} joined the team.`;
  }
}

/** Where a sign starts and where it arrives. A result goes back to the agent that gave the work. */
export function momentRoute({kind, from, to}: Moment): {start: string | null; end: string | null} {
  return kind === 'done' || kind === 'stopped' ? {start: to, end: from} : kind === 'taken' ? {start: null, end: to} : {start: from, end: to};
}
