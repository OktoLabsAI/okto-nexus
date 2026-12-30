import {useEffect, useRef, useState} from 'react';
import {Check, ChevronRight, Folder, FolderOpen} from 'lucide-react';
import {agentConsoleApi, type FolderList} from '../agentConsoleApi';
import {folderName} from '../agentConsolePresentation';
import {folderAbove, folderSteps, matchingFolders, recentFolders} from '../folderChoice';

/** Choose a folder of the computer that runs the harness. A browser does not tell where a folder is, so Nexus lists them. */
export function FolderChoice({machine, folder, recent, onChoose}: {machine: string | null; folder: string; recent: string[]; onChoose: (path: string) => void}) {
  const [open, setOpen] = useState(!folder);
  const others = recentFolders(recent, folder);
  const change = useRef<HTMLButtonElement>(null);
  const choose = (path: string) => {onChoose(path); setOpen(false); window.setTimeout(() => change.current?.focus());};
  return <fieldset className="min-w-0"><legend className="font-medium">Project folder</legend>
    {folder && <div className="mt-1 flex items-center gap-3 rounded-lg border border-surface-300 px-3 py-2 dark:border-surface-600" data-testid="chosen-folder">
      <FolderOpen size={18} className="shrink-0 text-accent-600 dark:text-accent-400" aria-hidden="true"/>
      <p className="mr-auto min-w-0"><span className="block truncate font-medium">{folderName(folder)}</span>
        <span className="block truncate text-xs text-surface-500" title={folder}>{folder}</span></p>
      <button ref={change} type="button" className="btn btn-secondary shrink-0" aria-expanded={open} onClick={() => setOpen(value => !value)}>{open ? 'Keep this one' : 'Change'}</button></div>}
    {open && <>{others.length > 0 && <div className="mt-2 flex flex-wrap items-center gap-2" data-testid="recent-folders">
      <span className="text-xs text-surface-500">Used before</span>{others.map(item => <button key={item} type="button" title={item}
        className="rounded-full border border-surface-300 px-3 py-1 text-xs hover:bg-surface-100 dark:border-surface-600 dark:hover:bg-surface-700" onClick={() => choose(item)}>{folderName(item)}</button>)}</div>}
      <Browser machine={machine} chosen={folder} onChoose={choose}/></>}
  </fieldset>;
}

function Browser({machine, chosen, onChoose}: {machine: string | null; chosen: string; onChoose: (path: string) => void}) {
  const [target, setTarget] = useState(chosen ? folderAbove(chosen) : null);
  const [hidden, setHidden] = useState(false);
  const [filter, setFilter] = useState('');
  const [list, setList] = useState<FolderList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const rows = useRef<HTMLUListElement>(null);
  useEffect(() => {
    const abort = new AbortController();
    agentConsoleApi.folders(machine, target, hidden, abort.signal)
      .then(value => {setList(value); setError(null); setFilter(''); rows.current?.scrollTo(0, 0);})
      .catch(reason => {if (!abort.signal.aborted) setError((reason as Error).message);});
    return () => abort.abort();
  }, [machine, target, hidden]);
  if (!list) return <p className={`mt-2 text-sm ${error ? 'text-red-700 dark:text-red-300' : 'text-surface-500'}`} role={error ? 'alert' : undefined}>{error ?? 'Loading…'}</p>;
  const steps = folderSteps(list), shown = matchingFolders(list.folders, filter), here = steps[steps.length - 1];
  return <div className="mt-2 overflow-hidden rounded-lg border border-surface-300 dark:border-surface-600" data-testid="folder-browser">
    <nav aria-label="Open folder" className="flex flex-wrap items-center gap-0.5 border-b border-surface-200 bg-surface-50 px-2 py-1.5 text-xs dark:border-surface-700 dark:bg-surface-900/40">
      {steps.map((step, index) => <span key={step.path} className="flex min-w-0 items-center gap-0.5">{index > 0 && <ChevronRight size={12} className="shrink-0 text-surface-400" aria-hidden="true"/>}
        <button type="button" className={`truncate rounded px-1.5 py-1 hover:bg-surface-200 dark:hover:bg-surface-700 ${step === here ? 'font-semibold' : ''}`}
          aria-current={step === here ? 'true' : undefined} onClick={() => setTarget(step.path)}>{step.name}</button></span>)}</nav>
    {error && <p role="alert" className="bg-red-50 px-3 py-2 text-xs text-red-800 dark:bg-red-900/30 dark:text-red-200">{error}</p>}
    {list.folders.length > 10 && <input type="search" value={filter} onChange={event => setFilter(event.target.value)} aria-label="Find a folder here" placeholder="Find a folder here"
      onKeyDown={event => {if (event.key === 'Enter') {event.preventDefault(); if (shown.length === 1) setTarget(shown[0].path);}}}
      className="w-full border-b border-surface-200 bg-transparent px-3 py-2 text-sm dark:border-surface-700"/>}
    <ul ref={rows} className="h-52 overflow-y-auto py-1">{shown.map(item => <li key={item.path}>
      <button type="button" className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-sm hover:bg-surface-100 focus-visible:bg-surface-100 dark:hover:bg-surface-700 dark:focus-visible:bg-surface-700"
        onClick={() => setTarget(item.path)}><Folder size={16} className="shrink-0 text-surface-400" aria-hidden="true"/><span className="mr-auto truncate">{item.name}</span>
        {item.path === chosen && <span className="inline-flex items-center gap-1 text-xs text-accent-700 dark:text-accent-300"><Check size={14} aria-hidden="true"/>In use</span>}
        <ChevronRight size={14} className="shrink-0 text-surface-400" aria-hidden="true"/></button></li>)}
      {shown.length === 0 && <li className="px-3 py-2 text-sm text-surface-500">{filter ? 'No folder has this name here.' : 'No folders inside this one.'}</li>}
      {list.truncated && <li className="px-3 py-2 text-xs text-surface-500">This folder has more folders than Nexus shows.</li>}</ul>
    <div className="flex flex-wrap items-center gap-3 border-t border-surface-200 px-3 py-2 dark:border-surface-700">
      <label className="mr-auto flex items-center gap-2 text-xs text-surface-500"><input type="checkbox" checked={hidden} onChange={event => setHidden(event.target.checked)}/>Show hidden folders</label>
      <button type="button" className="btn btn-primary max-w-full" onClick={() => onChoose(list.path)}><span className="truncate">Use “{here.name}”</span></button></div>
  </div>;
}
