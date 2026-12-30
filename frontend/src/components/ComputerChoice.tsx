import {Laptop} from 'lucide-react';
import type {ConsoleMachine} from '../agentConsoleApi';

/** Where the harness runs. The question exists only when Nexus knows another computer. */
export function ComputerChoice({machines, chosen, onChoose}: {machines: ConsoleMachine[]; chosen: string | null; onChoose: (machine: string | null) => void}) {
  const others = machines.filter(item => !item.removed || item.id === chosen);
  if (!others.length) return null;
  return <fieldset data-testid="computer-choice"><legend className="font-medium">Computer</legend>
    <div className="mt-1 flex flex-wrap gap-2">{[{id: null, name: 'This computer', online: true, removed: false}, ...others].map(item => {
      const usable = item.online && !item.removed;
      return <label key={item.id ?? 'here'} className={`flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-2 ${chosen === item.id
        ? 'border-accent-500 bg-accent-50 dark:bg-accent-900/40' : 'border-surface-300 dark:border-surface-600'} ${usable ? '' : 'opacity-60'}`}>
        <input type="radio" name="computer" checked={chosen === item.id} disabled={!usable && chosen !== item.id} onChange={() => onChoose(item.id)}/>
        <Laptop size={16} className="text-surface-500" aria-hidden="true"/>{item.name}
        {!usable && <span className="text-xs text-surface-500">{item.removed ? 'Removed' : 'Not connected'}</span>}</label>;})}</div></fieldset>;
}
