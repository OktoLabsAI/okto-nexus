import {useCallback, useEffect, useRef, useState, type RefObject} from 'react';
import {Check, House} from 'lucide-react';
import {codeMinutes, connectStep, GONE, phoneModel, phonePlace, saidWhy, type ConnectStep} from '../phones';
import {phonesApi, type PendingPhone, type PhoneList} from '../phonesApi';
import {AgentActionModal, AgentModalFooter, ModalCancelButton} from './AgentActionModal';
import {QrPicture} from './QrPicture';

/** Nexus shows a QR code, the phone reads it, and both screens show one code. */
export function ConnectPhone({onClose, onChanged}: {onClose: () => void; onChanged: () => void}) {
  const [list, setList] = useState<PhoneList | null>(null);
  const [qr, setQr] = useState<string | null>(null);
  const [gone, setGone] = useState(0);
  const [work, setWork] = useState<'code' | 'answer' | null>('code');
  const [decided, setDecided] = useState<{as: 'allowed' | 'refused'; name: string} | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [silent, setSilent] = useState<string | null>(null);
  const changed = useRef(onChanged); changed.current = onChanged;
  const waited = useRef(false), headline = useRef<HTMLParagraphElement>(null);

  const newCode = useCallback(async (signal?: AbortSignal) => {
    setWork('code'); setError(null); setSilent(null); setQr(null); setGone(0); setDecided(null); waited.current = false;
    setList(value => value && {...value, pending: null});
    try {
      const made = await phonesApi.connect(signal), now = await phonesApi.list(signal);
      setQr(made.qr); setList(now);
    } catch (reason) {if (!signal?.aborted) setError(saidWhy(reason));} finally {if (!signal?.aborted) setWork(null);}
  }, []);
  // A new code would send a phone away that already waits.
  useEffect(() => {
    const abort = new AbortController();
    phonesApi.list(abort.signal).then(value => {
      setList(value);
      if (!value.pending) return newCode(abort.signal);
      waited.current = true; setWork(null);
    }).catch(reason => {if (!abort.signal.aborted) {setError(saidWhy(reason)); setWork(null);}});
    return () => abort.abort();
  }, [newCode]);

  const watching = !!list && !work && !decided;
  useEffect(() => {
    if (!watching) return;
    const abort = new AbortController();
    let timer = 0;
    const look = () => phonesApi.list(abort.signal).then(value => {
      waited.current ||= !!value.pending;
      setList(value); setSilent(null); setGone(count => value.pending ? 0 : waited.current ? GONE : value.expects_seconds > 0 ? 0 : count + 1);
    }).catch(reason => {if (!abort.signal.aborted) setSilent(saidWhy(reason));}).finally(() => {if (!abort.signal.aborted) later();});
    const later = () => {timer = window.setTimeout(() => void look(), 1500);};
    later();
    return () => {window.clearTimeout(timer); abort.abort();};
  }, [watching]);

  const decide = async (phone: PendingPhone, allow: boolean) => {
    setWork('answer'); setError(null);
    try {
      await phonesApi.decide(phone.id, allow);
      setDecided({as: allow ? 'allowed' : 'refused', name: phone.name}); changed.current();
    } catch (reason) {setError(saidWhy(reason));}
    setWork(null);
  };

  const step = connectStep({list, qr, gone, failed: !!error, decided: decided?.as ?? null});
  // The button that led here is gone, and with it the place of the keyboard.
  useEffect(() => {if (!document.activeElement || document.activeElement === document.body) headline.current?.focus();}, [step]);
  return <AgentActionModal title="Connect a phone" onClose={onClose} busy={work === 'answer'} compact="picture" expandable={false} guardChanges={false} testId="connect-phone">
    <ConnectSteps step={step} list={list} qr={qr} name={decided?.name} busy={!!work} failure={error ?? silent} headline={headline} onDecide={(phone, allow) => void decide(phone, allow)} onNewCode={() => void newCode()}/>
    <AgentModalFooter>{step === 'allowed' ? <button type="button" className="btn btn-primary" onClick={onClose}>Done</button> : <ModalCancelButton onClose={onClose}>Close</ModalCancelButton>}</AgentModalFooter>
  </AgentActionModal>;
}

export function ConnectSteps({step, list, qr, name, busy, failure, headline, onDecide, onNewCode}: {
  step: ConnectStep; list: PhoneList | null; qr: string | null; name?: string; busy: boolean; failure: string | null; headline?: RefObject<HTMLParagraphElement>;
  onDecide: (phone: PendingPhone, allow: boolean) => void; onNewCode: () => void;
}) {
  const pending = list?.pending, account = list?.sign_in;
  return <div className="space-y-4 text-sm">
    <p ref={headline} role="status" tabIndex={-1} className="text-base font-medium outline-none" data-testid="connect-phone-step">
      {step === 'allowed' && <Check size={20} className="mr-2 inline text-emerald-600 dark:text-emerald-400" aria-hidden="true"/>}
      {headlineOf(step, name ?? pending?.name)}{step === 'compare' && pending && <span className="sr-only">. The characters are {[...plain(pending.code)].join(' ')}.</span>}</p>
    {(step === 'opening' || step === 'scan') && account && account.state !== 'in' && <p className="flex items-start gap-2 rounded-lg bg-surface-100 px-3 py-2 dark:bg-surface-800" data-testid="local-only">
      <House size={16} className="mt-0.5 shrink-0 text-surface-500 dark:text-surface-400" aria-hidden="true"/><span>{account.text}</span></p>}
    {step === 'scan' && qr && list && <div className="grid items-start gap-5 sm:grid-cols-[auto_minmax(0,1fr)]">
      <div className="order-last mx-auto sm:order-first"><QrPicture text={qr} label="QR code for the Okto Nexus app"/></div>
      <div className="space-y-3">
        <ol className="list-decimal space-y-2 pl-5 marker:font-medium">
          <li>Open the <b>Okto Nexus</b> app on the phone. {phonePlace(list)}</li>
          <li>Select <b>Scan the code</b> there and point the camera at this picture.</li>
          <li>Come back here. Both screens then show the same six characters.</li></ol>
        <p className="text-surface-500 dark:text-surface-400">{codeMinutes(list.expects_seconds)}</p>
        <details className="text-surface-500 dark:text-surface-400"><summary className="cursor-pointer">The phone does not find this computer</summary>
          <p className="mt-1">A guest network often separates its devices, so use another one. A firewall on this computer must allow port {list.port}.</p></details></div></div>}
    {step === 'compare' && pending && <section className="rounded-xl border border-surface-300 p-4 dark:border-surface-600" data-testid="pending-phone">
      <Code code={pending.code}/>
      <p className="mt-4">Allow it only when the phone shows the same six characters. If they are different, refuse it.</p>
      <p className="mt-1 text-surface-600 dark:text-surface-300">An allowed phone can do what you can do here, also use terminals. So allow only your own phone.{phoneModel(pending) && ` This one is a ${phoneModel(pending)}.`}</p>
      <div className="mt-4 flex justify-end gap-2"><button type="button" className="btn btn-secondary" disabled={busy} onClick={() => onDecide(pending, false)}>Refuse</button>
        <button type="button" className="btn btn-primary" disabled={busy} onClick={() => onDecide(pending, true)}>Allow</button></div></section>}
    {step === 'over' && <p>A code works once, and for 10 minutes. Make a new one to connect the phone.</p>}
    {step === 'allowed' && <p>Continue in the app. The phone is now in the list, where you can also rename or remove it.</p>}
    {step === 'refused' && <p>It has no access. If the characters were different, somebody could be between the phone and this computer. Then try again in a network that you trust.</p>}
    {failure && <p role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-red-800 dark:bg-red-900/30 dark:text-red-200">{failure}</p>}
    {(step === 'over' || step === 'refused' || step === 'failed') && <button type="button" className="btn btn-primary" onClick={onNewCode}>{step === 'failed' ? 'Try again' : 'New QR code'}</button>}
  </div>;
}

function headlineOf(step: ConnectStep, name = 'The phone'): string {
  switch (step) {
    case 'opening': return 'Making the QR code…';
    case 'scan': return 'Scan this code with the phone';
    case 'compare': return `${name} wants to connect`;
    case 'over': return 'This QR code does not work any more';
    case 'allowed': return `${name} can now use this Nexus`;
    case 'refused': return `You refused ${name}`;
    case 'failed': return 'Nexus cannot connect a phone now';
  }
}

const plain = (code: string): string => code.replace('-', '');
/** The app shows the same boxes. */
const Code = ({code}: {code: string}) => <p aria-hidden="true" className="flex justify-center gap-1.5 font-mono text-2xl font-semibold sm:text-3xl" data-testid="phone-code">
  {[...plain(code)].map((letter, index) => <span key={index} className={`grid h-14 w-11 place-items-center rounded-lg border border-surface-300 bg-surface-50 dark:border-surface-600 dark:bg-surface-800 ${index === 3 ? 'ml-2' : ''}`}>{letter}</span>)}</p>;
