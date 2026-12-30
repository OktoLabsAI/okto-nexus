import type {KeyboardEvent, ReactNode} from 'react';

/** Tabs above one page. The page below keeps its own layout and scroll. */
export function TabbedPage({label, tabs, tab, onTab, children}: {
  label: string; tabs: readonly string[]; tab: string; onTab: (tab: string) => void; children: ReactNode;
}) {
  const move = (event: KeyboardEvent<HTMLDivElement>) => {
    const at = tabs.indexOf(tab), last = tabs.length - 1;
    const next = ({ArrowRight: at === last ? 0 : at + 1, ArrowLeft: at === 0 ? last : at - 1, Home: 0, End: last} as Record<string, number>)[event.key];
    if (next === undefined) return;
    event.preventDefault();
    onTab(tabs[next]);
    event.currentTarget.querySelectorAll<HTMLElement>('[role="tab"]')[next]?.focus();
  };
  return <div className="flex h-full min-h-0 flex-col">
    <div role="tablist" aria-label={label} onKeyDown={move} className="flex shrink-0 gap-1 overflow-x-auto border-b border-surface-200 px-4 dark:border-surface-700">
      {tabs.map(name => <button key={name} type="button" role="tab" aria-selected={name === tab} tabIndex={name === tab ? 0 : -1} onClick={() => onTab(name)}
        className={`whitespace-nowrap border-b-2 px-3 py-2.5 text-sm ${name === tab ? 'border-accent-500 font-medium text-accent-700 dark:text-accent-300'
          : 'border-transparent text-surface-500 hover:text-surface-800 dark:hover:text-surface-200'}`}>{name}</button>)}</div>
    <div role="tabpanel" aria-label={tab} className="min-h-0 flex-1">{children}</div>
  </div>;
}
