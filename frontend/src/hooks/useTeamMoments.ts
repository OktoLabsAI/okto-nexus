import {useCallback, useEffect, useLayoutEffect, useRef, useState, type MutableRefObject} from 'react';
import type {TeamSnapshot} from '../api';
import {agentChanges, teamChanges, type Changes, type Mark, type Moment} from '../teamMoments';
import type {TeamRow} from '../teamPresentation';

export const FLIGHT_MS = 1100;
/** One sign after the other, so that the eye can follow a question and its answer. */
const GAP_MS = 900, LANDING_MS = 800, WORDS_MS = 5000, MARK_MS = 3500, BACKLOG_MS = 5000;

/** The person can ask the system for less movement. */
export const still = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;

/** Plays each change of the team once. The first reading is the start, so it plays nothing. `shows`: what the map has in view now. The others do
 * not wait in the line with these, so they neither delay one nor end its words. */
export function useTeamMoments(team: TeamSnapshot | null, rows: TeamRow[] | null, shows?: MutableRefObject<(moment: Moment) => boolean>) {
  const [playing, setPlaying] = useState<Moment[]>([]), [said, setSaid] = useState<Moment | null>(null);
  const [marks, setMarks] = useState<Record<string, {as: Mark}>>({});
  const timers = useRef(new Set<number>()), free = useRef(0), lastTeam = useRef<TeamSnapshot | null>(null), lastRows = useRef<TeamRow[] | null>(null);
  useEffect(() => {const running = timers.current; return () => {running.forEach(timer => window.clearTimeout(timer)); running.clear();};}, []);

  const play = useCallback(({moments, marks: changed}: Changes) => {
    const later = (run: () => void, delay: number) => {
      const timer = window.setTimeout(() => {timers.current.delete(timer); run();}, delay);
      timers.current.add(timer);
    };
    if (Object.keys(changed).length) {
      const added = Object.fromEntries(Object.entries(changed).map(([key, as]) => [key, {as}]));
      setMarks(value => ({...value, ...added}));
      later(() => setMarks(value => Object.fromEntries(Object.entries(value).filter(([key, mark]) => added[key] !== mark))), MARK_MS);
    }
    const now = performance.now();
    for (const moment of moments) {
      if (shows && !shows.current(moment)) continue;
      // An agent that connects usually does something next. That is the news, so this one does not make it wait.
      const small = moment.kind === 'ready', delay = small ? 0 : Math.max(0, free.current - now);
      if (delay > BACKLOG_MS) break;
      if (!small) free.current = now + delay + GAP_MS;
      later(() => {setPlaying(value => [...value, moment]); setSaid(value => small ? value ?? moment : moment);}, delay);
      later(() => setPlaying(value => value.filter(item => item !== moment)), delay + FLIGHT_MS + LANDING_MS);
      later(() => setSaid(value => value === moment ? null : value), delay + WORDS_MS);
    }
  }, []);

  // Nobody looks at a hidden page. Its news waits until the person returns.
  // The marks come before the browser paints, so a new row is never still first.
  useLayoutEffect(() => {
    if (!team || (document.hidden && lastTeam.current)) return;
    const before = lastTeam.current;
    lastTeam.current = team;
    if (before) play(teamChanges(before, team));
  }, [team, play]);
  useLayoutEffect(() => {
    if (!rows || (document.hidden && lastRows.current)) return;
    const before = lastRows.current;
    lastRows.current = rows;
    if (before) play(agentChanges(before, rows));
  }, [rows, play]);
  return {playing, said, marks};
}

/** Rows of a list glide to their new place, and a new row comes in from above. Each row needs `data-row`, and `data-mark` tells what is new. */
export function useGlidingRows<T extends HTMLElement>() {
  const list = useRef<T>(null), last = useRef(new Map<string, {top: number; mark?: string}>());
  useLayoutEffect(() => {
    const now = new Map<string, {top: number; mark?: string}>(), parent = list.current, easing = 'cubic-bezier(.2, .7, .3, 1)';
    for (const row of parent ? Array.from(parent.children) as HTMLElement[] : []) {
      const {row: key = '', mark} = row.dataset, top = row.offsetTop - parent!.offsetTop, before = last.current.get(key);
      now.set(key, {top, mark});
      if (still()) continue;
      if (mark === 'new' && before?.mark !== 'new') row.animate([{opacity: 0, transform: 'translateY(-14px)'}, {opacity: 1, transform: 'none'}], {duration: 420, easing});
      else if (before && before.top !== top) row.animate([{transform: `translateY(${before.top - top}px)`}, {transform: 'none'}], {duration: 420, easing});
    }
    last.current = now;
  });
  return list;
}
