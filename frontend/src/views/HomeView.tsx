import {useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode} from 'react';
import {ArrowRight, Bell, Check, SquareTerminal, X} from 'lucide-react';
import {identities, type AgentIdentity} from '../agentIdentity';
import {api, type AgentRow, type MessageRow, type TeamSnapshot} from '../api';
import {agentConsoleApi, type ConsoleAgent} from '../agentConsoleApi';
import {messageContent, workState} from '../chatPresentation';
import {AgentAvatar, HarnessTag} from '../components/AgentAvatar';
import {TeamMap} from '../components/TeamMap';
import {agentColor} from '../graph/agentColor';
import {useGlidingRows, useTeamMoments} from '../hooks/useTeamMoments';
import {agentRow, type Mark} from '../teamMoments';
import {amount, dayLine, elapsed, teamPairs, teamRows, type TeamRow, type TeamTask, type TeamWork} from '../teamPresentation';
import './HomeView.css';

const AGENTS_MS = 3000, TEAM_MS = 15_000;
/** A row that can move, and that shows in a color that it changed. */
const changing = (key: string, mark: {as: Mark} | undefined, agent: AgentIdentity) =>
  ({'data-row': key, 'data-mark': mark?.as, style: {'--agent': agentColor(agent.id, agent.color)} as CSSProperties, mark: `home-row ${mark ? `home-mark home-mark-${mark.as}` : ''}`});
type Changing = ReturnType<typeof changing>;

/** The agents as a team: what each one does now, who talks with whom and which work moves. */
export function HomeView({liveTick, waiting, onChat, onTerminal, onAttention, onHandoffs}: {
  liveTick: number; waiting: number; onChat: (agentId: string) => void; onTerminal: (agentId: string) => void; onAttention: () => void; onHandoffs: () => void;
}) {
  const [people, setPeople] = useState<{consoles: ConsoleAgent[]; agents: AgentRow[]} | null>(null);
  const [team, setTeam] = useState<TeamSnapshot | null>(null);
  const [error, setError] = useState<string | null>(null);
  const asked = useRef(0), askedTeam = useRef(0), shownTeam = useRef(0), open = useRef(true);
  useEffect(() => {open.current = true; return () => {open.current = false;};}, []);
  const loadPeople = useCallback(() => {
    const turn = ++asked.current;
    return Promise.all([agentConsoleApi.list(), api.agents()]).then(([list, agents]) => {
      if (open.current && turn === asked.current) {setPeople({consoles: list.items, agents: agents.items}); setError(null);}
    }).catch(reason => {if (open.current && turn === asked.current) setError((reason as Error).message);});
  }, []);
  const loadTeam = useCallback(() => {
    const turn = ++askedTeam.current;
    // An answer that comes late must not take the page back.
    return api.team().then(value => {if (open.current && turn > shownTeam.current) {shownTeam.current = turn; setTeam(value);}})
      .catch(reason => {if (open.current) setError((reason as Error).message);});
  }, []);
  useEffect(() => {
    void loadPeople(); void loadTeam();
    const visible = (run: () => void) => () => {if (!document.hidden) run();};
    const timers = [window.setInterval(visible(loadPeople), AGENTS_MS), window.setInterval(visible(loadTeam), TEAM_MS)];
    const back = visible(() => {void loadPeople(); void loadTeam();});
    document.addEventListener('visibilitychange', back);
    return () => {timers.forEach(timer => window.clearInterval(timer)); document.removeEventListener('visibilitychange', back);};
  }, [loadPeople, loadTeam]);
  // Events come in groups. One read follows each group.
  useEffect(() => {
    if (!liveTick) return;
    const timer = window.setTimeout(() => {void loadPeople(); void loadTeam();}, 400);
    return () => window.clearTimeout(timer);
  }, [liveTick, loadPeople, loadTeam]);

  const present = useMemo(() => people && teamRows(people.consoles, people.agents), [people]);
  const {playing, said, marks} = useTeamMoments(team, present), nowList = useGlidingRows<HTMLUListElement>(), workList = useGlidingRows<HTMLUListElement>(), talkList = useGlidingRows<HTMLUListElement>();
  const rows = present ?? [], ids = new Set(rows.map(row => row.id));
  const known = identities(people?.agents ?? [], people?.consoles ?? []);
  const who = (id: string) => id === 'operator' ? {...known(id), name: 'you'} : known(id);
  const pairs = teamPairs(team?.links ?? [], id => ids.has(id)), numbers = team && dayLine(pairs, team.work.completed);
  return <div className="h-full overflow-y-auto p-4 md:p-6" data-testid="home-view">
    <header className="mb-5 flex flex-wrap items-baseline gap-x-4 gap-y-1"><h1 className="mr-auto font-display text-lg font-semibold">Home</h1>
      {numbers && <p className={`home-numbers text-sm text-surface-500 ${marks.numbers ? 'home-numbers-new' : ''}`}>{numbers}</p>}</header>
    {error && <p role="alert" className="mb-4 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-800 dark:bg-red-900/30 dark:text-red-200">{error}
      <button className="btn btn-secondary ml-3" onClick={() => {void loadPeople(); void loadTeam();}}>Try again</button></p>}
    {!people || !team ? !error && <p className="text-sm text-surface-500">Loading…</p> : <div className="grid items-start gap-5 lg:grid-cols-2">
      <div className="min-w-0 space-y-5">
      <Section title="Now"><ul ref={nowList} className="divide-y divide-surface-200 dark:divide-surface-700">{rows.map(row =>
        <Now key={row.id} row={row} change={changing(row.id, marks[agentRow(row.id)], row.identity)} who={who} onChat={onChat} onTerminal={onTerminal}/>)}</ul></Section>
      <Section title="Handoffs" action={<button className="text-xs font-medium text-accent-700 hover:underline dark:text-accent-300" onClick={onHandoffs}>See all</button>}>
        {waiting > 0 && <p className="flex items-center gap-3 border-b border-surface-200 px-4 py-3 text-sm dark:border-surface-700"><Bell size={16} className="shrink-0 text-amber-600 dark:text-amber-400" aria-hidden="true"/>
          <span className="mr-auto">{amount(waiting, 'item needs', 'items need')} your attention.</span><button className="btn btn-secondary" onClick={onAttention}>Review</button></p>}
        {team.work.active.length + team.work.ended.length === 0
          ? <p className="px-4 py-3 text-sm text-surface-500">Work that one agent gives to another appears here, with its state.</p>
          : <ul ref={workList} className="divide-y divide-surface-200 dark:divide-surface-700" data-testid="team-work">{[...team.work.active, ...team.work.ended].map(work => <Work key={work.handoff_id} work={work} change={changing(work.handoff_id, marks[work.handoff_id], who(work.from))} who={who} onChat={onChat}/>)}</ul>}
        {team.work.active_total > team.work.active.length && <p className="border-t border-surface-200 px-4 py-2 text-xs text-surface-500 dark:border-surface-700">{team.work.active_total - team.work.active.length} more in progress.</p>}
      </Section></div>
      <Section title="Between agents"><div className="p-3"><TeamMap rows={rows} pairs={pairs} who={who} onOpen={onChat} playing={playing} said={said}/></div>
        {team.exchanges.length > 0 && <ul ref={talkList} className="divide-y divide-surface-200 border-t border-surface-200 dark:divide-surface-700 dark:border-surface-700" data-testid="team-exchanges">
          {team.exchanges.map(message => <Exchange key={message.message_id} message={message} change={changing(message.message_id, marks[message.message_id], who(message.from_agent_id))} who={who} onChat={onChat}/>)}</ul>}</Section></div>}
  </div>;
}

const Section = ({title, action, children}: {title: string; action?: ReactNode; children: ReactNode}) =>
  <section className="panel min-w-0 overflow-hidden" aria-label={title}><h2 className="flex items-center border-b border-surface-200 px-4 py-2.5 text-sm font-semibold dark:border-surface-700"><span className="mr-auto">{title}</span>{action}</h2>{children}</section>;

const DOTS: Record<TeamRow['doing'], string> = {asks: 'bg-amber-500', working: 'bg-emerald-500', ready: 'bg-surface-400', away: 'bg-transparent ring-1 ring-inset ring-surface-400'};

function Now({row, change: {mark, ...change}, who, onChat, onTerminal}: {row: TeamRow; change: Changing; who: (id: string) => AgentIdentity; onChat: (id: string) => void; onTerminal: (id: string) => void}) {
  const busy = row.doing === 'working' || row.doing === 'asks', own = row.tasks.filter(task => !task.separate), separate = row.tasks.filter(task => task.separate);
  const time = busy ? elapsed(row.since) : '';
  return <li {...change} className={`flex items-start gap-3 px-4 py-3 ${mark}`} data-testid={`now-${row.id}`} data-doing={row.doing}>
    <AgentAvatar agent={row.identity} size={40} working={row.doing === 'working'} className={row.doing === 'away' ? 'opacity-60' : ''}/>
    <button type="button" className="min-w-0 flex-1 text-left" onClick={() => onChat(row.id)} title={`Open the conversation with ${row.identity.name}`}>
      <span className="flex min-w-0 items-center gap-2"><span className="truncate text-sm font-semibold">{row.identity.name}</span><HarnessTag identity={row.identity}/></span>
      {(!busy || row.doing === 'asks' || (!own[0]?.text && separate.length === 0)) && <State row={row} time={row.doing === 'asks' ? time : ''}/>}
      {own.map((task, index) => task.text && <Task key={index} task={task} who={who} time={row.doing === 'asks' ? '' : time}/>)}
      {separate.map((task, index) => <Task key={`s${index}`} task={task} who={who} time={elapsed(task.since)}/>)}</button>
    {row.doing === 'asks' && <button type="button" className="btn btn-primary shrink-0" onClick={() => onTerminal(row.id)}><SquareTerminal size={15}/>Answer</button>}
  </li>;
}

const State = ({row, time}: {row: TeamRow; time: string}) => <span className={`flex items-center gap-1.5 text-xs ${row.doing === 'asks' ? 'font-medium text-amber-700 dark:text-amber-400' : 'text-surface-500'}`}>
  <span className={`h-2 w-2 shrink-0 rounded-full ${DOTS[row.doing]}`}/>{[row.text, time].filter(Boolean).join(' · ')}</span>;

function Task({task, who, time}: {task: TeamTask; who: (id: string) => AgentIdentity; time: string}) {
  const from = who(task.from);
  return <span className="mt-0.5 block text-sm"><span className="line-clamp-2 break-words">{task.text ?? 'A separate task'}</span>
    <span className="flex flex-wrap items-center gap-1 text-xs text-surface-500">{task.from === 'operator' ? 'For you' : <>For <AgentAvatar agent={from} size={16}/>{from.name}</>}
      {task.separate && <span>· separate session</span>}{time && <span>· {time}</span>}</span></span>;
}

/** Two faces, so the direction is clear without reading. */
function Route({from, to, who}: {from: string; to: string[]; who: (id: string) => AgentIdentity}) {
  const names = to.map(id => who(id).name);
  return <span className="flex min-w-0 items-center gap-1 text-xs text-surface-500">{from !== 'operator' && <AgentAvatar agent={who(from)} size={18}/>}<span className="truncate">{who(from).name}</span>
    <ArrowRight size={12} className="shrink-0" aria-label="to"/>{to.slice(0, 3).map(id => id !== 'operator' && <AgentAvatar key={id} agent={who(id)} size={18}/>)}
    <span className="truncate" title={names.join(', ')}>{names.length > 2 ? `${names.length} agents` : names.length ? names.join(', ') : 'any agent'}</span></span>;
}

function Exchange({message, change: {mark, ...change}, who, onChat}: {message: MessageRow; change: Changing; who: (id: string) => AgentIdentity; onChat: (id: string) => void}) {
  const {text, state} = messageContent(message);
  return <li {...change} className={mark}><button type="button" className="block w-full px-4 py-2 text-left hover:bg-surface-50 dark:hover:bg-surface-700/50" onClick={() => onChat(message.from_agent_id)}>
    <span className="flex items-center gap-2"><Route from={message.from_agent_id} to={message.deliveries.map(item => item.recipient_agent_id)} who={who}/>
      <span className="ml-auto shrink-0 text-xs text-surface-500">{elapsed(message.created_at)}</span></span>
    <span className="line-clamp-1 break-all text-sm">{text}</span>{state && <span className="text-xs text-surface-500">Handoff · {state}</span>}</button></li>;
}

function Work({work, change: {mark, ...change}, who, onChat}: {work: TeamWork; change: Changing; who: (id: string) => AgentIdentity; onChat: (id: string) => void}) {
  const partner = work.to && work.to !== 'operator' ? work.to : work.from !== 'operator' ? work.from : null;
  const done = work.status === 'COMPLETED', ended = done || ['REJECTED', 'CANCELLED', 'EXPIRED'].includes(work.status);
  const label = !ended && work.to === 'operator' ? 'Waits for you' : work.status === 'OPEN' && !work.to ? 'Waits for an agent' : workState(work.status);
  const words = <><span className={`line-clamp-1 break-all text-sm ${ended ? 'text-surface-500' : 'font-medium'}`}>{work.text.split('\n').find(line => line.trim()) ?? 'Work without a description'}</span>
    <Route from={work.from} to={work.to ? [work.to] : []} who={who}/></>;
  return <li {...change} className={`flex items-center gap-3 px-4 py-2.5 ${mark}`}>
    {partner ? <button type="button" className="min-w-0 flex-1 text-left" onClick={() => onChat(partner)} title={`Open the conversation with ${who(partner).name}`}>{words}</button> : <div className="min-w-0 flex-1">{words}</div>}
    <span className="flex shrink-0 items-center gap-1.5 text-xs text-surface-500">{ended ? done ? <Check size={14} className="home-state-icon text-emerald-600 dark:text-emerald-400" aria-hidden="true"/> : <X size={14} aria-hidden="true"/>
      : <span className={`h-2 w-2 rounded-full ${label === 'Waits for you' ? 'bg-amber-500' : work.status === 'OPEN' ? 'bg-surface-400' : 'bg-emerald-500'}`}/>}
      {label}<span className="w-14 text-right">{elapsed(ended ? work.updated_at : work.created_at)}</span></span></li>;
}
