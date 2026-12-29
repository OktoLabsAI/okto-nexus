// Words shown for persistent agents. No ids: a person cannot act on them.

const MODES: Record<string, string> = {
  manual: 'Ask before each change',
  acceptEdits: 'Edit files without asking',
  plan: 'Plan only, no changes',
  auto: 'Decide automatically',
};
export const permissionLabel = (mode: string) => MODES[mode] ?? mode;

export function folderName(project: string): string {
  const parts = project.split(/[\\/]/).filter(Boolean);
  return parts[parts.length - 1] ?? project;
}

/** "Today 14:05", "Yesterday 09:10" or "12 Mar 09:10". */
export function conversationLabel(timestamp: string, now = new Date()): string {
  const date = new Date(timestamp);
  if (Number.isNaN(date.getTime())) return 'Earlier conversation';
  const time = date.toLocaleTimeString('en-GB', {hour: '2-digit', minute: '2-digit'});
  const day = (value: Date) => new Date(value.getFullYear(), value.getMonth(), value.getDate()).getTime();
  const days = Math.round((day(now) - day(date)) / 86_400_000);
  if (days === 0) return `Today ${time}`;
  if (days === 1) return `Yesterday ${time}`;
  const month = date.toLocaleDateString('en-GB', {day: 'numeric', month: 'short',
    ...(date.getFullYear() === now.getFullYear() ? {} : {year: 'numeric'})});
  return `${month} ${time}`;
}

/** What a closed stream means. `null` means that the window should connect again. */
export function streamClosed(code: number): string | null {
  if (code === 4403) return 'This address cannot open the console. Use Nexus on the machine where it runs.';
  if (code === 4404) return 'The harness is not running.';
  if (code === 1008) return 'The console refused the last input. Open it again to continue.';
  return null;
}

/** Shift+Enter starts a new line. Each harness reads its own sequence. */
export const newLineSequence = (harness: string) => harness === 'pi' ? '\x1b[13;2u' : '\x1b\r';

export function endedMessage(code: number | null | undefined, harness: string): string {
  return code ? `${harness} closed with an error. The message above says why.` : `${harness} was closed.`;
}
