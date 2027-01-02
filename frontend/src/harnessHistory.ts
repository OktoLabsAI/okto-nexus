import type {ConsoleAgent, HarnessHistory, HistorySize} from './agentConsoleApi';

export interface HistoryOption {id: HistorySize['id']; label: string}

const number = (value: number) => value.toLocaleString('en-US');

/** "Last 20 messages, about 2,900 tokens" or "All 12 messages, about 800 tokens". */
export function sizeLabel({messages, tokens, all}: Omit<HistorySize, 'id'>): string {
  const which = messages === 1 ? all ? '1 message' : 'Last message' : `${all ? 'All' : 'Last'} ${number(messages)} messages`;
  return `${which}, about ${number(tokens)} ${tokens === 1 ? 'token' : 'tokens'}`;
}

/** Nexus did not say what the chat has now, but it knows these sizes. */
const UNCOUNTED: HistoryOption[] = [{id: 'short', label: 'Last 20 messages'}, {id: 'medium', label: 'Last 100 messages'}, {id: 'long', label: 'Last 500 messages'}];

/** The choice at the start. Without messages there is nothing to take along. */
export const firstHistory = (options: HistoryOption[]): HarnessHistory =>
  (options.find(item => item.id === 'medium') ?? options[options.length - 1])?.id ?? 'none';

/** What the form offers. `null`: an older Nexus does not know this question, so the form does not ask. */
export const offeredHistory = (answer: Promise<{sizes: HistorySize[]}>): Promise<HistoryOption[] | null> => answer.then(
  ({sizes}) => sizes.map(size => ({id: size.id, label: sizeLabel(size)})),
  (reason: {status?: number} | null) => reason?.status === 404 ? null : UNCOUNTED);

/** What saving does to the terminal that is open now. ``ends``: the agent gets another harness, and Nexus closes this one. */
export function terminalNote(agent: Pick<ConsoleAgent, 'open_conversation' | 'harness_label' | 'activity'> | null, ends: boolean): string | null {
  if (!agent?.open_conversation) return null;
  if (!ends) return 'The harness is running now. Stop it and open it again to use the changes.';
  const working = agent.activity.state === 'working' || agent.activity.state === 'asks';
  return `Saving ends the terminal of ${agent.harness_label}.${working ? ' The agent works there now, and this work stops.' : ''}`;
}
