import {useCallback, useEffect, useRef, useState, type FormEvent, type RefObject} from 'react';
import {Globe, House, Pencil, Smartphone, Trash2, TriangleAlert} from 'lucide-react';
import {ApiError} from '../api';
import {ConnectPhone} from '../components/ConnectPhone';
import {CopyMessageButton} from '../components/CopyMessageButton';
import {AgentActionModal, AgentModalFooter, ModalCancelButton} from '../components/AgentActionModal';
import {OpenAtNexus} from '../components/OpenAtNexus';
import {ICON, useChange} from '../components/OtherComputers';
import {isLoginPage, phoneModel, phoneState, saidWhy, serverFails} from '../phones';
import {phonesApi, type Phone, type PhoneList, type PhoneServer, type PhoneSignIn} from '../phonesApi';

const TUNNEL = 'https://github.com/OktoLabsAI/okto-nexus/blob/main/docs/guide/settings.md#use-everything-also-from-another-network';

/** Phones have the power of the person at this computer, so only this computer manages them. */
export function PhonesView({onSettings, onOff}: {onSettings: () => void; onOff: () => void}) {
  const [data, setData] = useState<PhoneList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [elsewhere, setElsewhere] = useState(false);
  const [panel, setPanel] = useState<{kind: 'connect'} | {kind: 'rename' | 'remove'; phone: Phone} | null>(null);
  const request = useRef(0), connect = useRef<HTMLButtonElement>(null);
  const load = useCallback(() => {
    const id = ++request.current;
    return phonesApi.list().then(value => {if (id === request.current) {setData(value); setError(null); setElsewhere(false);}}).catch(reason => {
      if (id !== request.current) return;
      if (reason instanceof ApiError && reason.status === 403) setElsewhere(true); else setError(saidWhy(reason));
    });
  }, []);
  // Somebody switched it off in another window, and the menu does not know that yet.
  const off = data?.enabled === false;
  useEffect(() => {if (off) onOff();}, [off, onOff]);
  const soon = data?.server?.state === 'connecting' || data?.sign_in?.connection === 'connecting';
  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(), soon ? 1500 : 10_000);
    return () => {window.clearInterval(timer); request.current++;};
  }, [load, soon]);
  const fails = (reason: unknown) => setError(saidWhy(reason));
  const tryServer = () => phonesApi.tryServer().then(load, fails), signOut = () => phonesApi.signOut().then(load, fails);
  const signIn = async () => {
    try {
      const {address} = await phonesApi.signIn();
      if (address && isLoginPage(address)) {
        window.history.replaceState(null, '', '#phones');  // For "Back" on the login page.
        window.location.assign(address);
        return true;
      }
      await load();
    } catch (reason) {fails(reason);}
    return false;
  };
  if (elsewhere) return <PhonesElsewhere/>;
  // The first phone and the last one change the page, and the button that opened the window can be gone.
  const close = () => {setPanel(null); void load().then(() => requestAnimationFrame(() => {if (document.activeElement === document.body) connect.current?.focus({preventScroll: true});}));};
  return <div className="h-full overflow-y-auto p-4 md:p-6" data-testid="phones-view"><div className="max-w-4xl">
    <PhonesPage data={data} error={error} connecting={panel?.kind === 'connect'} connectRef={connect} onLoad={() => void load()} onSettings={onSettings} onConnect={() => setPanel({kind: 'connect'})}
      onTryServer={tryServer} onSignIn={signIn} onSignOut={signOut} onPhone={(kind, phone) => setPanel({kind, phone})}/>
    {panel?.kind === 'connect' && <ConnectPhone onClose={close} onChanged={() => void load()}/>}
    {panel?.kind === 'rename' && <Rename phone={panel.phone} onClose={() => setPanel(null)} onDone={close}/>}
    {panel?.kind === 'remove' && <Remove phone={panel.phone} onClose={() => setPanel(null)} onDone={close}/>}</div></div>;
}

export const PhonesElsewhere = () => <div className="p-6" data-testid="phones-view"><p className="panel mx-auto mt-10 max-w-md p-6 text-sm">
  Phones and the sign-in are only available on the computer of Nexus. <OpenAtNexus/> <a className={LINK} href={TUNNEL} target="_blank" rel="noreferrer">See how to open it from here.</a></p></div>;

export function PhonesPage({data, error, connecting, connectRef, onLoad, onSettings, onConnect, onTryServer, onSignIn, onSignOut, onPhone}: {
  data: PhoneList | null; error: string | null; connecting: boolean; connectRef?: RefObject<HTMLButtonElement>; onLoad: () => void; onSettings: () => void; onConnect: () => void;
  onTryServer: () => Promise<unknown>; onSignIn: () => Promise<boolean>; onSignOut: () => Promise<unknown>; onPhone: (kind: 'rename' | 'remove', phone: Phone) => void;
}) {
  const phones = data?.phones ?? [], connect = <button ref={connectRef} className="btn btn-primary" onClick={onConnect}><Smartphone size={15}/>Connect a phone</button>;
  return <>
    <header className="mb-5 flex flex-wrap items-center gap-3">
      <div className="mr-auto min-w-0 flex-1 basis-72"><h1 className="font-display text-lg font-semibold">Phones</h1>
        <p className="text-sm text-surface-500 dark:text-surface-400">Use the Okto Nexus app to see your agents, write to them and open their terminals from your phone.</p></div>
      {phones.length > 0 && connect}
    </header>
    {error && <p role="alert" className="mb-4 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-800 dark:bg-red-900/30 dark:text-red-200">{error}
      <button className="btn btn-secondary ml-3" onClick={onLoad}>Try again</button></p>}
    {!data && !error && <p className="text-sm text-surface-500 dark:text-surface-400">Loading…</p>}
    {data && !data.enabled && <p className="panel p-4 text-sm">The mobile app is off. To use it, enable it in <ToSettings onOpen={onSettings}/>.</p>}
    {data?.problem && <p role="alert" className="mb-4 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-800 dark:bg-red-900/30 dark:text-red-200">{data.problem} Nexus tries again by itself.</p>}
    {!connecting && data?.pending && <p role="status" className="mb-4 flex flex-wrap items-center gap-3 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:bg-amber-900/30 dark:text-amber-100">
      <span className="mr-auto"><b>{data.pending.name}</b> wants to connect to this Nexus.</span><button className="btn btn-secondary" onClick={onConnect}>Review</button></p>}
    {data?.server && <Server server={data.server} onTry={onTryServer}/>}
    {data?.sign_in && <Account account={data.sign_in} onTry={onTryServer} onSignIn={onSignIn} onSignOut={onSignOut}/>}
    {data?.enabled && !phones.length && <div className="panel mx-auto mt-10 max-w-md p-8 text-center">
      <Smartphone size={44} strokeWidth={1.5} className="mx-auto mb-3 text-accent-600 dark:text-accent-400" aria-hidden="true"/>
      <h2 className="font-semibold">Connect your first phone</h2>
      <p className="mb-5 mt-1 text-sm text-surface-500 dark:text-surface-400">You need the Okto Nexus app on the phone. It scans a QR code from this screen, and then you compare six characters.</p>{connect}</div>}
    {phones.length > 0 && <ul className="panel divide-y divide-surface-200 dark:divide-surface-700" aria-label="Connected phones" data-testid="phone-list">{phones.map(phone => <li key={phone.id} className="flex items-center gap-3 px-4 py-3">
      <Smartphone size={26} className={phone.online ? 'shrink-0 text-emerald-600 dark:text-emerald-400' : 'shrink-0 text-surface-400'} aria-hidden="true"/>
      <div className="mr-auto min-w-0"><p className="truncate text-sm font-medium">{phone.name} <span className="font-normal text-surface-500 dark:text-surface-400">{phoneModel(phone)}</span></p>
        <p className={`text-xs ${phone.online ? 'text-emerald-700 dark:text-emerald-400' : 'text-surface-500 dark:text-surface-400'}`}>{phoneState(phone)}</p>
        {phone.open_at_home && <p className="text-xs text-surface-600 dark:text-surface-300">Open the app once at home, so that it also works away from home.</p>}</div>
      <button className={ICON} aria-label={`Rename ${phone.name}`} title="Rename" onClick={() => onPhone('rename', phone)}><Pencil size={15}/></button>
      <button className={ICON} aria-label={`Remove ${phone.name}`} title="Remove" onClick={() => onPhone('remove', phone)}><Trash2 size={15}/></button></li>)}</ul>}
  </>;
}

const LINK = 'text-accent-700 underline hover:no-underline focus-visible:ring-2 focus-visible:ring-accent-500 dark:text-accent-300';
const ToSettings = ({onOpen}: {onOpen: () => void}) => <button type="button" className={LINK} onClick={onOpen}>System settings</button>;

/** Where the app works, and with whose account it also works away from home. */
function Account({account, onTry, onSignIn, onSignOut}: {account: PhoneSignIn; onTry: () => Promise<unknown>; onSignIn: () => Promise<boolean>; onSignOut: () => Promise<unknown>}) {
  const [busy, setBusy] = useState<'in' | 'out' | 'try' | null>(null), signedIn = account.state === 'in', [asked, setAsked] = useState(false);
  const Icon = account.problem ? TriangleAlert : signedIn ? Globe : House, trying = busy === 'try' || asked && account.connection === 'connecting';
  // The browser can show this page again as it was, after "Back" on the login page.
  useEffect(() => {
    const again = (event: PageTransitionEvent) => {if (event.persisted) setBusy(null);};
    window.addEventListener('pageshow', again);
    return () => window.removeEventListener('pageshow', again);
  }, []);
  const signIn = async () => {setBusy('in'); if (!await onSignIn()) setBusy(null);};
  const run = (name: 'out' | 'try', work: () => Promise<unknown>) => {setBusy(name); void work().finally(() => setBusy(null));};
  // They stay while Nexus works, so that the keyboard keeps its place.
  const button = (label: string, now: string, on: boolean, act: () => void) =>
    <button className={`btn btn-secondary shrink-0 ${on ? 'opacity-50' : ''}`} aria-disabled={on || !!busy} onClick={() => {if (!on && !busy) act();}}>{on ? now : label}</button>;
  return <section aria-label="Away from home" className="panel mb-4 flex flex-wrap items-start gap-3 px-4 py-3 text-sm" data-testid="phone-sign-in" data-state={account.state} data-connection={account.connection}>
    <Icon size={18} className={`mt-0.5 shrink-0 ${account.problem ? 'text-amber-600 dark:text-amber-400' : account.works ? 'text-emerald-600 dark:text-emerald-400' : 'text-surface-500 dark:text-surface-400'}`} aria-hidden="true"/>
    <div className="min-w-0 flex-1 basis-56 space-y-1"><p role="status" className="break-words">{account.text}</p>
      {account.failed && <p role="alert" className="break-words text-amber-800 dark:text-amber-200">{account.failed}</p>}</div>
    {account.state !== 'none' && <div className="ml-auto flex flex-wrap justify-end gap-2">
      {signedIn && (account.button === 'try_again' || trying) && button('Try again', 'Trying…', trying, () => {setAsked(true); run('try', onTry);})}
      {account.button === 'use_here' && button('Use this computer too', 'Opening…', busy === 'in', () => void signIn())}
      {signedIn || busy === 'out' ? button('Sign out', 'Signing out…', busy === 'out', () => run('out', onSignOut)) : button('Sign in', 'Opening…', busy === 'in', () => void signIn())}</div>}
  </section>;
}

/** Only people with an own server see it. They need the number for its guest list. */
function Server({server, onTry}: {server: PhoneServer; onTry: () => Promise<unknown>}) {
  const [asked, setAsked] = useState(false), fails = serverFails(server), trying = asked && server.state === 'connecting';
  const Icon = fails ? TriangleAlert : Globe;
  const number = server.computer && <p className={`flex flex-wrap items-center gap-x-2 gap-y-1 ${server.state === 'unknown' ? 'py-1' : 'text-xs text-surface-500 dark:text-surface-400'}`}>{server.state === 'unknown' ? '' : 'Number of this computer:'}
    <code className={`break-all font-mono ${server.state === 'unknown' ? 'rounded-lg bg-surface-100 px-2 py-1 text-sm dark:bg-surface-900 sm:text-base' : ''}`} data-testid="computer-number">{server.computer}</code>
    <CopyMessageButton text={server.computer} item="number"/></p>;
  return <section aria-label="Away from home" className="panel mb-4 flex flex-wrap items-start gap-3 px-4 py-3 text-sm" data-testid="phone-server" data-state={server.state}>
    <Icon size={18} className={`mt-0.5 shrink-0 ${fails ? 'text-amber-600 dark:text-amber-400' : server.state === 'connected' ? 'text-emerald-600 dark:text-emerald-400' : 'text-surface-500 dark:text-surface-400'}`} aria-hidden="true"/>
    <div className="min-w-0 flex-1 basis-56 space-y-1">
      <p role="status">{server.text}</p>
      {server.state === 'unknown' && number}
      {server.state === 'no_answer' && server.reason && <p className="text-surface-600 dark:text-surface-300">{server.reason}</p>}
      {server.state === 'connected' && <p className="text-surface-600 dark:text-surface-300">The app also works away from home.</p>}
      {fails && <p className="text-surface-600 dark:text-surface-300">{server.state === 'unknown' && 'When the server knows it, select Try again. '}At home, the app works without this server.</p>}
      {server.state !== 'unknown' && number}
    </div>
    {/* It stays while Nexus tries, so that the keyboard keeps its place. */}
    {(fails || trying) && <button className={`btn btn-secondary ml-auto shrink-0 ${trying ? 'opacity-50' : ''}`} aria-disabled={trying} onClick={() => {if (!trying) {setAsked(true); void onTry();}}}>{trying ? 'Trying…' : 'Try again'}</button>}
  </section>;
}

interface PanelProps {phone: Phone; onClose: () => void; onDone: () => void}
function Rename({phone, onClose, onDone}: PanelProps) {
  const [name, setName] = useState(phone.name), {busy, run, problem} = useChange(onDone), next = name.trim();
  const submit = (event: FormEvent) => {event.preventDefault(); if (next && next !== phone.name) run(phonesApi.rename(phone.id, next));};
  return <AgentActionModal title={`Rename ${phone.name}`} compact onClose={onClose} busy={busy} expandable={false}>
    <form id="rename-phone" onSubmit={submit}><label className="block text-sm font-medium">Name
      <input className="mt-1 w-full rounded-lg border border-surface-300 bg-white px-3 py-2 text-sm dark:border-surface-600 dark:bg-surface-800" value={name}
        onChange={event => setName(event.target.value)} maxLength={60} spellCheck={false} autoFocus/></label>{problem}</form>
    <AgentModalFooter><ModalCancelButton onClose={onClose}/><button type="submit" form="rename-phone" className="btn btn-primary" disabled={busy || !next || next === phone.name}>Save</button></AgentModalFooter>
  </AgentActionModal>;
}

function Remove({phone, onClose, onDone}: PanelProps) {
  const {busy, run, problem} = useChange(onDone);
  return <AgentActionModal title={`Remove ${phone.name}?`} compact onClose={onClose} busy={busy} expandable={false}>
    <p className="text-sm">The phone loses its access at once. Its app deletes the data of this computer the next time it reaches this Nexus. To use the phone again, connect it with a new QR code.</p>{problem}
    <AgentModalFooter><ModalCancelButton onClose={onClose}/><button className="btn btn-danger" disabled={busy} onClick={() => run(phonesApi.remove(phone.id))}>Remove</button></AgentModalFooter>
  </AgentActionModal>;
}
