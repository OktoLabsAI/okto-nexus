import {useEffect, useState} from 'react';
import {agentConsoleApi, type ConsoleModels} from '../agentConsoleApi';
import {modelGroups, thinkingLabel, thinkingLevels} from '../agentConsolePresentation';

const FIELD = 'mt-1 w-full rounded-lg border border-surface-300 bg-white px-3 py-2 text-sm dark:border-surface-600 dark:bg-surface-800';
const OTHER = '\u0000other';

/** Model and thinking, with the choices that the installed harness gives now. Without ``onThinking`` there is only the model. */
export function ModelChoice({machine, harness, label, model, thinking = '', onModel, onThinking}: {
  machine: string | null; harness: string; label: string; model: string; thinking?: string; onModel: (value: string) => void; onThinking?: (value: string) => void;
}) {
  const [offer, setOffer] = useState<ConsoleModels | null>(null);
  const [failed, setFailed] = useState(false);
  const [typing, setTyping] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    setOffer(null); setFailed(false); setTyping(false);
    agentConsoleApi.models(machine, harness, controller.signal).then(setOffer).catch(() => {if (!controller.signal.aborted) setFailed(true);});
    return () => controller.abort();
  }, [machine, harness]);
  const known = offer?.models.find(item => item.id === model);
  const levels = onThinking ? thinkingLevels(offer, model, thinking) : [];
  const choose = (value: string) => {
    setTyping(value === OTHER);
    const next = value === OTHER ? '' : value;
    onModel(next);
    if (value !== OTHER && !thinkingLevels(offer, next, '').includes(thinking)) onThinking?.('');
  };
  const text = <input className={FIELD} aria-label="Model name" value={model} onChange={event => onModel(event.target.value)} placeholder="Harness default" spellCheck={false}/>;
  return <>
    <div><label className="block font-medium">Model
      {failed ? text : <select aria-label="Model" className={FIELD} disabled={!offer} value={typing ? OTHER : model} onChange={event => choose(event.target.value)}>
        <option value="">{offer ? 'Harness default' : `Reading the models of ${label}…`}</option>
        {offer && model && !known && !typing && <option value={model}>{model}</option>}
        {offer && modelGroups(offer.models).map(([group, models]) => group
          ? <optgroup key={group} label={group}>{models.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</optgroup>
          : models.map(item => <option key={item.id} value={item.id}>{item.name}</option>))}
        {offer && <option value={OTHER}>Another model…</option>}</select>}</label>
      {typing && !failed && text}
      {failed ? <p className="mt-1 text-xs text-surface-500">{label} did not list its models. Type a name, or leave it empty.</p>
        : known?.description && <p className="mt-1 text-xs text-surface-500">{known.description}</p>}</div>
    {levels.length > 0 && <label className="block font-medium">Thinking
      <select aria-label="Thinking" className={FIELD} value={thinking} onChange={event => onThinking?.(event.target.value)}>
        <option value="">Harness default</option>
        {levels.map(level => <option key={level} value={level}>{thinkingLabel(level)}</option>)}</select></label>}
  </>;
}
