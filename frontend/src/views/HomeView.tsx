import {useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode} from 'react';
import {ArrowRight, Bell, Check, MessageSquare, SquareTerminal, X} from 'lucide-react';
import {identities, type AgentIdentity} from '../agentIdentity';
import {api, type AgentRow, type MessageRow, type TeamSnapshot} from '../api';
import {agentConsoleApi, type ConsoleAgent} from '../agentConsoleApi';
import {messageContent, workState} from '../chatPresentation';
import {AgentAvatar, HarnessTag} from '../components/AgentAvatar';
import {FirstAgent} from '../components/FirstAgent';
import {TeamMap} from '../components/TeamMap';
import {GroupChips, TeamViewSwitch} from '../components/TeamViewChoice';
import {agentColor} from '../graph/agentColor';
import {useGlidingRows, useTeamMoments} from '../hooks/useTeamMoments';
import {useLatest} from '../hooks/useLatest';
import {useTeamView} from '../hooks/useTeamView';
import {agentRow, type Mark, type Moment} from '../teamMoments';
import {activeAgents, amount, dayLine, elapsed, MAP_AGENTS, teamPairs, teamRows, type TeamPair, type TeamRow, type TeamTask, type TeamWork} from '../teamPresentation';
import './HomeView.css';

const AGENTS_MS = 3000, TEAM_MS = 15_000;
/** A row that can move, and that shows in a color that it changed. */
const changing = (key: string, mark: {as: Mark} | undefined, agent: AgentIdentity) =>
  ({'data-row': key, 'data-mark': mark?.as, style: {'--agent': agentColor(agent.id, agent.color)} as CSSProperties, mark: `home-row ${mark ? `home-mark home-mark-${mark.as}` : ''}`});
type Changing = ReturnType<typeof changing>;

interface People {allowed: boolean; consoles: ConsoleAgent[]; agents: AgentRow[]}
/** The messages of the person and the only agent. `items` is `null` until they are known. */
interface Talk {items: MessageRow[] | null; error: string | null}
interface Actions {onCreate: () => void; onChat: (agentId: string) => void; onTerminal: (agentId: string) => void; onAttention: () => void; onHandoffs: () => void}

const readPeople = (): Promise<People> => Promise.all([agentConsoleApi.list(), api.agents()]).then(([{allowed, items}, agents]) => ({allowed, consoles: items, agents: agents.items}));
const readTeam = () => api.team();

export function HomeView({liveTick, ...page}: {liveTick: number; waiting: number} & Actions) {
  const people = useLatest(readPeople), team = useLatest(readTeam), active = activeAgents(people.value?.agents ?? []);
  const only = active.length === 1 ? active[0].agent_id : null;
  const talk = useLatest(useCallback(async () => ({only, items: only ? (await api.messages({agent: only, peer: 'operator', page_size: '6'})).items : []}), [only]));
  const loadPeople = people.load, loadTeam = team.load, loadTalk = talk.load;
  const loadAgents = useCallback(() => {loadPeople(); loadTalk();}, [loadPeople, loadTalk]), loadAll = useCallback(() => {loadAgents(); loadTeam();}, [loadAgents, loadTeam]);
  useEffect(() => {loadPeople(); loadTeam();}, [loadPeople, loadTeam]);
  useEffect(() => {loadTalk();}, [loadTalk]);
  useEffect(() => {
    const visible = (run: () => void) => () => {if (!document.hidden) run();}, back = visible(loadAll);
    const timers = [window.setInterval(visible(loadAgents), AGENTS_MS), window.setInterval(visible(loadTeam), TEAM_MS)];
    document.addEventListener('visibilitychange', back);
    return () => {timers.forEach(timer => window.clearInterval(timer)); document.removeEventListener('visibilitychange', back);};
  }, [loadAgents, loadTeam, loadAll]);
  // Events come in groups. One read follows each group.
  useEffect(() => {
    if (!liveTick) return;
    const timer = window.setTimeout(loadAll, 400);
    return () => window.clearTimeout(timer);
  }, [liveTick, loadAll]);
  return <HomePage {...page} people={people.value} team={team.value} error={people.error ?? team.error} talk={{items: talk.value?.only === only ? talk.value.items : null, error: talk.error}} onRetry={loadAll}/>;
}

/** What each agent does now, who talks with whom and which work moves. One agent talks only with the person. */
export function HomePage({people, team, talk, error, waiting, onRetry, onCreate, onChat, onTerminal, onAttention, onHandoffs}: {
  people: People | null; team: TeamSnapshot | null; talk: Talk; error: string | null; waiting: number; onRetry: () => void;
} & Actions) {
  const present = useMemo(() => people && teamRows(people.consoles, people.agents), [people]);
  const shows = useRef<(moment: Moment) => boolean>(() => true), {playing, said, marks} = useTeamMoments(team, present, shows), nowList = useGlidingRows<HTMLUListElement>(), workList = useGlidingRows<HTMLUListElement>(), talkList = useGlidingRows<HTMLUListElement>();
  const rows = present ?? [], ids = new Set(rows.map(row => row.id));
  const known = identities(people?.agents ?? [], people?.consoles ?? []);
  const who = (id: string) => id === 'operator' ? {...known(id), name: 'you'} : known(id);
  const only = rows.length === 1 ? rows[0] : null, work = team ? [...team.work.active, ...team.work.ended] : [];
  const pairs = teamPairs(team?.links ?? [], id => ids.has(id)), numbers = team && dayLine(pairs, team.work.completed);
  const view = useTeamView(rows, pairs, team, {playing, said});
  shows.current = view.shows;
  return <div className="h-full overflow-y-auto p-4 md:p-6" data-testid="home-view">
    <header className="mb-5 flex flex-wrap items-baseline gap-x-4 gap-y-1"><h1 className="mr-auto font-display text-lg font-semibold">Home</h1>
      {numbers && <p className={`home-numbers text-sm text-surface-500 ${marks.numbers ? 'home-numbers-new' : ''}`}>{numbers}</p>}</header>
    {error && <Problem className="mb-4" onRetry={onRetry}>{error}</Problem>}
    {!people || !team ? !error && <p className="text-sm text-surface-500">Loading…</p> : !rows.length
      ? <FirstAgent onCreate={people.allowed ? onCreate : undefined}>Home shows what each agent does now, which one waits for you, and the latest messages.</FirstAgent> : <div className="grid items-start gap-5 lg:grid-cols-2">
      <div className="min-w-0 space-y-5">
      <Section title="Now">
        {waiting > 0 && <p className="flex items-center gap-3 border-b border-surface-200 px-4 py-3 text-sm dark:border-surface-700"><Bell size={16} className="shrink-0 text-amber-600 dark:text-amber-400" aria-hidden="true"/>
          <span className="mr-auto">{rows.some(row => row.doing === 'asks') ? amount(waiting, 'other item needs', 'other items need') : amount(waiting, 'item needs', 'items need')} your attention.</span><button className="btn btn-secondary" onClick={onAttention}>Review</button></p>}
        <ul ref={nowList} className="divide-y divide-surface-200 dark:divide-surface-700">{rows.map(row =>
          <Now key={row.id} row={row} change={changing(row.id, marks[agentRow(row.id)], row.identity)} who={who} onChat={onChat} onTerminal={onTerminal}/>)}</ul></Section>
      {(!only || work.length > 0) && <Section title="Handoffs" action={<SeeAll onClick={onHandoffs}/>}>
        {work.length === 0
          ? <p className="px-4 py-3 text-sm text-surface-500">Work that one agent gives to another appears here, with its state.</p>
          : <ul ref={workList} className="divide-y divide-surface-200 dark:divide-surface-700" data-testid="team-work">{work.map(item => <Work key={item.handoff_id} work={item} change={changing(item.handoff_id, marks[item.handoff_id], who(item.from))} who={who} onChat={onChat}/>)}</ul>}
        {team.work.active_total > team.work.active.length && <p className="border-t border-surface-200 px-4 py-2 text-xs text-surface-500 dark:border-surface-700">{team.work.active_total - team.work.active.length} more in progress.</p>}
      </Section>}</div>
      {only ? <Section title="Latest messages" action={!!talk.items?.length && <SeeAll onClick={() => onChat(only.id)}/>}>
        {talk.error && <Problem className="m-3" onRetry={onRetry}>{talk.error}</Problem>}
        {!talk.items ? !talk.error && <p className="px-4 py-3 text-sm text-surface-500">Loading…</p> : talk.items.length > 0 ? <ul ref={talkList} className="divide-y divide-surface-200 dark:divide-surface-700" data-testid="own-messages">
          {talk.items.map(message => <Exchange key={message.message_id} message={message} change={changing(message.message_id, undefined, who(message.from_agent_id))} who={who} onChat={() => onChat(only.id)}/>)}</ul>
          : <p className="flex min-h-16 items-center gap-3 px-4 py-3 text-sm text-surface-500"><span className="mr-auto">What you and {only.identity.name} write appears here.</span>
            <button className="btn btn-secondary shrink-0" onClick={() => onChat(only.id)}><MessageSquare size={15}/>Message</button></p>}
      </Section> : <Section title="Between agents" action={view.sections.length > 0 && <TeamViewSwitch grouped={view.grouped} onChoose={view.show}/>}>
        {view.grouped && view.sections.length > 1 && <GroupChips sections={view.sections} choice={view.choice} onToggle={view.toggle} onClear={view.clear}/>}
        {view.pairs.length > 0 && <div className="border-b border-surface-200 p-3 last:border-b-0 dark:border-surface-700"><TeamMap key={view.key} rows={view.rows} pairs={view.pairs} groups={view.groups} who={who} onOpen={onChat} playing={view.playing} said={view.said}/>
          {view.grouped && (view.choice.length > 0 || view.rows.length > MAP_AGENTS) && <p className="text-center text-xs text-surface-500">{inChoice(view)}</p>}</div>}
        {view.pairs.length + view.exchanges.length === 0 && <p className="px-4 py-3 text-sm text-surface-500">{view.grouped && view.choice.length ? inChoice(view) : 'What agents write to each other appears here. There is nothing from the last 24 hours.'}</p>}
        {view.exchanges.length > 0 && <ul ref={talkList} className="divide-y divide-surface-200 dark:divide-surface-700" data-testid="team-exchanges">
          {view.exchanges.map(message => <Exchange key={message.message_id} message={message} change={changing(message.message_id, marks[message.message_id], who(message.from_agent_id))} who={who} onChat={onChat}/>)}</ul>}</Section>}</div>}
  </div>;
}

/** What the chosen groups wrote, and what the map leaves out. */
function inChoice({pairs, outside, rows, choice, groups = []}: {pairs: TeamPair[]; outside: number; rows: TeamRow[]; choice: string[]; groups?: unknown[]}): string {
  const count = pairs.reduce((sum, pair) => sum + pair.count, 0), others = outside ? `${amount(outside, count ? 'more message' : 'message')} with agents of other groups` : '';
  if (!count) return `No messages between these agents in the last 24 hours.${others ? ` There ${outside === 1 ? 'is' : 'are'} ${others}.` : ''}`;
  return [rows.length > MAP_AGENTS ? `The map has room for ${MAP_AGENTS} of ${rows.length} agents.${groups.length > 1 ? ` Choose ${choice.length ? 'fewer ' : ''}groups to see the others.` : ''}` : '',
    choice.length ? [amount(count, 'message'), others].filter(Boolean).join(' · ') : ''].filter(Boolean).join(' ');
}

const Problem = ({children, className, onRetry}: {children: string; className: string; onRetry: () => void}) =>
  <p role="alert" className={`${className} rounded-lg bg-red-50 px-3 py-2 text-sm text-red-800 dark:bg-red-900/30 dark:text-red-200`}>{children}
    <button className="btn btn-secondary ml-3" onClick={onRetry}>Try again</button></p>;

const SeeAll = ({onClick}: {onClick: () => void}) => <button className="text-xs font-medium text-accent-700 hover:underline dark:text-accent-300" onClick={onClick}>See all</button>;

const Section = ({title, action, children}: {title: string; action?: ReactNode; children: ReactNode}) =>
  <section className="panel min-w-0 overflow-hidden" aria-label={title}><div className="flex items-center border-b border-surface-200 px-4 py-2.5 text-sm font-semibold dark:border-surface-700"><h2 className="mr-auto">{title}</h2>{action}</div>{children}</section>;

const DOTS: Record<TeamRow['doing'], string> = {asks: 'bg-amber-500', working: 'bg-emerald-500', ready: 'bg-surface-400', away: 'bg-transparent ring-1 ring-inset ring-surface-400'};

function Now({row, change: {mark, ...change}, who, onChat, onTerminal}: {row: TeamRow; change: Changing; who: (id: string) => AgentIdentity; onChat: (id: string) => void; onTerminal: (id: string) => void}) {
  const busy = row.doing === 'working' || row.doing === 'asks', own = row.tasks.filter(task => !task.separate), separate = row.tasks.filter(task => task.separate);
  const time = busy ? elapsed(row.since) : '';
  return <li {...change} className={`flex items-start gap-3 px-4 py-3 ${mark}`} data-testid={`now-${row.id}`} data-doing={row.doing}>
    <AgentAvatar agent={row.identity} size={40} working={row.doing === 'working'} className={row.doing === 'away' ? 'opacity-60' : ''}/>
    <button type="button" className="min-w-0 flex-1 text-left" onClick={() => onChat(row.id)} title={`Open the conversation with ${row.identity.name}`}>
      <span className={`flex min-w-0 items-center gap-x-2 ${row.group ? 'flex-wrap' : ''}`}><span className="truncate text-sm font-semibold">{row.identity.name}</span><span className={row.group ? 'flex min-w-0 max-w-full' : 'flex shrink-0'}><HarnessTag identity={row.identity}>{row.group && <span className="truncate" title={row.group}>{row.identity.harness.label ? '· ' : ''}{row.group}</span>}</HarnessTag></span></span>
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
  return <span className="flex min-w-0 items-center gap-1 text-xs text-surface-500">{from !== 'operator' && <AgentAvatar agent={who(from)} size={18}/>}<span className="truncate">{from === 'operator' ? 'You' : who(from).name}</span>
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
