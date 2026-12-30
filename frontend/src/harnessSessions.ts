import type {HarnessSession} from './agentConsoleApi';
import {folderName} from './agentConsolePresentation';

const RECENT_MS = 30 * 60_000;

/** The title, or the last request of a session that has none. */
export const sessionTitle = (session: HarnessSession): string => session.name ?? session.request ?? 'Session without a title';

/** The last request below the title, when it says something more. */
export const sessionRequest = (session: HarnessSession): string | null => session.name && session.request !== session.name ? session.request : null;

/** A name for the agent. A request is a sentence, so the project is the better name. */
export function agentNameFor(session: HarnessSession): string {
  return (session.name ?? folderName(session.folder)).slice(0, 60).trim();
}

export function matchingSessions(sessions: HarnessSession[], text: string): HarnessSession[] {
  const words = text.toLowerCase().split(/\s+/).filter(Boolean);
  return sessions.filter(item => {
    const all = `${item.name ?? ''} ${item.request ?? ''} ${folderName(item.folder)}`.toLowerCase();
    return words.every(word => all.includes(word));
  });
}

/** Two terminals on one session split its history. A copy is safe when it is, or can be, open now. */
export function copyAdvice(session: HarnessSession, label: string, now = Date.now()): {required: boolean; start: boolean; note: string} {
  if (session.open) return {required: true, start: true,
    note: 'This session is open in another terminal, so Nexus continues in a copy. To continue the session itself, close it there and choose it again.'
      + (label === 'Codex' ? ' Codex keeps a session for some time after its terminal closed.' : '')};
  if (session.open === null) return {required: false, start: now - Date.parse(session.used_at) < RECENT_MS,
    note: `${label} does not tell Nexus if this session is still open. Close it in your terminal first, or continue in a copy.`};
  return {required: false, start: false, note: 'The original session stays as it is. The copy has its whole history.'};
}
