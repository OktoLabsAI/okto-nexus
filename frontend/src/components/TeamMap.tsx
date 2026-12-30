import {useState} from 'react';
import type {AgentIdentity} from '../agentIdentity';
import {amount, elapsed, isFresh, linkPath, linkWidth, MAP, mapAgents, ringPlace, type TeamPair, type TeamRow} from '../teamPresentation';
import {AgentAvatar} from './AgentAvatar';
import './TeamMap.css';

/** Faces around a ring. A wider line means more messages, and a line that moves has one of the last minute. */
export function TeamMap({rows, pairs, who, onOpen}: {
  rows: TeamRow[]; pairs: TeamPair[]; who: (id: string) => AgentIdentity; onOpen: (agentId: string) => void;
}) {
  const [chosen, setChosen] = useState<TeamPair | null>(null);
  // The ring keeps its order while the states change.
  const ids = mapAgents(rows.map(row => row.id).sort(), pairs), place = (id: string) => ringPlace(ids.indexOf(id), ids.length);
  const shown = pairs.filter(pair => ids.includes(pair.a) && ids.includes(pair.b));
  const active = chosen && shown.find(pair => pair.a === chosen.a && pair.b === chosen.b);
  const words = (pair: TeamPair) => `${who(pair.a).name} and ${who(pair.b).name}: ${amount(pair.count, 'message')}, last ${elapsed(pair.lastAt)}${isFresh(pair.lastAt) ? '' : ' ago'}`;
  return <div data-testid="team-map">
    <div className="relative mx-auto w-full max-w-lg" style={{aspectRatio: `${MAP.width} / ${MAP.height}`}} onPointerLeave={() => setChosen(null)}>
      <svg viewBox={`0 0 ${MAP.width} ${MAP.height}`} className="absolute inset-0 h-full w-full" role="group" aria-label="Messages between agents">
        {shown.map(pair => {
          const other = pair.lastFrom === pair.a ? pair.b : pair.a, path = linkPath(place(pair.lastFrom), place(other)), on = pair === active;
          return <g key={`${pair.a} ${pair.b}`} className={`team-link ${on ? 'team-link-on' : ''}`}>
            <path d={path} fill="none" strokeLinecap="round" strokeWidth={linkWidth(pair.count)} className="team-link-line"/>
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
    </div>
    <p className="min-h-5 text-center text-xs text-surface-500" aria-live="polite">{active ? words(active)
      : shown.length ? 'A wider line means more messages in the last 24 hours.' : 'No messages between agents in the last 24 hours.'}</p>
  </div>;
}
