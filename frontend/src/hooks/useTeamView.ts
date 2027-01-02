import {useEffect, useMemo, useRef, useState} from 'react';
import {groupChoice, groupSections, messageInView, messagesOutside, momentInView, toggleGroup} from '../agentGroups';
import {api, type MessageRow, type TeamSnapshot} from '../api';
import type {Moment} from '../teamMoments';
import type {TeamPair, TeamRow} from '../teamPresentation';
import {useRememberedList} from './useGroupMemory';

/** As many messages as Nexus sends for the whole team. */
const LIST = 8;

/** What the start page shows between the agents: all of them, as if groups did not exist, or the groups that the person chose. */
export function useTeamView(rows: TeamRow[], pairs: TeamPair[], team: TeamSnapshot | null, {playing, said}: {playing: Moment[]; said: Moment | null}) {
  const sections = useMemo(() => groupSections(rows, row => row.group), [rows]);
  const [view, setView] = useRememberedList('home-view'), [chosen, setChosen] = useRememberedList('home-groups');
  const grouped = sections.length > 0 && view[0] === 'groups', choice = groupChoice(chosen, sections);
  // A group that went away leaves the choice. It does not come back with a new group of the same name.
  const gone = rows.length > 0 && choice.length !== chosen.length;
  useEffect(() => {if (gone) setChosen(choice);}, [gone]);

  const shown = grouped ? sections.filter(section => !choice.length || choice.includes(section.key)) : [], members = new Set(shown.flatMap(section => section.agents.map(row => row.id)));
  const inside = (id: string) => members.has(id), inView = grouped ? pairs.filter(pair => inside(pair.a) && inside(pair.b)) : pairs;
  const known = (team?.exchanges ?? []).filter(message => !grouped || messageInView(message, inside));
  const earlier = useEarlier(grouped && known.length < LIST ? inView : [], known.length, team);
  const exchanges = grouped ? [...new Map([...earlier.filter(message => messageInView(message, inside)), ...known].map(message => [message.message_id, message])).values()]
    .sort((a, b) => b.created_at.localeCompare(a.created_at)).slice(0, LIST) : known;

  // A sign that is on its way belongs to the picture that it started in. The next picture starts without it.
  const key = grouped ? `groups ${choice.join('\n')}` : 'all', last = useRef(key), old = useRef<ReadonlySet<Moment>>(new Set());
  if (last.current !== key) {last.current = key; old.current = new Set(playing);}
  const everybody = new Set(rows.map(row => row.id)), shows = (moment: Moment) => !grouped || momentInView(moment, inside);
  return {
    shows, sections, grouped, choice, key, exchanges, pairs: inView, rows: grouped ? rows.filter(row => inside(row.id)) : rows,
    groups: grouped ? shown.map(section => ({name: section.name, ids: section.agents.map(row => row.id).sort()})) : undefined,
    playing: playing.filter(moment => !old.current.has(moment) && shows(moment)), said: said && shows(said) ? said : null,
    outside: grouped ? messagesOutside(team?.links ?? [], inside, id => everybody.has(id)) : 0,
    show: (next: 'all' | 'groups') => setView(next === 'all' ? [] : [next]),
    toggle: (key: string) => setChosen(toggleGroup(choice, key, sections)), clear: () => setChosen([]),
  };
}

/** Nexus sends the newest messages of the whole team. The ones of a quiet group are older, so this asks for them.
 * The newest messages of some agents are between the pairs that talked last. */
function useEarlier(pairs: TeamPair[], known: number, team: TeamSnapshot | null): MessageRow[] {
  const [found, setFound] = useState<MessageRow[]>([]), total = pairs.reduce((sum, pair) => sum + pair.count, 0);
  const latest = total > known ? [...pairs].sort((a, b) => b.lastAt.localeCompare(a.lastAt)).slice(0, LIST) : [];
  const wanted = JSON.stringify(latest.map(pair => [pair.a, pair.b, pair.lastAt]));
  // After a problem, the next reading of the team asks again.
  const turn = useRef({team, count: 0, lost: false});
  if (turn.current.team !== team) turn.current = {team, count: turn.current.count + (turn.current.lost ? 1 : 0), lost: false};
  useEffect(() => {
    if (!latest.length || !team) return setFound([]);
    const stop = new AbortController(), since = new Date(Date.parse(team.generated_at) - team.window_hours * 3_600_000).toISOString();
    void Promise.allSettled(latest.map(pair => api.messages({agent: pair.a, peer: pair.b, page_size: String(LIST), since}, stop.signal))).then(answers => {
      if (stop.signal.aborted) return;
      const lost = turn.current.lost = answers.some(answer => answer.status === 'rejected'), items = answers.flatMap(answer => answer.status === 'fulfilled' ? answer.value.items : []);
      setFound(before => lost ? [...new Map([...before, ...items].map(message => [message.message_id, message])).values()] : items);
    });
    return () => stop.abort();
  }, [wanted, turn.current.count]);
  return found;
}
