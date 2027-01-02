import {useEffect, useId, useState, type ReactNode} from 'react';
import {agentConsoleApi, type ConsoleAgent, type HarnessHistory} from '../agentConsoleApi';
import {firstHistory, offeredHistory, type HistoryOption} from '../harnessHistory';

/** `undefined` while Nexus counts the messages. `null` when this Nexus does not have the choice. */
type Choice = HarnessHistory | null | undefined;

/** What an agent takes along to another harness: the messages of its chat, or nothing. */
export function HarnessHistoryChoice({agent, history, onChoose}: {agent: ConsoleAgent; history: Choice; onChoose: (history: Choice) => void}) {
  const id = useId();
  const [options, setOptions] = useState<HistoryOption[]>([]);
  // The size stays when the person looks at the other option.
  const [size, setSize] = useState<HarnessHistory>('none');
  useEffect(() => {
    const controller = new AbortController();
    onChoose(undefined);
    void offeredHistory(agentConsoleApi.history(agent.agent_id, controller.signal)).then(offer => {
      if (controller.signal.aborted) return;
      if (!offer) {onChoose(null); return;}
      const first = firstHistory(offer);
      setOptions(offer); setSize(first); onChoose(first);
    });
    return () => controller.abort();
  }, [agent.agent_id]);
  if (history === null) return null;
  const take = history !== 'none';
  return <fieldset className="min-w-0" data-testid="history-choice"><legend className="font-medium">Conversation</legend>
    {history === undefined ? <p className="mt-1 text-surface-500">Counting the messages…</p>
      : !options.length ? <p className="mt-1 text-surface-500">There is nothing to take along yet, so the new harness starts with a new conversation.</p>
      : <div className="mt-1 space-y-2"><Option id={`${id}take`} group={id} title="Take the history along" chosen={take} onChoose={() => onChoose(size)}
        text="The new harness reads the messages of this chat before its first answer." more={options.length === 1 ? options[0].label : undefined}>
        {options.length > 1 && <div className="px-3 pb-3"><select aria-label="How much of the history" disabled={!take} value={size}
            className="w-full rounded-lg border border-surface-300 bg-white px-3 py-2 text-sm disabled:opacity-60 dark:border-surface-600 dark:bg-surface-800"
            onChange={event => {const next = event.target.value as HarnessHistory; setSize(next); onChoose(next);}}>
            {options.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}</select></div>}</Option>
      <Option id={`${id}start`} group={id} title="Start without the history" chosen={!take} onChoose={() => onChoose('none')}
        text="The agent knows only its instructions. You still see the earlier messages in the chat."/></div>}
    {history !== undefined && (options.length > 0 || agent.conversations.length > 0) && <p className="mt-2 text-xs text-surface-500">
      What was written only in the terminal does not go along. The conversation in {agent.harness_label} stays saved.</p>}
  </fieldset>;
}

/** A screen reader says the title as the name, and the rest after it. */
function Option({id, group, title, text, more, chosen, onChoose, children}: {
  id: string; group: string; title: string; text: string; more?: string; chosen: boolean; onChoose: () => void; children?: ReactNode;
}) {
  return <div className={`rounded-lg border ${chosen ? 'border-accent-500 bg-accent-50 dark:bg-accent-900/40' : 'border-surface-300 dark:border-surface-600'}`}>
    <label className="flex cursor-pointer items-start gap-2 px-3 py-2">
      <input type="radio" name={group} className="mt-1" checked={chosen} onChange={onChoose} aria-labelledby={id} aria-describedby={`${id}-text`}/>
      <span><span id={id} className="font-medium">{title}</span>
        <span id={`${id}-text`} className="block text-xs text-surface-500">{text}{more && <span className="mt-1 block text-surface-800 dark:text-surface-100">{more}</span>}</span></span></label>
    {children}</div>;
}
