import {useId, type ReactNode} from 'react';
import {BookOpen, Bug, CodeXml, Database, FlaskConical, Lightbulb, ListChecks, Palette, Plug, Rocket, ScanSearch, ShieldCheck, SquareTerminal, type LucideIcon} from 'lucide-react';
import './AgentAvatar.css';
import type {AgentRow} from '../api';
import {agentIdentity, harnessText, type AgentHarness, type AgentIdentity} from '../agentIdentity';
import {drawing, FACES} from '../agentLook';
import {agentColor, shade, textColorFor} from '../graph/agentColor';
import {HARNESSES} from '../harnessIdentity';

const SYMBOL_ICONS: Record<string, LucideIcon> = {code: CodeXml, terminal: SquareTerminal, bug: Bug, review: ScanSearch, test: FlaskConical, security: ShieldCheck,
  data: Database, docs: BookOpen, design: Palette, idea: Lightbulb, launch: Rocket, plan: ListChecks};
const CENTER = 24, HEAD = 15, REACH = 20.4;
const around = (angle: number, distance: number) => {
  const turn = angle * Math.PI / 180;
  return [CENTER + distance * Math.cos(turn), CENTER + distance * Math.sin(turn)].map(value => value.toFixed(2));
};

/** The hub of the Nexus mark with a face. It is decoration, because the name is always next to it. */
export function AgentAvatar({agent, size = 36, badge, live, working, className = ''}: {
  agent: {id: string; color?: string | null; avatar?: string | null; harness?: AgentHarness}; size?: number;
  /** Shows the harness on the avatar. Use it where no text names the harness. */
  badge?: boolean; live?: boolean; working?: boolean; className?: string;
}) {
  const gradient = `avatar${useId().replace(/:/g, '')}`;
  const color = agentColor(agent.id, agent.color), ink = textColorFor(color), light = shade(color, .55), picture = drawing(agent.id, agent.avatar);
  const Symbol = picture.kind === 'symbol' ? SYMBOL_ICONS[picture.id] : null, harness = agent.harness;
  return <span className={`agent-avatar ${working ? 'agent-avatar-working' : ''} ${className}`} style={{width: size, height: size}} data-avatar={`${picture.kind}:${picture.id}`} data-color={color}>
    <svg width={size} height={size} viewBox="0 0 48 48" aria-hidden="true">
      <defs><linearGradient id={gradient} x1="0" y1="0" x2="1" y2="1">
        <stop offset="0" stopColor={shade(color, .2)}/><stop offset="1" stopColor={shade(color, -.12)}/></linearGradient></defs>
      <g fill="none" stroke={color} style={{color}} strokeWidth="2.2" strokeLinecap="round">{picture.antennas.map((angle, index) => {
        const [x1, y1] = around(angle, HEAD - 1), [x2, y2] = around(angle, REACH - 2.6), [cx, cy] = around(angle, REACH);
        return <g key={angle}><path d={`M${x1} ${y1}L${x2} ${y2}`}/><circle cx={cx} cy={cy} r="2.6" className="agent-avatar-antenna" style={{animationDelay: `${index * .2}s`}}/></g>;
      })}</g>
      <circle cx={CENTER} cy={CENTER} r={HEAD} fill={`url(#${gradient})`}/>
      {Symbol ? <Symbol x={15} y={15} width={18} height={18} color={ink} strokeWidth={2.4}/>
        : <g transform="translate(0 .9)">{FACES[picture.id].shapes.map((shape, index) => {
          if (shape.kind === 'dot') return <circle key={index} cx={shape.x} cy={shape.y} r={shape.r} fill={shape.light ? light : ink}/>;
          if (shape.kind === 'fill') return <path key={index} d={shape.d} fill={ink}/>;
          return <path key={index} d={shape.d} fill="none" stroke={ink} strokeWidth={shape.width} strokeLinecap={shape.square ? 'square' : 'round'} strokeLinejoin="round"/>;
        })}</g>}
    </svg>
    {badge && harness?.label && <span title={harness.label} className="agent-avatar-badge" style={{width: size * .4, height: size * .4}}><HarnessIcon harness={harness} size={size * .27}/></span>}
    {live && <span className="agent-avatar-live"/>}
  </span>;
}

/** The mark of the harness, in its own color. An unknown one gets a plug. */
export function HarnessIcon({harness, size = 14}: {harness: AgentHarness; size?: number}) {
  const mark = harness.id ? HARNESSES[harness.id] : null;
  if (!mark) return <Plug width={size} height={size} aria-hidden="true" className="shrink-0"/>;
  return <svg width={size} height={size} viewBox={mark.viewBox} aria-hidden="true" className="shrink-0" fill={mark.color ?? 'currentColor'} fillRule="evenodd" data-harness={harness.id}>
    <path d={mark.path}/></svg>;
}

/** The icon and the name of the harness, for the line under or after an agent's name. */
export function HarnessTag({identity, always, children}: {identity: Pick<AgentIdentity, 'name' | 'harness'>; always?: boolean; children?: ReactNode}) {
  const {harness} = identity, text = always ? harness.label : harnessText(identity);
  return <span className="inline-flex min-w-0 items-center gap-1 text-xs text-surface-500 dark:text-surface-400" title={harness.label ?? undefined}>
    {harness.label && <HarnessIcon harness={harness} size={13}/>}{text && <span className="shrink-0">{text}</span>}{harness.label && !text && <span className="sr-only">{harness.label}</span>}{children}</span>;
}

/** For lists that keep the id: the person has no face there. */
export function AgentFace({id, agents, size = 18}: {id: string; agents: AgentRow[]; size?: number}) {
  if (id === 'operator') return null;
  const agent = agents.find(item => item.agent_id === id);
  return <AgentAvatar agent={agent ? agentIdentity(agent) : {id}} size={size}/>;
}
