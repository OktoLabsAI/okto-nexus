import {ALL_GROUPS, sectionName, type GroupSection} from '../agentGroups';

/** All agents as one team, or by group. */
export function TeamViewSwitch({grouped, onChoose}: {grouped: boolean; onChoose: (view: 'all' | 'groups') => void}) {
  const choice = (on: boolean, view: 'all' | 'groups', words: string) => <button type="button" aria-pressed={on} onClick={() => onChoose(view)}
    className={`rounded-md px-2 py-0.5 text-xs font-medium ${on ? 'bg-white text-surface-800 shadow-sm dark:bg-surface-600 dark:text-surface-50' : 'text-surface-500 hover:text-surface-800 dark:hover:text-surface-100'}`}>{words}</button>;
  return <span role="group" aria-label="What the map shows" className="-my-1 inline-flex shrink-0 rounded-lg bg-surface-100 p-0.5 dark:bg-surface-900/60">
    {choice(!grouped, 'all', 'All agents')}{choice(grouped, 'groups', 'By group')}</span>;
}

/** One chip for each group. Several can be on, and the first one turns all of them off. */
export function GroupChips({sections, choice, onToggle, onClear}: {sections: GroupSection<unknown>[]; choice: string[]; onToggle: (key: string) => void; onClear: () => void}) {
  const chip = (key: string, words: string, on: boolean, act: () => void) => <button key={key} type="button" aria-pressed={on} title={words} onClick={act}
    className={`max-w-48 truncate rounded-full border px-2.5 py-1 text-xs ${on ? 'border-accent-400 bg-accent-50 font-medium text-surface-800 dark:bg-accent-900/40 dark:text-surface-100' : 'border-surface-300 text-surface-600 hover:bg-surface-100 dark:border-surface-600 dark:text-surface-300 dark:hover:bg-surface-700'}`}>{words}</button>;
  return <div role="group" aria-label="Groups on the map" className="flex flex-wrap gap-1.5 border-b border-surface-200 px-3 py-2.5 dark:border-surface-700" data-testid="group-chips">
    {chip('*', ALL_GROUPS, !choice.length, onClear)}{sections.map(section => chip(`g ${section.key}`, sectionName(section), choice.includes(section.key), () => onToggle(section.key)))}</div>;
}
