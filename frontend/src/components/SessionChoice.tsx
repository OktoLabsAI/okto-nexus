import {useCallback, useEffect, useState} from 'react';
import {ChevronRight} from 'lucide-react';
import {agentConsoleApi, type HarnessSession} from '../agentConsoleApi';
import {conversationLabel, folderName} from '../agentConsolePresentation';
import {matchingSessions, sessionRequest, sessionTitle} from '../harnessSessions';

/** The sessions that a harness keeps on one computer. */
export function SessionChoice({machine, harness, label, onChoose}: {machine: string | null; harness: string; label: string; onChoose: (session: HarnessSession) => void}) {
  const [found, setFound] = useState<{sessions: HarnessSession[]; more: boolean} | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState('');
  const load = useCallback((signal?: AbortSignal) => agentConsoleApi.sessions(machine, harness, signal)
    .then(value => {setFound(value); setError(null);})
    .catch(reason => {if (!signal?.aborted) setError((reason as Error).message);}), [machine, harness]);
  useEffect(() => {
    const abort = new AbortController(), again = () => void load(abort.signal);
    again();
    // The person closes the session in the other terminal and comes back.
    window.addEventListener('focus', again);
    return () => {abort.abort(); window.removeEventListener('focus', again);};
  }, [load]);
  if (error) return <p role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-red-800 dark:bg-red-900/30 dark:text-red-200">{error}</p>;
  if (!found) return <p className="text-surface-500">Looking for the sessions of {label}…</p>;
  if (!found.sessions.length) return <p className="rounded-lg border border-dashed border-surface-300 px-3 py-6 text-center text-surface-500 dark:border-surface-600">{label} has no session to continue.</p>;
  const shown = matchingSessions(found.sessions, filter);
  return <section aria-label={`Sessions of ${label}`} className="min-w-0 overflow-hidden rounded-lg border border-surface-300 dark:border-surface-600" data-testid="harness-sessions">
    {found.sessions.length > 6 && <input type="search" value={filter} onChange={event => setFilter(event.target.value)} aria-label="Find a session" placeholder="Find a session or a project"
      className="w-full border-b border-surface-200 bg-transparent px-3 py-2 dark:border-surface-700"/>}
    <ul className="max-h-[min(24rem,45dvh)] divide-y divide-surface-100 overflow-y-auto dark:divide-surface-700">{shown.map(session => {
      const title = sessionTitle(session), request = sessionRequest(session);
      return <li key={session.id}><button type="button" className="flex w-full items-center gap-3 px-3 py-2 text-left hover:bg-surface-100 focus-visible:bg-surface-100 dark:hover:bg-surface-700 dark:focus-visible:bg-surface-700" onClick={() => onChoose(session)}>
        <span className="mr-auto min-w-0"><span className="block truncate font-medium" title={title}>{title}</span>
          {request && <span className="block truncate text-surface-600 dark:text-surface-300" title={request}>{request}</span>}
          <span className="block truncate text-xs text-surface-500" title={session.folder}>{folderName(session.folder)} · {conversationLabel(session.used_at)}</span></span>
        {session.open && <span className="shrink-0 rounded-full bg-emerald-100 px-2 py-0.5 text-xs text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-200">Open now</span>}
        <ChevronRight size={16} className="shrink-0 text-surface-400" aria-hidden="true"/></button></li>;})}
      {shown.length === 0 && <li className="px-3 py-4 text-surface-500">No session matches.</li>}
      {found.more && !filter && <li className="px-3 py-2 text-xs text-surface-500">Older sessions are not in this list.</li>}</ul>
  </section>;
}
