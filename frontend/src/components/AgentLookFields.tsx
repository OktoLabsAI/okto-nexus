import {useId, useState} from 'react';
import {Shuffle} from 'lucide-react';
import {AVATARS, avatarValue, drawing, freshLook, type Look} from '../agentLook';
import {agentColor, isHexColor, PALETTE} from '../graph/agentColor';
import {AgentAvatar} from './AgentAvatar';

/** Name, color and face in one place. The picture on the left is the result. */
export function AgentLookFields({id, name, look, onName, onLook, placeholder = 'Code reviewer', startOpen = false, autoFocus = false}: {
  id: string; name: string; look: Look; onName: (name: string) => void; onLook: (look: Look) => void; placeholder?: string; startOpen?: boolean; autoFocus?: boolean;
}) {
  const [open, setOpen] = useState(startOpen);
  const panel = useId(), color = agentColor(id, look.color), current = avatarValue(drawing(id, look.avatar));
  const choice = (avatar: string) => {
    const label = drawing(id, avatar).label;
    return <button key={avatar} type="button" title={label} aria-label={label} aria-pressed={avatar === current} onClick={() => onLook({...look, avatar})}
      className={`grid place-items-center rounded-lg p-1 ${avatar === current ? 'bg-accent-50 ring-2 ring-accent-500 dark:bg-accent-900/40' : 'hover:bg-surface-100 dark:hover:bg-surface-700'}`}>
      <AgentAvatar agent={{id, color, avatar}} size={34}/></button>;
  };
  return <div data-testid="agent-look">
    <div className="flex items-end gap-4">
      <button type="button" onClick={() => setOpen(value => !value)} aria-expanded={open} aria-controls={panel} aria-label="Change the look" title="Change the look"
        className="shrink-0 rounded-2xl bg-surface-100 p-2 hover:bg-surface-200 dark:bg-surface-800 dark:hover:bg-surface-700"><AgentAvatar agent={{id, ...look}} size={56}/></button>
      <div className="min-w-0 flex-1"><label className="block font-medium">Name
        <input className="mt-1 w-full rounded-lg border border-surface-300 bg-white px-3 py-2 text-sm dark:border-surface-600 dark:bg-surface-800" value={name}
          onChange={event => onName(event.target.value)} required maxLength={80} autoFocus={autoFocus} placeholder={placeholder}/></label>
        <button type="button" className="mt-1 text-xs font-medium text-accent-700 hover:underline dark:text-accent-300" aria-expanded={open} aria-controls={panel} onClick={() => setOpen(value => !value)}>
          {open ? 'Hide the looks' : 'Change color and face'}</button></div>
    </div>
    {open && <div id={panel} className="mt-3 space-y-3 rounded-xl border border-surface-200 p-3 dark:border-surface-700">
      <div role="group" aria-label="Color" className="flex flex-wrap items-center gap-1.5">
        {PALETTE.map(item => <button key={item} type="button" aria-label={`Color ${item}`} aria-pressed={color.toLowerCase() === item} onClick={() => onLook({...look, color: item})} style={{background: item}}
          className={`h-6 w-6 rounded-full ${color.toLowerCase() === item ? 'ring-2 ring-accent-500 ring-offset-2 ring-offset-white dark:ring-offset-surface-900' : ''}`}/>)}
        <label className="relative grid h-6 w-6 cursor-pointer place-items-center overflow-hidden rounded-full border border-dashed border-surface-400 text-xs text-surface-500 focus-within:ring-2 focus-within:ring-accent-500" title="Another color">+
          <input type="color" aria-label="Another color" value={isHexColor(color) && color.length === 7 ? color : '#64748b'} onChange={event => onLook({...look, color: event.target.value})} className="absolute inset-0 cursor-pointer opacity-0"/></label>
        <button type="button" className="ml-auto inline-flex items-center gap-1 rounded-lg px-2 py-1 text-xs text-surface-600 hover:bg-surface-100 dark:text-surface-300 dark:hover:bg-surface-700"
          onClick={() => onLook(freshLook([{agent_id: id, ...look}]))}><Shuffle size={13} aria-hidden="true"/>Surprise me</button></div>
      <div role="group" aria-label="Face" className="grid grid-cols-6 gap-1 sm:grid-cols-12">{AVATARS.faces.map(choice)}</div>
      <div role="group" aria-label="Job" className="grid grid-cols-6 gap-1 border-t border-surface-200 pt-3 dark:border-surface-700 sm:grid-cols-12">{AVATARS.symbols.map(choice)}</div>
    </div>}
  </div>;
}
