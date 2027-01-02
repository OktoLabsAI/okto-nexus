import {useCallback, useEffect, useId, useRef, useState} from 'react';
import {createPortal} from 'react-dom';
import {Maximize2, Minimize2, Plus, Square, X} from 'lucide-react';
import {FitAddon} from '@xterm/addon-fit';
import {Terminal} from '@xterm/xterm';
import '@xterm/xterm/css/xterm.css';
import './AgentConsole.css';
import {ApiError} from '../api';
import {agentConsoleApi, type ConsoleAgent} from '../agentConsoleApi';
import {consoleIdentity} from '../agentIdentity';
import {AgentAvatar, HarnessIcon} from './AgentAvatar';
import {conversationLabel, endedMessage, newLineSequence, projectPlace, reconnectDelay, streamClosed} from '../agentConsolePresentation';

/** The real terminal of one agent. Closing this window keeps the harness running. */
export function AgentConsole({agent, onClose, onChanged}: {agent: ConsoleAgent; onClose: () => void; onChanged: () => void}) {
  const [conversation, setConversation] = useState(agent.open_conversation ?? 'last');
  const [current, setCurrent] = useState<string | null>(agent.open_conversation);
  const [attempt, setAttempt] = useState(0);
  const [connecting, setConnecting] = useState(true);
  const [notice, setNotice] = useState<string | null>(null);
  /** What does not answer now. The terminal continues, and the window follows it again by itself. */
  const [away, setAway] = useState<'nexus' | 'computer' | null>(null);
  const [answering, setAnswering] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const screen = useRef<HTMLDivElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  const titleId = useId();
  const changed = useRef(onChanged); changed.current = onChanged;
  /** The harness of this terminal. Somebody can give the agent another one while the window is open. */
  const [harness, setHarness] = useState(agent.harness);
  const latest = useRef(agent); latest.current = agent;

  useEffect(() => {
    const trigger = document.activeElement as HTMLElement | null;
    return () => {if (trigger?.isConnected) trigger.focus({preventScroll: true});};
  }, []);

  useEffect(() => {
    let stopped = false, socket: WebSocket | null = null, timer = 0, failures = 0, replaying = false;
    const {harness: runs, harness_label: label} = latest.current;
    setHarness(runs);
    const terminal = new Terminal({cursorBlink: true, fontSize: 13, scrollback: 10_000, allowProposedApi: false,
      fontFamily: '"IBM Plex Mono", ui-monospace, Menlo, Consolas, monospace', macOptionIsMeta: true,
      theme: {background: '#0b1120', foreground: '#e2e8f0', cursor: '#38bdf8', selectionBackground: '#33507a'}});
    const fit = new FitAddon();
    terminal.loadAddon(fit);
    terminal.open(screen.current!);
    fit.fit();
    const send = (message: object) => {if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify(message));};
    terminal.onData(data => {if (!replaying) send({type: 'input', data});});
    terminal.onResize(({cols, rows}) => send({type: 'resize', columns: cols, rows}));
    terminal.attachCustomKeyEventHandler(event => {
      if (event.key === 'F6' && event.shiftKey) {
        if (event.type === 'keydown') closeButton.current?.focus();
        return false;
      }
      if (event.key === 'Enter' && event.shiftKey && !event.ctrlKey && !event.altKey && !event.metaKey) {
        if (event.type === 'keydown') {event.preventDefault(); send({type: 'input', data: newLineSequence(runs)});}
        return false;
      }
      return true;
    });
    const observer = new ResizeObserver(() => {if (screen.current?.clientHeight) fit.fit();});
    observer.observe(screen.current!);

    const connect = () => {
      const opened = new WebSocket(agentConsoleApi.streamUrl(agent.agent_id));
      let ended = false;
      socket = opened;
      opened.binaryType = 'arraybuffer';
      opened.onopen = () => {
        failures = 0;
        terminal.reset();
        setConnecting(false); setNotice(null); setAway(null); setAnswering(false);
        send({type: 'resize', columns: terminal.cols, rows: terminal.rows});
        terminal.focus();
      };
      opened.onmessage = event => {
        if (typeof event.data !== 'string') {
          terminal.write(new Uint8Array(event.data as ArrayBuffer), () => {replaying = false;});
          return;
        }
        const message = JSON.parse(event.data) as {type: string; replay?: boolean; code?: number | null};
        if (message.type === 'start') replaying = !!message.replay;
        if (message.type === 'waiting') setAway('computer');
        if (message.type === 'start' || message.type === 'resumed') {
          setAway(null);
          send({type: 'resize', columns: terminal.cols, rows: terminal.rows});
        }
        if (message.type === 'ended' || message.type === 'gone') {
          ended = true;
          setAway(null);
          setNotice(message.type === 'gone' ? 'The harness is not running.' : endedMessage(message.code, label));
          changed.current();
        }
      };
      opened.onclose = event => {
        if (stopped || ended) return;
        const reason = streamClosed(event.code);
        if (reason) {setConnecting(false); setNotice(reason); return;}
        setAway('nexus');
        timer = window.setTimeout(connect, reconnectDelay(failures++));
      };
    };
    setConnecting(true); setAway(null);
    agentConsoleApi.open(agent.agent_id, conversation, terminal.cols, terminal.rows).then(result => {
      if (stopped) return;
      setCurrent(result.conversation);
      changed.current();
      connect();
    }).catch(error => {
      if (stopped) return;
      setConnecting(false); setNotice((error as Error).message);
      // Two processes on one conversation would mix it, so the terminal waits.
      const answering = error instanceof ApiError && !!(error.details as {answering?: boolean} | undefined)?.answering;
      const offline = error instanceof ApiError && !!(error.details as {offline?: boolean} | undefined)?.offline;
      setAnswering(answering);
      if (answering || offline) timer = window.setTimeout(() => setAttempt(value => value + 1), 3000);
    });
    return () => {stopped = true; window.clearTimeout(timer); observer.disconnect(); socket?.close(); terminal.dispose();};
    // A conversation change or a new attempt starts a new terminal window. Another harness waits for the person.
  }, [agent.agent_id, conversation, attempt]);

  const show = useCallback((next: string) => {setNotice(null); setConversation(next); setAttempt(value => value + 1);}, []);
  const end = () => {agentConsoleApi.end(agent.agent_id).catch(error => setNotice((error as Error).message));};
  // The current conversation appears in the history only after its first message.
  const earlier = agent.conversations.filter(item => item.id !== current), moved = harness !== agent.harness;
  const identity = consoleIdentity(agent);
  return createPortal(<div className="agent-console-overlay">
    <section role="dialog" aria-modal="true" aria-labelledby={titleId} data-testid="agent-console"
      className={`agent-console ${expanded ? 'agent-console-expanded' : ''}`}>
      <header>
        <AgentAvatar agent={identity} size={28}/>
        <h2 id={titleId}>{agent.name}</h2>
        <p title={agent.project}><HarnessIcon harness={identity.harness} size={13}/>{agent.harness_label} · {projectPlace(agent)}</p>
        {earlier.length > 0 && <select aria-label="Conversation" value="" onChange={event => show(event.target.value)}>
          <option value="" disabled>Earlier conversations</option>
          {earlier.map(item => <option key={item.id} value={item.id}>{conversationLabel(item.last_opened_at)}</option>)}
        </select>}
        <button type="button" onClick={() => show('new')} disabled={connecting} className="inline-flex items-center gap-1"
          title="Stops the current conversation, which stays saved, and starts a new one.">
          <Plus size={14} aria-hidden="true"/>New conversation</button>
        <button type="button" onClick={end} disabled={connecting || notice !== null || away !== null} className="inline-flex items-center gap-1"
          title="Stops the harness. The conversation stays saved."><Square size={12} aria-hidden="true"/>Stop</button>
        <button type="button" aria-label={expanded ? 'Restore window' : 'Full screen'} title={expanded ? 'Restore' : 'Full screen'}
          onClick={() => setExpanded(value => !value)}>{expanded ? <Minimize2 size={14}/> : <Maximize2 size={14}/>}</button>
        <button type="button" ref={closeButton} aria-label="Close window" onClick={onClose}
          title="Close this window. The harness keeps running. Shift+F6 moves here from the terminal."><X size={14}/></button>
      </header>
      <div className="agent-console-screen"><div ref={screen} data-testid="agent-console-screen"/></div>
      {away && !notice && !connecting && <div className="agent-console-notice" role="status">
        <p>{away === 'nexus' ? 'Nexus is not answering now. This window keeps trying.'
          : `${agent.machine?.name ?? 'The computer of this agent'} is not connected now. Its terminal continues there, and this window follows it again when the computer is back.`}</p></div>}
      {(notice || connecting) && <div className="agent-console-notice" role="status">
        <p>{answering ? `${agent.name} is answering a message. The terminal opens when it finishes.` : notice ?? `Opening ${agent.harness_label}…`}{moved && ` ${agent.name} uses ${agent.harness_label} now.`}</p>
        {answering ? <button type="button" onClick={() => {void agentConsoleApi.end(agent.agent_id).then(() => show('last'));}}>Stop it and open</button>
          : notice && <button type="button" onClick={() => show(moved ? 'last' : current ?? 'last')}>{moved ? `Open ${agent.harness_label}` : 'Open again'}</button>}
      </div>}
    </section>
  </div>, document.body);
}
