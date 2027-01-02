// What the start page says: who does what now, who talks with whom, and which work moves.
import type {AgentRow} from './api';
import type {ConsoleAgent} from './agentConsoleApi';
import {agentActivity, machineProblem} from './agentConsolePresentation';
import {identities, type AgentIdentity} from './agentIdentity';
import {mcpActivity} from './mcpConnection';

/** The agents that Home shows. The person is not one of them. */
export const activeAgents = <T extends Pick<AgentRow, 'agent_id' | 'is_active'>>(agents: T[]): T[] =>
  agents.filter(agent => agent.is_active && agent.agent_id !== 'operator');
/** Without an agent, the page that creates one is more useful. */
export const firstPage = (agents: Pick<AgentRow, 'agent_id' | 'is_active'>[]) => activeAgents(agents).length ? 'Home' : 'Consoles';

export interface TeamLink {from: string; to: string; count: number; last_at: string}
export interface TeamWork {handoff_id: string; status: string; from: string; to: string | null; text: string; created_at: string; updated_at: string}

export type Doing = 'asks' | 'working' | 'ready' | 'away';
export interface TeamTask {text: string | null; from: string; separate: boolean; since: string | null}
export interface TeamRow {id: string; identity: AgentIdentity; doing: Doing; text: string; since: string | null; tasks: TeamTask[]; terminal: boolean; group: string | null}

const ORDER: Doing[] = ['asks', 'working', 'ready', 'away'];

/** Who waits for the person is first, then who works. */
export function teamRows(consoles: ConsoleAgent[], agents: AgentRow[], now = Date.now()): TeamRow[] {
  const who = identities(agents, consoles), own = new Map(consoles.map(item => [item.agent_id, item]));
  return activeAgents(agents).map((agent): TeamRow => {
    const item = own.get(agent.agent_id), base = {id: agent.agent_id, identity: who(agent.agent_id), terminal: !!item, group: agent.group ?? null};
    if (!item) {
      const seen = mcpActivity(agent, now);
      return {...base, doing: seen.live ? 'ready' : 'away', text: seen.text, since: null, tasks: []};
    }
    const {state, since, tasks} = item.activity, card = agentActivity(item, new Date(now));
    const doing: Doing = machineProblem(item.machine) ? 'away' : state === 'asks' ? 'asks' : state === 'working' || tasks.length ? 'working' : card.live ? 'ready' : 'away';
    return {...base, doing, text: doing === 'working' ? 'Working' : card.text, since: doing === 'ready' || doing === 'away' ? null : since, tasks};
  }).sort((a, b) => ORDER.indexOf(a.doing) - ORDER.indexOf(b.doing) || a.identity.name.localeCompare(b.identity.name));
}

/** "just now", "4 min", "2 h" or "3 d". */
export function elapsed(since: string | null | undefined, now = Date.now()): string {
  const minutes = Math.floor((now - Date.parse(since ?? '')) / 60_000);
  if (!Number.isFinite(minutes)) return '';
  if (minutes < 1) return 'just now';
  return minutes < 60 ? `${minutes} min` : minutes < 1440 ? `${Math.floor(minutes / 60)} h` : `${Math.floor(minutes / 1440)} d`;
}

export interface TeamPair {a: string; b: string; count: number; lastAt: string; lastFrom: string}
/** Both directions of two agents are one line. The person is not on the map. */
export function teamPairs(links: TeamLink[], known: (id: string) => boolean): TeamPair[] {
  const pairs = new Map<string, TeamPair>();
  for (const link of links) {
    if (link.from === link.to || !known(link.from) || !known(link.to)) continue;
    const [a, b] = [link.from, link.to].sort(), key = JSON.stringify([a, b]), pair = pairs.get(key);
    const newest = !pair || link.last_at > pair.lastAt;
    pairs.set(key, {a, b, count: (pair?.count ?? 0) + link.count, lastAt: newest ? link.last_at : pair.lastAt, lastFrom: newest ? link.from : pair.lastFrom});
  }
  return [...pairs.values()].sort((x, y) => y.count - x.count || x.a.localeCompare(y.a));
}

export const MAP_AGENTS = 12;
/** The agents that talk come first when not all of them fit. Their order on the ring does not change. */
export function mapAgents(ids: string[], pairs: TeamPair[]): string[] {
  if (ids.length <= MAP_AGENTS) return ids;
  const volume = (id: string) => pairs.reduce((sum, pair) => sum + (pair.a === id || pair.b === id ? pair.count : 0), 0);
  const chosen = new Set([...ids].sort((a, b) => volume(b) - volume(a)).slice(0, MAP_AGENTS));
  return ids.filter(id => chosen.has(id));
}

export const MAP = {width: 400, height: 280};
/** Two agents stand side by side, so they need only the middle of the map. */
export const mapPart = (count: number): {top: number; height: number} => count === 2 ? {top: 82, height: 104} : {top: 0, height: MAP.height};
export function ringPlace(index: number, count: number): {x: number; y: number} {
  const turn = (count === 2 ? -Math.PI : -Math.PI / 2) + 2 * Math.PI * index / Math.max(count, 1);
  return {x: MAP.width / 2 + 148 * Math.cos(turn), y: MAP.height / 2 - 8 + 94 * Math.sin(turn)};
}
type Point = {x: number; y: number};
/** A line bends to the middle, so that it does not cross the faces between its ends. */
function linkBend(from: Point, to: Point): Point {
  const pull = .45, x = (from.x + to.x) / 2, y = (from.y + to.y) / 2;
  return {x: x + (MAP.width / 2 - x) * pull, y: y + (MAP.height / 2 - 8 - y) * pull};
}
/** A place on that line: 0 is the start and 1 is the end. */
export function linkPoint(from: Point, to: Point, part: number): Point {
  const bend = linkBend(from, to), at = (axis: 'x' | 'y') => (1 - part) ** 2 * from[axis] + 2 * (1 - part) * part * bend[axis] + part ** 2 * to[axis];
  return {x: at('x'), y: at('y')};
}
export function linkPath(from: Point, to: Point): string {
  const bend = linkBend(from, to);
  return `M${from.x.toFixed(1)} ${from.y.toFixed(1)}Q${bend.x.toFixed(1)} ${bend.y.toFixed(1)} ${to.x.toFixed(1)} ${to.y.toFixed(1)}`;
}
export const linkWidth = (count: number) => Math.min(6, 1.5 + Math.log2(Math.max(count, 1)));
const FRESH_MS = 60_000;
export const isFresh = (at: string, now = Date.now()) => now - Date.parse(at) < FRESH_MS;

export const amount = (count: number, one: string, many = `${one}s`) => `${count} ${count === 1 ? one : many}`;
/** One line of numbers about the last day. Nothing to count gives no line. */
export function dayLine(pairs: TeamPair[], completed: number): string | null {
  const messages = pairs.reduce((sum, pair) => sum + pair.count, 0);
  const parts = [messages ? `${amount(messages, 'message')} between agents` : '', completed ? `${amount(completed, 'handoff')} done` : ''].filter(Boolean);
  return parts.length ? `Last 24 hours: ${parts.join(' · ')}` : null;
}
