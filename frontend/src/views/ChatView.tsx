import {useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type FormEvent, type ReactNode} from 'react';
import {ArrowRight, ClipboardList, LoaderCircle, MessageCircleDashed, MessagesSquare, SendHorizontal, SquareTerminal, Users} from 'lucide-react';
import {api, type AgentRow, type ConversationPeer, type MessageRow, type RuntimeFailure} from '../api';
import {agentConsoleApi, type ConsoleAgent, type ConsoleList} from '../agentConsoleApi';
import {agentActivity, conversationLabel, isWorking} from '../agentConsolePresentation';
import {groupSections, sectionName} from '../agentGroups';
import {identities, type AgentIdentity} from '../agentIdentity';
import {askOptions, asksNow, chatStatus, contactList, continues, messageContent, otherRecipients, separateLine, separateSessions, workingLine, type Contact} from '../chatPresentation';
import {AgentAvatar, HarnessTag} from '../components/AgentAvatar';
import {CopyMessageButton} from '../components/CopyMessageButton';
import {DeliveryFailure} from '../components/DeliveryFailure';
import {consoleState, GroupHeading} from '../components/GroupHeading';
import {Markdown} from '../components/Markdown';
import {AttachButton, AttachedFiles, MessageFiles, useAttachments, type Attachments} from '../components/MessageFiles';
import {NativeQuestions} from '../components/NativeQuestions';
import {agentColor} from '../graph/agentColor';
import {mcpActivity} from '../mcpConnection';
import {wordsWithFiles} from '../messageFiles';
import {useFollowEnd} from '../hooks/useFollowEnd';
import {useClosedGroups} from '../hooks/useGroupMemory';
import {useOpenRow} from '../hooks/useOpenRow';

const PAGE = 30, /** Nexus gives no more messages in one answer. */ MOST = 200;
/** Not an agent: the person writes to several agents at once. */
const EVERYONE = '*';

/** The conversation with one agent, or with all of them. */
export function ChatView({selected, onSelect, liveTick, onOpenTerminal, onAgents, onFiles}: {
  selected: string | null; onSelect: (agentId: string) => void; liveTick: number;
  onOpenTerminal: (agentId: string) => void; onAgents: () => void; onFiles: (artifactId: string) => void;
}) {
  const [consoles, setConsoles] = useState<ConsoleList | null>(null);
  const [agents, setAgents] = useState<AgentRow[] | null>(null);
  const [peers, setPeers] = useState<ConversationPeer[]>([]);
  const [error, setError] = useState<string | null>(null);
  const request = useRef(0);
  const load = useCallback(() => {
    const id = ++request.current;
    return Promise.all([agentConsoleApi.list(), api.agents(), api.conversationPeers('operator')]).then(([own, all, talks]) => {
      if (id !== request.current) return;
      setConsoles(own); setAgents(all.items); setPeers(talks.items); setError(null);
    }).catch(reason => {if (id === request.current) setError((reason as Error).message);});
  }, []);
  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 150);
    return () => window.clearTimeout(timer);
  }, [load, liveTick]);
  useEffect(() => {
    const timer = window.setInterval(() => void load(), 5000);
    return () => {window.clearInterval(timer); request.current++;};
  }, [load]);
  const contacts = useMemo(() => contactList(consoles?.items ?? [], agents ?? [], peers), [consoles, agents, peers]);
  const who = useMemo(() => identities(agents ?? [], consoles?.items), [consoles, agents]);
  const everyone = selected === EVERYONE && contacts.length > 1;
  const current = contacts.find(item => item.id === selected) ?? contacts[0];
  const sections = useMemo(() => groupSections(contacts, item => item.agent.group), [contacts]), groups = useClosedGroups('conversations', sections.map(section => section.key));
  // The list shows the conversation that opens, and its group opens too when the person chose it, also on another page.
  const listId = useId(), here = everyone ? EVERYONE : current?.id, list = useOpenRow<HTMLElement>(here, sections, () => {
    const section = sections.find(item => item.agents.some(agent => agent.id === here));
    if (section && here === selected && !groups.isOpen(section.key)) groups.change(section.key, true);
  });
  if (!agents && !error) return <p className="p-6 text-sm text-surface-500">Loading…</p>;
  if (!current) return <div className="p-6" data-testid="chat-view">
    {error ? <p role="alert" className="text-sm text-red-700 dark:text-red-300">{error}</p> : <div className="panel mx-auto mt-10 max-w-md p-8 text-center">
      <MessagesSquare className="mx-auto mb-3 text-surface-400" size={32} aria-hidden="true"/>
      <h1 className="font-semibold">No conversations yet</h1>
      <p className="mb-5 mt-1 text-sm text-surface-500">Create an agent, or connect a harness that already runs. Then write to it here.</p>
      <button className="btn btn-primary" onClick={onAgents}>Go to Agents</button></div>}
  </div>;
  const contactRow = (item: Contact) => {
    const state = status(item), open = item.id === here;
    return <button key={item.id} type="button" aria-current={open ? 'true' : undefined} onClick={() => onSelect(item.id)} className={contactStyle(open)}>
      <AgentAvatar agent={item.identity} size={36} badge live={state.live} className="mr-1"/>
      <span className="min-w-0"><span className="block truncate font-medium">{item.name}</span>
        <span className="block truncate text-xs text-surface-500">{item.lastAt ? conversationLabel(item.lastAt) : state.text}</span></span></button>;
  };
  return <div className="flex h-full min-h-0 flex-col md:flex-row" data-testid="chat-view">
    <nav ref={list} aria-label="Agents" className="flex shrink-0 gap-1 overflow-x-auto border-b border-surface-200 p-2 dark:border-surface-700 md:w-60 md:flex-col md:overflow-y-auto md:border-b-0 md:border-r">
      {contacts.length > 1 && <button type="button" aria-current={everyone ? 'true' : undefined} onClick={() => onSelect(EVERYONE)} className={contactStyle(everyone)}>
        <span className="mr-1 grid h-9 w-9 shrink-0 place-items-center rounded-full bg-surface-200 text-surface-600 dark:bg-surface-700 dark:text-surface-300"><Users size={17} aria-hidden="true"/></span>
        <span className="font-medium">All agents</span></button>}
      {sections.length === 0 ? contacts.map(contactRow) : sections.map((section, index) => {
        // The open conversation stays in the list, also when its group is closed.
        const open = groups.isOpen(section.key), shown = open ? section.agents : section.agents.filter(item => item.id === here);
        return <div key={section.key} role="group" aria-label={sectionName(section)} className="flex shrink-0 gap-1 max-md:border-l max-md:border-surface-200 max-md:pl-1 max-md:dark:border-surface-700 md:mt-2 md:flex-col" data-testid="contact-group">
          <GroupHeading compact section={section} states={section.agents.map(item => consoleState(item.console))} open={open} controls={`${listId}-${index}`} onToggle={() => groups.change(section.key, !open)}/>
          <div id={`${listId}-${index}`} className="contents">{shown.map(contactRow)}</div></div>;
      })}</nav>
    {everyone ? <Everyone contacts={contacts} who={who} liveTick={liveTick} onChanged={load} onFiles={onFiles}/>
      : <Thread key={current.id} contact={current} contacts={contacts} who={who} allowed={!!consoles?.allowed} liveTick={liveTick} onChanged={load} onOpenTerminal={onOpenTerminal} onFiles={onFiles}/>}
  </div>;
}

const contactStyle = (selected: boolean) =>
  `flex min-w-40 items-center gap-2 rounded-lg px-3 py-2 text-left text-sm ${selected ? 'bg-accent-50 dark:bg-accent-900/40' : 'hover:bg-surface-100 dark:hover:bg-surface-800'}`;
const status = (contact: Contact) => contact.console ? agentActivity(contact.console) : mcpActivity(contact.agent);
type Who = (agentId: string) => AgentIdentity;

/** The messages of one agent, or of the person, from the oldest to the newest. */
function useMessages(agentId: string, liveTick: number, onError: (message: string) => void) {
  const [messages, setMessages] = useState<MessageRow[] | null>(null);
  const [total, setTotal] = useState(0);
  const [size, setSize] = useState(PAGE);
  const read = useCallback((signal?: AbortSignal) => Promise.all(Array.from({length: Math.ceil(size / MOST)}, (_, index) =>
    api.messages({agent: agentId, include_body: 'true', page_size: String(Math.min(size, MOST)), page: String(index + 1)}, signal))).then(pages => {
    setTotal(pages[0].total);
    // A new message moves the others, so one of them can be on two pages.
    setMessages([...new Map(pages.flatMap(page => page.items).map(item => [item.message_id, item])).values()].sort((a, b) => a.created_at.localeCompare(b.created_at)));
  }).catch(reason => {if (!signal?.aborted) onError((reason as Error).message);}), [agentId, size, onError]);
  useEffect(() => {
    const controller = new AbortController();
    const timer = window.setTimeout(() => void read(controller.signal), messages ? 200 : 0);
    return () => {window.clearTimeout(timer); controller.abort();};
  }, [read, liveTick]);
  // A session outside the conversation starts and ends without a new message.
  const asks = !!messages && asksNow(messages);
  useEffect(() => {
    if (!asks) return;
    const controller = new AbortController(), timer = window.setInterval(() => void read(controller.signal), 2000);
    return () => {window.clearInterval(timer); controller.abort();};
  }, [asks, read]);
  return {messages, read, more: messages && total > messages.length ? () => setSize(value => value < MOST ? Math.min(MOST, value + PAGE * 2) : value + MOST) : null};
}

function Log({messages, more, empty, children, contact, contacts, who, onFiles, onChanged}: {
  messages: MessageRow[] | null; more: (() => void) | null; empty: string; children?: ReactNode; contact: Contact | null; contacts: Contact[]; who: Who; onFiles: (artifactId: string) => void; onChanged: () => void;
}) {
  const {box, content, scrolled} = useFollowEnd(messages?.[messages.length - 1]?.message_id);
  // Earlier messages come above, and the text stays where the person reads.
  const below = useRef(0);
  useLayoutEffect(() => {
    if (below.current && box.current) box.current.scrollTop = box.current.scrollHeight - below.current;
    below.current = 0;
  }, [messages?.[0]?.message_id]);
  return <div ref={box} onScroll={scrolled} className="min-h-0 flex-1 overflow-y-auto px-4 py-4" role="log" aria-label="Messages"><div ref={content} className="space-y-3">
    {more && <p className="text-center"><button className="btn btn-secondary" onClick={() => {below.current = box.current!.scrollHeight - box.current!.scrollTop; more();}}>Show earlier messages</button></p>}
    {messages?.length === 0 && <p className="pt-10 text-center text-sm text-surface-500">{empty}</p>}
    {messages?.map((message, index) => <Message key={message.message_id} message={message} messages={messages} contact={contact} contacts={contacts} who={who} follows={continues(messages[index - 1], message)} onFiles={onFiles} onChanged={onChanged}/>)}
    {children}
  </div></div>;
}

function Composer({label, placeholder, busy, ready, attachments, onSend, children}: {
  label: string; placeholder: string; busy: boolean; ready: boolean; attachments: Attachments; onSend: (text: string) => Promise<boolean>; children?: ReactNode;
}) {
  const [text, setText] = useState('');
  const files = attachments.files.length;
  const submit = (event?: FormEvent) => {
    event?.preventDefault();
    const body = text.trim();
    if (!(body || files) || busy || !ready) return;
    setText('');
    void onSend(wordsWithFiles(body, files)).then(sent => {if (sent) attachments.clear(); else setText(value => value || body);});
  };
  return <form onSubmit={submit}>
    <AttachedFiles attachments={attachments} busy={busy}/>
    <div className="flex items-end gap-2">
      <AttachButton attachments={attachments} disabled={busy || !ready}/>
      <textarea aria-label={label} rows={2} value={text} onChange={event => setText(event.target.value)} onPaste={attachments.paste} placeholder={placeholder}
        onKeyDown={event => {if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {event.preventDefault(); submit();}}}
        className="max-h-48 min-h-11 flex-1 resize-y rounded-lg border border-surface-300 bg-white px-3 py-2 text-sm dark:border-surface-600 dark:bg-surface-800"/>
      <button className="btn btn-primary" disabled={busy || !(text.trim() || files) || !ready}><SendHorizontal size={15}/>{busy ? 'Sending…' : 'Send'}</button></div>
    {children && <div className="mt-2 flex flex-wrap items-center gap-x-5 gap-y-1 text-xs text-surface-500">{children}</div>}
  </form>;
}

/** Sends once at a time, and says what happened. */
function useSending() {
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const send = (job: Promise<{approval_required: boolean}>, after: () => void) => {
    setBusy(true); setError(null); setNotice(null);
    return job.then(result => {
      setNotice(result.approval_required ? 'This needs an approval before it is sent.' : null);
      after();
      return true;
    }).catch(reason => {setError((reason as Error).message); return false;}).finally(() => setBusy(false));
  };
  const lines = <>{error && <p role="alert" className="mb-2 text-sm text-red-700 dark:text-red-300">{error}</p>}
    {notice && <p role="status" className="mb-2 text-sm text-surface-500">{notice}</p>}</>;
  return {busy, send, setError, lines};
}

function Thread({contact, contacts, who, allowed, liveTick, onChanged, onOpenTerminal, onFiles}: {
  contact: Contact; contacts: Contact[]; who: Who; allowed: boolean; liveTick: number; onChanged: () => Promise<unknown>; onOpenTerminal: (agentId: string) => void; onFiles: (artifactId: string) => void;
}) {
  const [separate, setSeparate] = useState(false);
  const [work, setWork] = useState(false);
  const [projects, setProjects] = useState<{workspace_id: string; display_name: string | null}[]>([]);
  const [project, setProject] = useState('');
  const {busy, send, setError, lines} = useSending();
  const attachments = useAttachments(setError);
  const own = contact.console;
  const {messages, read, more} = useMessages(contact.id, liveTick, setError);
  useEffect(() => {
    if (own) return;
    const controller = new AbortController();
    api.metaHarnessWorkspaces(contact.id, controller.signal).then(result => {
      setProjects(result.items); setProject(value => value || result.items[0]?.workspace_id || '');
    }).catch(reason => {if (!controller.signal.aborted) setError((reason as Error).message);});
    return () => controller.abort();
  }, [contact.id, !own]);
  const {separate: option, because} = askOptions(own, work);
  const refresh = () => {void read(); void onChanged();};
  const submit = (body: string) => send(attachments.upload(own ? own.workspace_id : project).then(files => own
    ? agentConsoleApi.ask(contact.id, body, {stateless: option === 'always' || separate, work, files})
    : api.metaHarnessSend({workspace: project, kind: work ? 'handoff' : 'message', audience: 'private', to_agent_id: contact.id, body, artifact_ids: files}).then(() => ({approval_required: false}))), refresh);
  const state = status(contact);
  const waiting = chatStatus(contact, messages ?? []);
  return <section className="relative flex min-h-0 min-w-0 flex-1 flex-col" aria-label={`Conversation with ${contact.name}`} {...attachments.drop}>
    {attachments.over && <DropHere/>}
    <header className="flex items-center gap-3 border-b border-surface-200 px-4 py-2.5 dark:border-surface-700">
      <AgentAvatar agent={contact.identity} size={40} working={isWorking(own)}/>
      <div className="mr-auto min-w-0"><h1 className="truncate font-semibold">{contact.name}</h1>
        <p className="flex min-w-0"><HarnessTag identity={contact.identity} always><span className="truncate">{contact.identity.harness.label ? '· ' : ''}{state.text}</span></HarnessTag></p></div>
      {own && <button className="btn btn-secondary" disabled={!allowed || !own.active} onClick={() => onOpenTerminal(contact.id)}><SquareTerminal size={15}/>Open terminal</button>}
    </header>
    <Log messages={messages} more={more} empty={`Write the first message to ${contact.name}.`} contact={contact} contacts={contacts} who={who} onFiles={onFiles} onChanged={refresh}>
      {!own && <NativeQuestions workspace="all" agent={contact.id}/>}
      {waiting && <p role="status" className="flex items-center gap-3 text-sm text-surface-500">{isWorking(own) && <AgentAvatar agent={contact.identity} size={32} working/>}{waiting}</p>}
    </Log>
    <div className="border-t border-surface-200 p-3 dark:border-surface-700">
      {lines}
      <Composer label={`Message to ${contact.name}`} placeholder={work ? `Describe the work for ${contact.name}…` : `Write to ${contact.name}…`} busy={busy} ready={own ? allowed : !!project} attachments={attachments} onSend={submit}>
        <label className="inline-flex items-center gap-2" title="Nexus records it as a handoff, with a state and a result.">
          <input type="checkbox" checked={work} onChange={event => setWork(event.target.checked)}/>Follow as work</label>
        {option && <label className="inline-flex items-center gap-2" title={because ?? 'A new session does only this, answers and ends. Nothing is added to the conversation of the agent.'}>
          <input type="checkbox" checked={option === 'always' || separate} disabled={option === 'always'} onChange={event => setSeparate(event.target.checked)}/>Ask outside its conversation (btw)</label>}
        {own && !own.answers_messages && <Allow agent={own} allowed={allowed} onChanged={onChanged}/>}
        {!own && projects.length > 1 && <label className="inline-flex items-center gap-2">Project
          <select value={project} onChange={event => setProject(event.target.value)} className="rounded border border-surface-300 bg-white px-1 py-0.5 dark:border-surface-600 dark:bg-surface-800">
            {projects.map((item, index) => <option key={item.workspace_id} value={item.workspace_id}>{item.display_name || `Project ${index + 1}`}</option>)}</select></label>}
      </Composer>
    </div>
  </section>;
}

/** Everything between the person and the agents, and one message to several of them. */
function Everyone({contacts, who, liveTick, onChanged, onFiles}: {
  contacts: Contact[]; who: Who; liveTick: number; onChanged: () => Promise<unknown>; onFiles: (artifactId: string) => void;
}) {
  const {busy, send, setError, lines} = useSending();
  const attachments = useAttachments(setError);
  const {messages, read, more} = useMessages('operator', liveTick, setError);
  const active = contacts.filter(item => item.agent.is_active);
  const [without, setWithout] = useState<ReadonlySet<string>>(new Set());
  const chosen = active.filter(item => !without.has(item.id));
  const toggle = (id: string) => setWithout(current => {const next = new Set(current); if (!next.delete(id)) next.add(id); return next;});
  const refresh = () => {void read(); void onChanged();};
  // The files go to one project. Nexus copies them for the agents of the others.
  const project = async () => chosen.find(item => item.console)?.console?.workspace_id ?? (await api.metaHarnessWorkspaces(chosen[0].id)).items[0]?.workspace_id ?? '';
  const submit = (text: string) => send((attachments.files.length ? project().then(attachments.upload) : Promise.resolve([])).then(
    files => api.messageAgents(chosen.map(item => item.id), text, files)), refresh);
  const working = workingLine(contacts);
  return <section className="relative flex min-h-0 min-w-0 flex-1 flex-col" aria-label="Conversation with all agents" {...attachments.drop}>
    {attachments.over && <DropHere/>}
    <header className="border-b border-surface-200 px-4 py-3 dark:border-surface-700"><h1 className="font-semibold">All agents</h1>
      <p className="text-xs text-surface-500">Your messages and every answer to you.</p></header>
    <Log messages={messages} more={more} empty="Write the first message to your agents." contact={null} contacts={contacts} who={who} onFiles={onFiles} onChanged={refresh}>
      {working && <p role="status" className="text-sm text-surface-500">{working}</p>}</Log>
    <div className="border-t border-surface-200 p-3 dark:border-surface-700">
      {lines}
      <Composer label="Message to several agents" placeholder={`Write to ${chosen.length === 1 ? chosen[0].name : `${chosen.length} agents`}…`} busy={busy} ready={chosen.length > 0} attachments={attachments} onSend={submit}>
        <span>To</span>
        <span role="group" aria-label="Recipients" className="flex flex-wrap gap-1.5">{active.map(item => {
          const on = !without.has(item.id);
          return <button key={item.id} type="button" aria-pressed={on} onClick={() => toggle(item.id)}
            className={`inline-flex items-center gap-1.5 rounded-full border py-0.5 pl-1 pr-2.5 ${on ? 'border-accent-400 bg-accent-50 text-surface-800 dark:bg-accent-900/40 dark:text-surface-100' : 'border-surface-300 opacity-60 dark:border-surface-600'}`}>
            <AgentAvatar agent={item.identity} size={18}/>{item.name}</button>;
        })}</span>
      </Composer>
    </div>
  </section>;
}

const DropHere = () => <div className="pointer-events-none absolute inset-2 z-10 grid place-items-center rounded-xl border-2 border-dashed border-accent-400 bg-white/85 text-sm font-medium dark:bg-surface-900/85">Drop the files to attach them</div>;

/** A question outside the conversation, and its answer. */
const ASIDE = 'border border-dashed border-violet-300 bg-violet-50 dark:border-violet-700 dark:bg-violet-950/50';

/** The person is on the right. Every agent is on the left with its own face and harness. */
function Message({message, messages, contact, contacts, who, follows, onFiles, onChanged}: {
  message: MessageRow; messages: MessageRow[]; contact: Contact | null; contacts: Contact[]; who: Who; follows: boolean; onFiles: (artifactId: string) => void; onChanged: () => void;
}) {
  const {text, state} = messageContent(message);
  const recipients = message.deliveries.map(item => item.recipient_agent_id);
  const question = message.separate?.answers && messages.find(item => item.message_id === message.separate?.answers);
  const aside = message.separate && <p className="mb-1 flex min-w-0 items-center gap-1.5 text-xs font-medium text-violet-700 dark:text-violet-300">
    <MessageCircleDashed size={13} className="shrink-0" aria-hidden="true"/>{message.separate.answers
      ? <span className="min-w-0 truncate">btw · answer{question ? ` to “${messageContent(question).text.replace(/\s+/g, ' ').trim().slice(0, 80)}”` : ''}</span> : 'btw · outside its conversation'}</p>;
  const sessions = separateSessions(message, messages).map(({agentId, state}) => <p key={agentId} role="status" data-testid="separate-session"
    className="mt-1.5 flex w-fit items-center gap-2 rounded-full border border-dashed border-violet-300 px-3 py-1 text-xs text-violet-700 dark:border-violet-700 dark:text-violet-300">
    {state !== 'silent' && <><AgentAvatar agent={who(agentId)} size={20} working/><LoaderCircle size={13} className="shrink-0 motion-safe:animate-spin" aria-hidden="true"/></>}
    {separateLine(who(agentId).name, state, contacts.find(item => item.id === agentId)?.console ?? null)}</p>);
  const extra = <>{state && <p className="mt-1.5 inline-flex items-center gap-1.5 rounded-full bg-surface-900/5 px-2 py-0.5 text-xs font-medium dark:bg-white/10"><ClipboardList size={12} aria-hidden="true"/>Work · {state}</p>}
    {message.runtime_result?.partial && <p className="mt-1 text-xs text-amber-700 dark:text-amber-300">This answer is not complete.</p>}
    <MessageFiles message={message} onOpen={onFiles}/>
    <div className="mt-1 flex items-center gap-1 text-[11px] text-surface-500 dark:text-surface-400">{conversationLabel(message.created_at)}
      {message.from_agent_id !== 'operator' && text && <CopyMessageButton text={text}/>}</div></>;
  if (message.from_agent_id === 'operator') return <article className="flex flex-col items-end">
    {(!contact || recipients.length > 1) && <p className="mb-1 flex flex-wrap items-center justify-end gap-1.5 text-xs"><ArrowRight size={12} className="text-surface-400" aria-label="to"/><Recipients ids={recipients} who={who}/></p>}
    <div className={`max-w-[85%] rounded-2xl px-4 py-2 text-sm md:max-w-[70%] ${aside ? ASIDE : 'bg-accent-50 dark:bg-accent-900/40'}`}>{aside}<p className="whitespace-pre-wrap break-words">{text}</p>{extra}</div>
    {sessions}
    {message.deliveries.map(item => item.runtime_failure && <div key={item.delivery_id} className="max-w-[85%] md:max-w-[70%]">
      <Failure message={message} agentId={item.recipient_agent_id} name={who(item.recipient_agent_id).name} failure={item.runtime_failure} onChanged={onChanged}/></div>)}</article>;
  const sender = who(message.from_agent_id), visitor = !!contact && sender.id !== contact.id, to = contact && otherRecipients(contact, message);
  return <article className={`flex gap-3 ${follows ? '!mt-1.5' : ''}`} data-sender={sender.id}>
    <div className="w-8 shrink-0">{!follows && <AgentAvatar agent={sender} size={32}/>}</div>
    <div className="min-w-0 max-w-[85%] md:max-w-[70%]">
      {!follows && <p className="mb-1 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-xs"><span className="font-semibold">{sender.name}</span><HarnessTag identity={sender}/>
        {to && <><ArrowRight size={12} className="text-surface-400" aria-label="to"/><Recipients ids={to} who={who}/></>}</p>}
      <div className={`w-fit max-w-full rounded-2xl rounded-tl-md px-4 py-2 text-sm ${aside ? ASIDE : visitor ? 'agent-visit' : to ? 'border border-surface-200 dark:border-surface-700' : 'bg-surface-100 dark:bg-surface-800'}`}
        style={visitor ? {'--agent': agentColor(sender.id, sender.color)} as CSSProperties : undefined}>{aside}<Markdown text={text}/>{extra}</div>{sessions}</div></article>;
}

/** A connection that Nexus manages did not deliver the message. */
function Failure({message, agentId, name, failure, onChanged}: {message: MessageRow; agentId: string; name: string; failure: RuntimeFailure; onChanged: () => void}) {
  const repeated = useRef(false);
  const dismiss = (reason: string) => api.dismissDelivery(failure, reason).then(onChanged);
  return <DeliveryFailure agentId={name} failure={failure} onDismiss={() => dismiss('Dismissed in the dashboard')} onSendAgain={async () => {
    // A second click after a failed dismissal must not send a second copy.
    if (!repeated.current) await api.metaHarnessSend({workspace: message.workspace_id, kind: 'message', audience: 'private', to_agent_id: agentId,
      subject: message.subject || undefined, body: message.body ?? message.preview, artifact_ids: message.artifacts});
    repeated.current = true;
    await dismiss('Sent again from the dashboard');
  }}/>;
}

function Recipients({ids, who}: {ids: string[]; who: Who}) {
  if (ids.length === 0) return <span className="text-surface-500">Not delivered</span>;
  if (ids.length > 2) return <span className="text-surface-500" title={ids.map(who).map(item => item.name).join(', ')}>{ids.length} agents</span>;
  return <>{ids.map(who).map(item => <span key={item.id} className="inline-flex items-center gap-1 font-medium"><AgentAvatar agent={item} size={18}/>{item.name}</span>)}</>;
}

/** The choice of the edit form, at the place where the person misses it. */
function Allow({agent, allowed, onChanged}: {agent: ConsoleAgent; allowed: boolean; onChanged: () => Promise<unknown>}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const allow = () => {
    setBusy(true); setError(null);
    agentConsoleApi.save(agent.agent_id, {harness: agent.harness, project_root: agent.project, model: agent.model, instructions: agent.instructions,
      permission_mode: agent.permission_mode, thinking: agent.thinking, nexus_tools: agent.nexus_tools, accepts_calls: agent.accepts_calls, creates_agents: agent.creates_agents, creates_elsewhere: agent.creates_elsewhere, machine_id: agent.machine?.id ?? null, answers_messages: true})
      .then(onChanged).catch(reason => setError((reason as Error).message)).finally(() => setBusy(false));
  };
  return <><button type="button" className="underline" disabled={busy || !allowed} onClick={allow}
    title={`Each message then enters the conversation of ${agent.name} and uses your account.`}>Let it receive messages at once</button>
    {error && <span role="alert" className="text-red-700 dark:text-red-300">{error}</span>}</>;
}
