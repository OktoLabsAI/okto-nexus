import {useLayoutEffect, useRef, useState} from 'react';
import {Check, ClipboardList, MessageSquare, X} from 'lucide-react';
import type {AgentIdentity} from '../agentIdentity';
import {agentColor, textColorFor} from '../graph/agentColor';
import {FLIGHT_MS, still} from '../hooks/useTeamMoments';
import {momentRoute, momentWords, type Moment} from '../teamMoments';
import {amount, elapsed, isFresh, linkPath, linkPoint, linkWidth, MAP, mapAgents, ringPlace, type TeamPair, type TeamRow} from '../teamPresentation';
import {AgentAvatar} from './AgentAvatar';
import './TeamMap.css';

type Point = {x: number; y: number};
const SIGNS = {message: MessageSquare, handoff: ClipboardList, done: Check, stopped: X};
const COLORS: Partial<Record<Moment['kind'], string>> = {done: '#059669', stopped: '#64748b', asks: '#d97706'};

/** One thing that happened: a sign goes along the line, and the agent that it reaches shows a ring. */
function Sign({moment, start, end, color}: {moment: Moment; start: Point | null; end: Point | null; color: string}) {
  const flight = useRef<HTMLDivElement>(null), first = useRef({start, end}), at = end ?? start!;
  const Icon = moment.kind in SIGNS ? SIGNS[moment.kind as keyof typeof SIGNS] : null, share = ({x, y}: Point) => ({left: `${x / MAP.width * 100}%`, top: `${y / MAP.height * 100}%`});
  useLayoutEffect(() => {
    const {start: from, end: to} = first.current;
    if (!from || !to || !flight.current) return;
    // The element is as large as the map, so a percentage is a place on the map.
    const steps = Array.from({length: 17}, (_, index) => linkPoint(from, to, .08 + .84 * index / 16));
    const run = flight.current.animate(steps.map(({x, y}) => ({transform: `translate(${x / MAP.width * 100}%, ${y / MAP.height * 100}%)`})),
      {duration: FLIGHT_MS, easing: 'cubic-bezier(.45, 0, .35, 1)', fill: 'both'});
    return () => run.cancel();
  }, []);
  const travels = !!start && !!end;
  return <div className="pointer-events-none absolute inset-0" aria-hidden="true" data-testid="team-moment" data-kind={moment.kind}>
    <span className="team-ring" style={{...share(at), borderColor: color, animationDelay: travels ? `${FLIGHT_MS * .85}ms` : '0ms'}}/>
    {Icon && <div ref={flight} className="absolute inset-0"><span className="absolute" style={travels ? undefined : share(at)}>
      <span className="team-sign" style={{background: color, color: COLORS[moment.kind] ? '#fff' : textColorFor(color), animationDuration: `${FLIGHT_MS + 250}ms`}}><Icon size={14} strokeWidth={2.4}/>{moment.count > 1 && moment.count}</span></span></div>}
  </div>;
}

/** Faces around a ring. A wider line means more messages, and a line that moves has one of the last minute. */
export function TeamMap({rows, pairs, who, onOpen, playing = [], said = null}: {
  rows: TeamRow[]; pairs: TeamPair[]; who: (id: string) => AgentIdentity; onOpen: (agentId: string) => void; playing?: Moment[]; said?: Moment | null;
}) {
  const [chosen, setChosen] = useState<TeamPair | null>(null);
  // The ring keeps its order while the states change.
  const ids = mapAgents(rows.map(row => row.id).sort(), pairs), place = (id: string) => ringPlace(ids.indexOf(id), ids.length);
  const busy = (pair: TeamPair) => playing.some(({from, to}) => (from === pair.a && to === pair.b) || (from === pair.b && to === pair.a));
  // The first drawing shows the map as it is. A line that comes later draws itself.
  const keyOf = (pair: TeamPair) => `${pair.a} ${pair.b}`, old = useRef(new Set(pairs.map(keyOf)));
  // An element that moves in the page starts its animations again, so the lines keep one order.
  const shown = pairs.filter(pair => ids.includes(pair.a) && ids.includes(pair.b)).sort((a, b) => keyOf(a).localeCompare(keyOf(b)));
  const active = chosen && shown.find(pair => pair.a === chosen.a && pair.b === chosen.b);
  const words = (pair: TeamPair) => `${who(pair.a).name} and ${who(pair.b).name}: ${amount(pair.count, 'message')}, last ${elapsed(pair.lastAt)}${isFresh(pair.lastAt) ? '' : ' ago'}`;
  return <div data-testid="team-map">
    <div className="relative mx-auto w-full max-w-lg" style={{aspectRatio: `${MAP.width} / ${MAP.height}`}} onPointerLeave={() => setChosen(null)}>
      <svg viewBox={`0 0 ${MAP.width} ${MAP.height}`} className="absolute inset-0 h-full w-full" role="group" aria-label="Messages between agents">
        {shown.map(pair => {
          const other = pair.lastFrom === pair.a ? pair.b : pair.a, path = linkPath(place(pair.lastFrom), place(other)), on = pair === active;
          return <g key={`${pair.a} ${pair.b}`} className={`team-link ${on ? 'team-link-on' : ''} ${busy(pair) ? 'team-link-busy' : ''} ${old.current.has(keyOf(pair)) ? '' : 'team-link-new'}`}>
            <path d={path} fill="none" strokeLinecap="round" pathLength={1} style={{strokeWidth: linkWidth(pair.count)}} className="team-link-line"/>
            {isFresh(pair.lastAt) && <path d={path} fill="none" strokeLinecap="round" strokeWidth={Math.max(2, linkWidth(pair.count) - 1)} className="team-link-signal"/>}
            <path d={path} fill="none" strokeWidth={18} stroke="transparent" tabIndex={0} role="img" aria-label={words(pair)} className="team-link-target"
              onPointerEnter={() => setChosen(pair)} onFocus={() => setChosen(pair)} onBlur={() => setChosen(null)}/></g>;
        })}</svg>
      {ids.map(id => {
        const {x, y} = place(id), row = rows.find(item => item.id === id)!, quiet = active && active.a !== id && active.b !== id;
        return <button key={id} type="button" onClick={() => onOpen(id)} title={`Open the conversation with ${row.identity.name}`}
          className={`team-map-agent ${quiet ? 'opacity-40' : ''}`} style={{left: `${x / MAP.width * 100}%`, top: `${y / MAP.height * 100}%`}}>
          <AgentAvatar agent={row.identity} size={40} badge working={row.doing === 'working'}/>
          <span className="mt-0.5 block max-w-[6.5rem] truncate rounded bg-white/80 px-1 text-xs font-medium dark:bg-surface-800/80">{row.identity.name}</span></button>;
      })}
      {!still() && playing.map(moment => {
        const {start, end} = momentRoute(moment), on = (id: string | null) => id !== null && ids.includes(id) ? place(id) : null;
        // The agent that acts gives its color. For a change of one agent, that is the agent itself.
        const actor = who((moment.from !== 'operator' && moment.kind !== 'taken' && moment.from) || moment.to || ''), color = COLORS[moment.kind] ?? agentColor(actor.id, actor.color);
        return (on(start) || on(end)) && <Sign key={moment.key} moment={moment} start={on(start)} end={on(end)} color={color}/>;
      })}
    </div>
    <p className="min-h-5 text-center text-xs text-surface-500" aria-live="polite">{active ? words(active)
      : said ? <span key={said.key} className="team-said" data-testid="team-said">{momentWords(said, id => who(id).name)}</span> : shown.length ? 'A wider line means more messages in the last 24 hours.' : 'No messages between agents in the last 24 hours.'}</p>
  </div>;
}
