import {useCallback, useEffect, useRef, useState, type FormEvent} from 'react';
import {Check, ChevronRight, CircleAlert, CircleSlash, LoaderCircle, SendHorizontal, Settings2, Square, SquarePen, UserCog} from 'lucide-react';
import {administratorApi, administratorStatus, waitingActions, type AdministratorAction, type AdministratorChat, type AdministratorMessage} from '../administratorApi';
import {conversationLabel} from '../agentConsolePresentation';
import {harnessId} from '../harnessIdentity';
import {HarnessIcon} from '../components/AgentAvatar';
import {CopyMessageButton} from '../components/CopyMessageButton';
import {Markdown} from '../components/Markdown';
import {ModelChoice} from '../components/ModelChoice';
import {useFollowEnd} from '../hooks/useFollowEnd';

const IDEAS = ['Create an agent that reviews code.', 'Show me what each agent may do.', 'No agent may write to all the others at once.'];

/** One chat that sets up Nexus. The Administrator is not one of the agents. */
export function AdministratorView() {
  const [chat, setChat] = useState<AdministratorChat | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [choosing, setChoosing] = useState(false);
  const request = useRef(0);
  const load = useCallback(() => {
    const id = ++request.current;
    return administratorApi.read().then(value => {if (id === request.current) setChat(value);})
      .catch(reason => {if (id === request.current) setError((reason as Error).message);});
  }, []);
  const working = !!chat?.working;
  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(), working ? 1000 : 8000);
    return () => {window.clearInterval(timer); request.current++;};
  }, [load, working]);
  const act = (job: Promise<unknown>) => {
    setBusy(true); setError(null);
    return job.then(() => true).catch(reason => {setError((reason as Error).message); return false;}).finally(() => load().then(() => setBusy(false)));
  };
  if (!chat) return <p role={error ? 'alert' : undefined} className="p-6 text-sm text-surface-500">{error ?? 'Loading…'}</p>;
  if (!chat.allowed) return <div className="p-6" data-testid="administrator-view"><p className="panel mx-auto mt-10 max-w-md p-6 text-sm">
    The Administrator can change everything in Nexus, so its chat opens only on the computer of Nexus. If you are there,
    open <code>http://127.0.0.1:{location.port || '80'}</code>. From another computer, use an SSH tunnel.</p></div>;
  const chosen = chat.administrator;
  if (!chosen || choosing) return <Choice chat={chat} busy={busy} error={error} onClose={chosen ? () => {setChoosing(false); setError(null);} : null}
    onChoose={(harness, model) => void act(administratorApi.choose(harness, model)).then(saved => {if (saved) setChoosing(false);})}/>;
  return <section className="flex h-full min-h-0 flex-col" aria-label="Chat with the Administrator" data-testid="administrator-view">
    <header className="flex items-center gap-3 border-b border-surface-200 px-4 py-2.5 dark:border-surface-700">
      <Face size={40}/>
      <div className="mr-auto min-w-0"><h1 className="font-semibold">Administrator</h1>
        <p className="flex min-w-0 items-center gap-1.5 text-xs text-surface-500"><HarnessIcon harness={{id: harnessId(chosen.harness), label: chosen.harness_label}} size={13}/>
          <span className="truncate">{chosen.harness_label}{chosen.model ? ` · ${chosen.model}` : ''}</span></p></div>
      <button className="btn btn-secondary" disabled={busy || working} onClick={() => setChoosing(true)} aria-label="Change harness and model"><Settings2 size={15}/><span className="hidden sm:inline">Model</span></button>
      <button className="btn btn-secondary" disabled={busy || working || !chat.messages.length} onClick={() => void act(administratorApi.newConversation())} aria-label="New conversation"><SquarePen size={15}/><span className="hidden sm:inline">New conversation</span></button>
    </header>
    <Log chat={chat} busy={busy} onDecide={(actions, allow) => void act(administratorApi.decide(actions, allow))}/>
    <div className="border-t border-surface-200 p-3 dark:border-surface-700">
      {error && <p role="alert" className="mb-2 text-sm text-red-700 dark:text-red-300">{error}</p>}
      <Composer empty={!chat.messages.length} working={working} busy={busy} onStop={() => void act(administratorApi.stop())} onSend={text => act(administratorApi.send(text))}/>
    </div>
  </section>;
}

const Face = ({size, working}: {size: number; working?: boolean}) => <span aria-hidden="true" style={{width: size, height: size}}
  className={`grid shrink-0 place-items-center rounded-full bg-surface-800 text-white dark:bg-surface-200 dark:text-surface-900 ${working ? 'motion-safe:animate-pulse' : ''}`}><UserCog size={size * .52}/></span>;

/** The only two things that the person decides about it. */
function Choice({chat, busy, error, onChoose, onClose}: {
  chat: AdministratorChat; busy: boolean; error: string | null; onChoose: (harness: string, model: string | null) => void; onClose: (() => void) | null;
}) {
  const usable = chat.harnesses.filter(item => item.supported);
  const [wanted, setWanted] = useState(chat.administrator?.harness ?? '');
  const [model, setModel] = useState(chat.administrator?.model ?? '');
  const harness = usable.find(item => item.id === wanted) ?? usable.find(item => item.available);
  const submit = (event: FormEvent) => {event.preventDefault(); if (harness) onChoose(harness.id, model.trim() || null);};
  return <div className="h-full overflow-y-auto p-6" data-testid="administrator-view"><form onSubmit={submit} className="panel mx-auto mt-4 max-w-lg space-y-4 p-6 text-sm">
    <div className="flex items-center gap-3"><Face size={44}/><div><h1 className="text-base font-semibold">Administrator</h1>
      <p className="text-surface-500">Say what you want, and it sets up Nexus: agents, permissions, policies, tags and settings.</p></div></div>
    <fieldset><legend className="font-medium">Harness</legend>
      <div className="mt-1 flex flex-wrap gap-2">{usable.map(item => <label key={item.id}
        className={`flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-2 ${harness?.id === item.id ? 'border-accent-500 bg-accent-50 dark:bg-accent-900/40' : 'border-surface-300 dark:border-surface-600'} ${item.available ? '' : 'opacity-60'}`}>
        <input type="radio" name="administrator-harness" checked={harness?.id === item.id} disabled={!item.available} onChange={() => {setWanted(item.id); setModel('');}}/>
        <HarnessIcon harness={{id: harnessId(item.id), label: item.label}} size={18}/>{item.label}{!item.available && <span className="text-xs text-surface-500">Not installed</span>}</label>)}</div>
      {!harness && <p className="mt-1 text-xs text-surface-500">Install Claude Code, Codex or Pi on this computer first.</p>}</fieldset>
    {harness?.available && <ModelChoice machine={null} harness={harness.id} label={harness.label} model={model} onModel={setModel}/>}
    <p className="text-xs text-surface-500">It has only the tools of Nexus: no terminal and no files. It does not talk with your agents. It asks you before it deletes something or gives more freedom. It uses your account of the harness.</p>
    {error && <p role="alert" className="text-red-700 dark:text-red-300">{error}</p>}
    <div className="flex justify-end gap-2">{onClose && <button type="button" className="btn btn-secondary" onClick={onClose}>Cancel</button>}
      <button className="btn btn-primary" disabled={busy || !harness?.available}>{chat.administrator ? 'Save' : 'Start'}</button></div>
  </form></div>;
}

type Decide = (actions: number[], allow: boolean) => void;

function Log({chat, busy, onDecide}: {chat: AdministratorChat; busy: boolean; onDecide: Decide}) {
  const {box, content, scrolled} = useFollowEnd(chat.messages[chat.messages.length - 1]?.id);
  const waiting = waitingActions(chat.messages), status = administratorStatus(chat);
  return <div ref={box} onScroll={scrolled} className="min-h-0 flex-1 overflow-y-auto px-4 py-4" role="log" aria-label="Messages"><div ref={content} className="space-y-3">
    {!chat.messages.length && <p className="pt-10 text-center text-sm text-surface-500">What do you want to change in Nexus?</p>}
    {chat.messages.map(message => message.author === 'person'
      ? <article key={message.id} className="flex flex-col items-end"><div className="max-w-[85%] rounded-2xl bg-accent-50 px-4 py-2 text-sm dark:bg-accent-900/40 md:max-w-[70%]">
        <p className="whitespace-pre-wrap break-words">{message.text}</p><Time message={message}/></div></article>
      : <Answer key={message.id} message={message} decidable={!busy && !chat.working} onDecide={onDecide}/>)}
    {(status || waiting.length > 1) && <div className="flex flex-wrap items-center gap-3 text-sm text-surface-500">
      {chat.working && <Face size={28} working/>}<p role="status">{status}</p>
      {waiting.length > 1 && !chat.working && <><button className="btn btn-primary" disabled={busy} onClick={() => onDecide(waiting.map(item => item.id), true)}>Allow all {waiting.length}</button>
        <button className="btn btn-secondary" disabled={busy} onClick={() => onDecide(waiting.map(item => item.id), false)}>Refuse all</button></>}</div>}
  </div></div>;
}

const Time = ({message}: {message: AdministratorMessage}) => <div className="mt-1 flex items-center gap-1 text-[11px] text-surface-500 dark:text-surface-400">{conversationLabel(message.created_at)}
  {message.author !== 'person' && message.text && <CopyMessageButton text={message.text}/>}</div>;

function Answer({message, decidable, onDecide}: {message: AdministratorMessage; decidable: boolean; onDecide: Decide}) {
  const text = message.text || (message.state === 'stopped' ? 'You stopped this.' : '');
  if (!text && !message.actions.length) return null;
  return <article className="flex gap-3"><Face size={32}/>
    <div className="min-w-0 max-w-[85%] flex-1 space-y-2 md:max-w-[70%]">
      {message.actions.length > 0 && <ul className="space-y-1.5" aria-label="Changes">{message.actions.map(action => <Change key={action.id} action={action} decidable={decidable} onDecide={onDecide}/>)}</ul>}
      {text && <div className={`w-fit max-w-full rounded-2xl rounded-tl-md px-4 py-2 text-sm ${message.state === 'failed' ? 'bg-red-50 text-red-800 dark:bg-red-900/30 dark:text-red-200' : 'bg-surface-100 dark:bg-surface-800'}`}>
        <Markdown text={text}/><Time message={message}/></div>}
    </div></article>;
}

const STATES = {
  waiting: {icon: CircleAlert, tone: 'text-amber-600 dark:text-amber-400', label: 'Waits for you'}, running: {icon: LoaderCircle, tone: 'text-surface-500 motion-safe:animate-spin', label: 'In progress'},
  done: {icon: Check, tone: 'text-green-600 dark:text-green-400', label: 'Done'}, failed: {icon: CircleAlert, tone: 'text-red-600 dark:text-red-400', label: 'Failed'},
  refused: {icon: CircleSlash, tone: 'text-surface-400', label: 'Refused'},
} as const;

/** One change. Nexus wrote every word of it, so the person reads what really happens. */
function Change({action, decidable, onDecide}: {action: AdministratorAction; decidable: boolean; onDecide: Decide}) {
  const {icon: Icon, tone, label} = STATES[action.state], waits = action.state === 'waiting';
  const details = action.details.length > 0 && <dl className="mt-1.5 grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-0.5 text-xs">{action.details.map((item, index) =>
    <div key={index} className="contents"><dt className="text-surface-500">{item.name}</dt><dd className="whitespace-pre-wrap break-words">{item.value}</dd></div>)}</dl>;
  const title = <><Icon size={16} className={`shrink-0 ${tone}`} aria-hidden="true"/><span className="min-w-0 break-words font-medium">{action.title}</span><span className={waits ? 'sr-only' : 'ml-auto pl-3 text-xs text-surface-500'}>{label}</span></>;
  if (waits) return <li className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-sm dark:border-amber-700 dark:bg-amber-900/20" data-action={action.id}>
    <p className="flex items-center gap-2">{title}</p><p className="mt-1 text-xs">{action.reason}</p>{details}
    <div className="mt-3 flex gap-2"><button className="btn btn-primary" disabled={!decidable} onClick={() => onDecide([action.id], true)}>Allow</button>
      <button className="btn btn-secondary" disabled={!decidable} onClick={() => onDecide([action.id], false)}>Refuse</button></div></li>;
  const problem = action.problem && <p className="mt-1 text-xs text-red-700 dark:text-red-300">{action.problem}</p>;
  return <li className="rounded-lg border border-surface-200 px-3 py-2 text-sm dark:border-surface-700" data-action={action.id}>
    {details ? <details className="group"><summary className="flex cursor-pointer list-none items-center gap-2 [&::-webkit-details-marker]:hidden">{title}
      <ChevronRight size={14} className="shrink-0 text-surface-400 transition-transform group-open:rotate-90" aria-hidden="true"/></summary>{details}</details>
      : <p className="flex items-center gap-2">{title}</p>}{problem}</li>;
}

function Composer({empty, working, busy, onSend, onStop}: {empty: boolean; working: boolean; busy: boolean; onSend: (text: string) => Promise<boolean>; onStop: () => void}) {
  const [text, setText] = useState('');
  const field = useRef<HTMLTextAreaElement>(null);
  const submit = (event?: FormEvent) => {
    event?.preventDefault();
    const body = text.trim();
    if (!body || busy || working) return;
    setText('');
    void onSend(body).then(sent => {if (!sent) setText(value => value || body);});
  };
  return <form onSubmit={submit}>
    {empty && <div className="mb-2 flex flex-wrap gap-2">{IDEAS.map(idea => <button key={idea} type="button" onClick={() => {setText(idea); field.current?.focus();}}
      className="rounded-full border border-surface-300 px-3 py-1 text-xs hover:bg-surface-100 dark:border-surface-600 dark:hover:bg-surface-800">{idea}</button>)}</div>}
    <div className="flex items-end gap-2">
      <textarea ref={field} aria-label="Message to the Administrator" rows={2} value={text} onChange={event => setText(event.target.value)} placeholder="Say what you want to change…" autoFocus
        onKeyDown={event => {if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {event.preventDefault(); submit();}}}
        className="max-h-48 min-h-11 flex-1 resize-y rounded-lg border border-surface-300 bg-white px-3 py-2 text-sm dark:border-surface-600 dark:bg-surface-800"/>
      {working ? <button type="button" className="btn btn-secondary" disabled={busy} onClick={onStop}><Square size={14}/>Stop</button>
        : <button className="btn btn-primary" disabled={busy || !text.trim()}><SendHorizontal size={15}/>Send</button>}</div>
  </form>;
}
