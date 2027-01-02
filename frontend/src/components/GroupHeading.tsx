import {ChevronRight} from 'lucide-react';
import {groupState, sectionName, type GroupSection} from '../agentGroups';
import {agentActivity, isWorking, machineProblem} from '../agentConsolePresentation';
import type {ConsoleAgent} from '../agentConsoleApi';

/** What a closed group counts. Only a harness that Nexus started tells it. */
export const consoleState = (agent: ConsoleAgent | null | undefined): {asks?: boolean; working?: boolean} =>
  agent ? {asks: agentActivity(agent).asks, working: isWorking(agent) || (agent.calls > 0 && !machineProblem(agent.machine))} : {};

/** The line above the agents of one group. It opens and closes them, and while it is closed it says what happens inside.
 * `compact`: in the list of conversations, which is a row of faces on a narrow screen. */
export function GroupHeading({section, states, open, controls, onToggle, compact = false}: {
  section: Pick<GroupSection<unknown>, 'name' | 'agents'>; states: {asks?: boolean; working?: boolean}[]; open: boolean; controls: string; onToggle: () => void; compact?: boolean;
}) {
  const name = sectionName(section), count = section.agents.length, state = open ? null : groupState(states);
  return <button type="button" aria-expanded={open} aria-controls={controls} title={name} onClick={onToggle}
    className={`flex max-w-full items-center rounded-lg text-left hover:bg-surface-100 dark:hover:bg-surface-800 ${compact ? 'gap-1 px-1.5 py-1.5 text-xs max-md:max-w-44 md:w-full' : 'gap-2 px-1 py-1.5'}`}>
    <ChevronRight size={compact ? 14 : 16} aria-hidden="true" className={`shrink-0 text-surface-400 motion-safe:transition-transform ${open ? 'rotate-90' : ''}`}/>
    <span className={`flex min-w-0 flex-1 ${compact ? 'flex-col md:flex-row md:items-center md:gap-2' : 'items-center gap-2'}`}>
      <span className={`truncate ${section.name === null ? 'font-medium text-surface-500' : `font-semibold ${compact ? 'text-surface-700 dark:text-surface-200' : ''}`}`}>{name}</span>
      <span className={`flex shrink-0 items-center gap-2 whitespace-nowrap text-xs text-surface-500 ${compact ? 'md:grow' : ''}`}><span>{count}<span className="sr-only"> {count === 1 ? 'agent' : 'agents'}</span></span>
        {state && <span className={`inline-flex items-center gap-1.5 ${compact ? 'md:ml-auto' : ''} ${state.asks ? 'font-medium text-amber-700 dark:text-amber-400' : 'text-emerald-700 dark:text-emerald-400'}`}>
          <span className={`h-2 w-2 shrink-0 rounded-full ${state.asks ? 'bg-amber-500' : 'bg-emerald-500'}`} aria-hidden="true"/>{state.text}</span>}</span></span>
  </button>;
}
