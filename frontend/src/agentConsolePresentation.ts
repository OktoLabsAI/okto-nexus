// Words shown for persistent agents. No ids: a person cannot act on them.
import type {AgentMachine, ConsoleModel, ConsoleModels} from './agentConsoleApi';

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

/** The project of an agent, with its computer when it is not the one of Nexus. */
export const projectPlace = (agent: {project: string; machine: AgentMachine | null}): string =>
  agent.machine?.name ? `${folderName(agent.project)} on ${agent.machine.name}` : folderName(agent.project);

/** Why the agent cannot work now. `null` when nothing on the way to its computer prevents it. */
export function machineProblem(machine: AgentMachine | null | undefined): string | null {
  if (!machine || machine.online) return null;
  return machine.name ? `${machine.name} is not connected` : 'Its computer was removed';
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

interface AgentActivity {
  active: boolean; open_conversation: string | null; answering: boolean; calls: number; waiting_messages: number;
  answers_paused: boolean; conversations: {last_opened_at: string}[]; activity?: {state: string}; machine?: AgentMachine | null;
}
const TERMINAL: Record<string, string> = {working: 'Working', asks: 'Waits for you in its terminal', idle: 'Ready'};
/** One short state for the card. `live` means that the harness runs now. */
export function agentActivity(agent: AgentActivity, now = new Date()): {text: string; live: boolean; asks?: boolean} {
  const count = agent.waiting_messages;
  const waiting = count === 0 ? '' : count === 1 ? '1 message waiting' : `${count} messages waiting`;
  const calls = agent.calls === 0 ? '' : agent.calls === 1 ? '1 separate task' : `${agent.calls} separate tasks`;
  if (!agent.active) return {text: 'Disabled', live: false};
  // What it did there continues, but nobody here knows its state.
  const away = machineProblem(agent.machine);
  if (away) return {text: [away, waiting].filter(Boolean).join(' · '), live: false};
  if (agent.answering) return {text: ['Answering a message', calls, waiting].filter(Boolean).join(' · '), live: true};
  if (agent.open_conversation) {
    const state = agent.activity?.state ?? 'open';
    return {text: [TERMINAL[state] ?? 'Terminal open', calls, waiting].filter(Boolean).join(' · '), live: true, ...(state === 'asks' ? {asks: true} : {})};
  }
  if (calls) return {text: [`Working on ${calls}`, waiting].filter(Boolean).join(' · '), live: true};
  if (agent.answers_paused) return {text: `Hourly limit reached · ${waiting}`, live: false};
  if (waiting) return {text: waiting, live: false};
  const last = agent.conversations[0];
  return {text: last ? `Last used ${conversationLabel(last.last_opened_at, now)}` : 'Not used yet', live: false};
}

/** What a closed stream means. `null` means that the window should connect again. */
export function streamClosed(code: number): string | null {
  if (code === 4403) return 'This address cannot open the console. Use Nexus on the machine where it runs.';
  if (code === 4404) return 'The harness is not running.';
  if (code === 1008) return 'The console refused the last input. Open it again to continue.';
  return null;
}

/** The first tries come fast, because most cuts are short. The window never stops trying. */
export const reconnectDelay = (failures: number): number => Math.min(500 * 2 ** Math.min(failures, 5), 15_000);

/** Shift+Enter starts a new line. Each harness reads its own sequence. */
export const newLineSequence = (harness: string) => harness === 'pi' ? '\x1b[13;2u' : '\x1b\r';

export function endedMessage(code: number | null | undefined, harness: string): string {
  return code ? `${harness} closed with an error. The message above says why.` : `${harness} was closed.`;
}

/** Models in the order of the harness. The current ones have no group. */
export function modelGroups(models: ConsoleModel[]): [string | null, ConsoleModel[]][] {
  const groups = new Map<string | null, ConsoleModel[]>();
  for (const model of models) groups.set(model.group, [...(groups.get(model.group) ?? []), model]);
  return [...groups];
}

/** The levels of the chosen model. A saved level stays visible when the harness does not list it. */
export function thinkingLevels(offer: ConsoleModels | null, model: string, saved: string): string[] {
  const chosen = offer?.models.find(item => item.id === model);
  const levels = chosen ? chosen.thinking : offer?.default_thinking ?? [];
  return saved && !levels.includes(saved) ? [...levels, saved] : levels;
}

export function thinkingLabel(level: string): string {
  const labels: Record<string, string> = {off: 'Off', xhigh: 'Extra high', max: 'Maximum'};
  return labels[level] ?? level.charAt(0).toUpperCase() + level.slice(1);
}

/** The harness works for someone now, in its terminal or without one. */
export const isWorking = (agent: Pick<AgentActivity, 'answering' | 'activity' | 'machine'> | null | undefined): boolean => !!agent && !machineProblem(agent.machine) && (agent.answering || agent.activity?.state === 'working');
