import {useCallback, useEffect, useMemo, useRef, useState, type FormEvent} from 'react';
import {MessagesSquare, SendHorizontal, SquareTerminal} from 'lucide-react';
import {api, type AgentRow, type ConversationPeer, type MessageRow} from '../api';
import {agentConsoleApi, type ConsoleAgent, type ConsoleList} from '../agentConsoleApi';
import {agentActivity, conversationLabel} from '../agentConsolePresentation';
import {chatStatus, contactList, otherParty, type Contact} from '../chatPresentation';
import {Markdown} from '../components/Markdown';
import {mcpActivity} from '../mcpConnection';

const PAGE = 30;

/** One conversation with one agent. Other ways to send are in Advanced. */
export function ChatView({selected, onSelect, liveTick, onOpenTerminal, onAgents}: {
  selected: string | null; onSelect: (agentId: string) => void; liveTick: number;
  onOpenTerminal: (agentId: string) => void; onAgents: () => void;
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
  const current = contacts.find(item => item.id === selected) ?? contacts[0];
  if (!agents && !error) return <p className="p-6 text-sm text-surface-500">Loading…</p>;
  if (!current) return <div className="p-6" data-testid="chat-view">
    {error ? <p role="alert" className="text-sm text-red-700 dark:text-red-300">{error}</p> : <div className="panel mx-auto mt-10 max-w-md p-8 text-center">
      <MessagesSquare className="mx-auto mb-3 text-surface-400" size={32} aria-hidden="true"/>
      <h1 className="font-semibold">No conversations yet</h1>
      <p className="mb-5 mt-1 text-sm text-surface-500">Create an agent, or connect a harness that already runs. Then write to it here.</p>
      <button className="btn btn-primary" onClick={onAgents}>Go to Agents</button></div>}
  </div>;
  return <div className="flex h-full min-h-0 flex-col md:flex-row" data-testid="chat-view">
    <nav aria-label="Agents" className="flex shrink-0 gap-1 overflow-x-auto border-b border-surface-200 p-2 dark:border-surface-700 md:w-60 md:flex-col md:overflow-y-auto md:border-b-0 md:border-r">
      {contacts.map(item => {
        const state = status(item);
        return <button key={item.id} type="button" aria-current={item.id === current.id ? 'true' : undefined} onClick={() => onSelect(item.id)}
          className={`flex min-w-40 items-center gap-2 rounded-lg px-3 py-2 text-left text-sm ${item.id === current.id ? 'bg-accent-50 dark:bg-accent-900/40' : 'hover:bg-surface-100 dark:hover:bg-surface-800'}`}>
          <span className={`h-2 w-2 shrink-0 rounded-full ${state.live ? 'bg-emerald-500' : 'bg-surface-300 dark:bg-surface-600'}`}/>
          <span className="min-w-0"><span className="block truncate font-medium">{item.name}</span>
            <span className="block truncate text-xs text-surface-500">{item.lastAt ? conversationLabel(item.lastAt) : state.text}</span></span></button>;
      })}</nav>
    <Thread key={current.id} contact={current} name={id => contacts.find(item => item.id === id)?.name ?? id} allowed={!!consoles?.allowed} liveTick={liveTick} onChanged={load} onOpenTerminal={onOpenTerminal}/>
  </div>;
}

const status = (contact: Contact) => contact.console ? agentActivity(contact.console) : mcpActivity(contact.agent);

function Thread({contact, name, allowed, liveTick, onChanged, onOpenTerminal}: {
  contact: Contact; name: (agentId: string) => string; allowed: boolean; liveTick: number; onChanged: () => Promise<unknown>; onOpenTerminal: (agentId: string) => void;
}) {
  const [messages, setMessages] = useState<MessageRow[] | null>(null);
  const [total, setTotal] = useState(0);
  const [size, setSize] = useState(PAGE);
  const [text, setText] = useState('');
  const [separate, setSeparate] = useState(false);
  const [projects, setProjects] = useState<{workspace_id: string; display_name: string | null}[]>([]);
  const [project, setProject] = useState('');
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const end = useRef<HTMLDivElement>(null);
  const own = contact.console;
  const read = useCallback((signal?: AbortSignal) => api.messages({agent: contact.id, include_body: 'true',
    page_size: String(size)}, signal).then(result => {
    setTotal(result.total);
    setMessages([...result.items].sort((a, b) => a.created_at.localeCompare(b.created_at)));
  }).catch(reason => {if (!signal?.aborted) setError((reason as Error).message);}), [contact.id, size]);
  useEffect(() => {
    const controller = new AbortController();
    const timer = window.setTimeout(() => void read(controller.signal), messages ? 200 : 0);
    return () => {window.clearTimeout(timer); controller.abort();};
  }, [read, liveTick]);
  const last = messages?.[messages.length - 1]?.message_id;
  useEffect(() => {end.current?.scrollIntoView({block: 'end'});}, [last]);
  useEffect(() => {
    if (own) return;
    const controller = new AbortController();
    api.metaHarnessWorkspaces(contact.id, controller.signal).then(result => {
      setProjects(result.items); setProject(value => value || result.items[0]?.workspace_id || '');
    }).catch(reason => {if (!controller.signal.aborted) setError((reason as Error).message);});
    return () => controller.abort();
  }, [contact.id, !own]);
  const ready = own ? allowed : !!project;
  const submit = (event?: FormEvent) => {
    event?.preventDefault();
    const body = text.trim();
    if (!body || busy || !ready) return;
    setBusy(true); setText(''); setError(null); setNotice(null);
    const sent = own ? agentConsoleApi.ask(contact.id, body, separate).then(result => result.approval_required)
      : api.metaHarnessSend({workspace: project, kind: 'message', audience: 'private', to_agent_id: contact.id, body}).then(() => false);
    sent.then(approval => {
      setNotice(approval ? 'This message needs an approval before it is sent.' : null);
      void read(); void onChanged();
    }).catch(reason => {setError((reason as Error).message); setText(value => value || body);}).finally(() => setBusy(false));
  };
  const silent = own && !own.answers_messages;
  const state = status(contact);
  const waiting = chatStatus(contact, messages ?? []);
  return <section className="flex min-h-0 min-w-0 flex-1 flex-col" aria-label={`Conversation with ${contact.name}`}>
    <header className="flex items-center gap-3 border-b border-surface-200 px-4 py-2.5 dark:border-surface-700">
      <div className="mr-auto min-w-0"><h1 className="truncate font-semibold">{contact.name}</h1><p className="truncate text-xs text-surface-500">{state.text}</p></div>
      {own && <button className="btn btn-secondary" disabled={!allowed || !own.active} onClick={() => onOpenTerminal(contact.id)}><SquareTerminal size={15}/>Open terminal</button>}
    </header>
    <div className="min-h-0 flex-1 space-y-3 overflow-y-auto px-4 py-4" role="log" aria-label="Messages">
      {messages && total > messages.length && <p className="text-center"><button className="btn btn-secondary" onClick={() => setSize(value => value + PAGE * 2)}>Show earlier messages</button></p>}
      {messages?.length === 0 && <p className="pt-10 text-center text-sm text-surface-500">Write the first message to {contact.name}.</p>}
      {messages?.map(message => {
        const mine = message.from_agent_id === 'operator', party = otherParty(contact, message, name);
        return <article key={message.message_id} className={`flex ${mine ? 'justify-end' : ''}`}>
          <div className={`max-w-[85%] rounded-2xl px-4 py-2 text-sm md:max-w-[70%] ${mine ? 'bg-accent-50 dark:bg-accent-900/40' : party ? 'border border-surface-200 dark:border-surface-700' : 'bg-surface-100 dark:bg-surface-800'}`}>
            {party && <p className="mb-1 text-xs font-medium text-surface-500">{party}</p>}
            {mine ? <p className="whitespace-pre-wrap break-words">{message.body ?? message.preview}</p> : <Markdown text={message.body ?? message.preview}/>}
            <p className="mt-1 text-[11px] text-surface-500">{conversationLabel(message.created_at)}</p></div></article>;
      })}
      {waiting && <p role="status" className="text-sm text-surface-500">{waiting}</p>}
      <div ref={end}/>
    </div>
    <div className="border-t border-surface-200 p-3 dark:border-surface-700">
      {error && <p role="alert" className="mb-2 text-sm text-red-700 dark:text-red-300">{error}</p>}
      {notice && <p role="status" className="mb-2 text-sm text-surface-500">{notice}</p>}
      {silent ? <Silent agent={own} allowed={allowed} onChanged={onChanged}/> : <form onSubmit={submit}>
        <div className="flex items-end gap-2">
          <textarea aria-label={`Message to ${contact.name}`} rows={2} value={text} onChange={event => setText(event.target.value)} placeholder={`Write to ${contact.name}…`}
            onKeyDown={event => {if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {event.preventDefault(); submit();}}}
            className="max-h-48 min-h-11 flex-1 resize-y rounded-lg border border-surface-300 bg-white px-3 py-2 text-sm dark:border-surface-600 dark:bg-surface-800"/>
          <button className="btn btn-primary" disabled={busy || !text.trim() || !ready}><SendHorizontal size={15}/>Send</button></div>
        {own ? <label className="mt-2 inline-flex items-center gap-2 text-xs text-surface-500" title="The agent answers without its conversation, and nothing is added to it.">
          <input type="checkbox" checked={separate} onChange={event => setSeparate(event.target.checked)}/>Ask outside its conversation</label>
          : projects.length > 1 ? <label className="mt-2 inline-flex items-center gap-2 text-xs text-surface-500">Project
            <select value={project} onChange={event => setProject(event.target.value)} className="rounded border border-surface-300 bg-white px-1 py-0.5 dark:border-surface-600 dark:bg-surface-800">
              {projects.map((item, index) => <option key={item.workspace_id} value={item.workspace_id}>{item.display_name || `Project ${index + 1}`}</option>)}</select></label> : null}
      </form>}
    </div>
  </section>;
}

function Silent({agent, allowed, onChanged}: {agent: ConsoleAgent; allowed: boolean; onChanged: () => Promise<unknown>}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const allow = () => {
    setBusy(true); setError(null);
    agentConsoleApi.save(agent.agent_id, {harness: agent.harness, project_root: agent.project, model: agent.model, instructions: agent.instructions,
      permission_mode: agent.permission_mode, thinking: agent.thinking, nexus_tools: agent.nexus_tools, answers_messages: true})
      .then(onChanged).catch(reason => setError((reason as Error).message)).finally(() => setBusy(false));
  };
  return <div className="flex flex-wrap items-center gap-3 text-sm">
    <p className="mr-auto text-surface-500">{agent.name} does not receive messages at once. If you allow it, each message enters its conversation and uses your account.</p>
    {error && <p role="alert" className="text-red-700 dark:text-red-300">{error}</p>}
    <button className="btn btn-primary" disabled={busy || !allowed} onClick={allow}>Allow messages</button></div>;
}
