import {useEffect, useRef, useState, type FormEvent} from 'react';
import {AgentActionModal, AgentModalFooter, ModalCancelButton} from './AgentActionModal';
import {Markdown} from './Markdown';
import {agentConsoleApi, type ConsoleAgent} from '../agentConsoleApi';

const POLL_MS = 1000;

/** One question without the terminal. The answer also arrives in Conversations. */
export function AgentQuestion({agent, onClose, onChanged}: {agent: ConsoleAgent; onClose: () => void; onChanged: () => void}) {
  const [text, setText] = useState('');
  const [stateless, setStateless] = useState(false);
  const [question, setQuestion] = useState<string | null>(null);
  const [status, setStatus] = useState<string | null>(null);
  const [answer, setAnswer] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const stop = useRef(() => {});
  useEffect(() => () => stop.current(), []);
  const follow = (messageId: string) => {
    const controller = new AbortController();
    let timer = 0;
    stop.current = () => {controller.abort(); window.clearTimeout(timer);};
    const read = () => {
      agentConsoleApi.answer(agent.agent_id, messageId, controller.signal).then(result => {
        if (result.state === 'waiting' || result.state === 'running') {
          setStatus(result.state === 'running' ? `${agent.name} is working…` : agent.open_conversation && !stateless
            ? 'The answer starts when you close the terminal of this agent.' : 'Waiting for the agent…');
          timer = window.setTimeout(read, POLL_MS);
          return;
        }
        setStatus(null); onChanged();
        setAnswer(result.answer ?? 'The agent finished without an answer.');
      }).catch(reason => {if (!controller.signal.aborted) {setStatus(null); setError((reason as Error).message);}});
    };
    read();
  };
  const submit = (event: FormEvent) => {
    event.preventDefault();
    stop.current();
    setError(null); setAnswer(null); setQuestion(text.trim()); setStatus('Sending…');
    agentConsoleApi.ask(agent.agent_id, text.trim(), stateless).then(result => {
      setText(''); onChanged();
      if (result.message_id) follow(result.message_id);
      else setStatus('This message needs an approval first.');
    }).catch(reason => {setStatus(null); setError((reason as Error).message);});
  };
  return <AgentActionModal title={`Ask ${agent.name}`} onClose={onClose} guardChanges={false} testId="agent-question">
    {question && <div className="mb-4 space-y-3 text-sm" aria-live="polite">
      <p className="whitespace-pre-wrap rounded-lg bg-surface-100 px-3 py-2 dark:bg-surface-800">{question}</p>
      {status && <p className="text-surface-500">{status}</p>}
      {answer !== null && <div data-testid="agent-answer"><Markdown text={answer}/></div>}
      {error && <p role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-red-800 dark:bg-red-900/30 dark:text-red-200">{error}</p>}
    </div>}
    <form id="agent-question-form" onSubmit={submit} className="space-y-3 text-sm">
      <label className="block font-medium">Message
        <textarea autoFocus required rows={4} value={text} onChange={event => setText(event.target.value)}
          className="mt-1 w-full rounded-lg border border-surface-300 bg-white px-3 py-2 dark:border-surface-600 dark:bg-surface-800"/></label>
      <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" checked={stateless} onChange={event => setStateless(event.target.checked)}/>
        <span><span className="font-medium">Separate question</span>
          <span className="block text-xs text-surface-500">The agent does not use its conversation, and nothing is added to it.</span></span></label>
    </form>
    <AgentModalFooter><ModalCancelButton onClose={onClose}>Close</ModalCancelButton>
      <button type="submit" form="agent-question-form" className="btn btn-primary" disabled={!text.trim() || !!status}>Send</button></AgentModalFooter>
  </AgentActionModal>;
}
