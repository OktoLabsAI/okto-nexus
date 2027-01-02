import {useEffect, useId, useRef, useState, type KeyboardEvent} from 'react';
import {Check, ChevronDown, X} from 'lucide-react';
import {GROUP_LENGTH, groupKey, groupName, suggestedGroups} from '../agentGroups';
import {useAgentModalGuard} from './AgentActionModal';

/** The group of one agent: choose one that exists, or write the name of a new one. Empty is no group. */
export function GroupField({value, groups, onChange}: {value: string; groups: string[]; onChange: (name: string) => void}) {
  const [open, setOpen] = useState(false), [active, setActive] = useState(-1);
  const id = useId(), input = useRef<HTMLInputElement>(null), list = useRef<HTMLUListElement>(null);
  const shown = suggestedGroups(groups, value), listed = open && shown.length > 0, key = groupKey(value);
  const fresh = !!key && !groups.some(name => groupKey(name) === key);
  // A click on a name is not a change of the form for the window, so the field says it.
  const [before] = useState(value); useAgentModalGuard(groupName(value) !== groupName(before));
  const show = (next: boolean, at = -1) => {setOpen(next); setActive(at);};
  const choose = (name: string) => {onChange(name); show(false); input.current?.focus();};
  // The form scrolls, so the list can start below its edge.
  useEffect(() => {if (listed) (list.current?.children[active] ?? list.current)?.scrollIntoView({block: 'nearest'});}, [listed, active]);
  const keys = (event: KeyboardEvent) => {
    const step = {ArrowDown: 1, ArrowUp: -1}[event.key], count = shown.length;
    if (step && count) show(true, listed && active >= 0 ? (active + step + count) % count : step > 0 ? 0 : count - 1);
    else if (event.key === 'Enter' && listed && active >= 0) choose(shown[active]);
    else if (event.key === 'Escape' && listed) show(false);
    else return;
    // Enter does not send the form, and Escape does not close the window around it.
    event.preventDefault(); event.stopPropagation();
  };
  return <div data-testid="group-field">
    <label htmlFor={id} className="font-medium">Group <span className="font-normal text-surface-500">(optional)</span></label>
    <div className="relative mt-1">
      <input ref={input} id={id} role="combobox" aria-autocomplete="list" aria-expanded={listed} aria-controls={`${id}-list`} aria-describedby={`${id}-hint`}
        aria-activedescendant={listed && active >= 0 ? `${id}-${active}` : undefined} autoComplete="off" value={value} maxLength={GROUP_LENGTH} placeholder="No group"
        onChange={event => {onChange(event.target.value); show(true);}} onClick={() => show(true)} onKeyDown={keys} onBlur={() => show(false)}
        className="w-full rounded-lg border border-surface-300 bg-white py-2 pl-3 pr-10 text-sm dark:border-surface-600 dark:bg-surface-800"/>
      {(value || groups.length > 0) && <button type="button" tabIndex={-1} aria-label={value ? 'No group' : 'Show the groups'} title={value ? 'No group' : 'Show the groups'} onMouseDown={event => event.preventDefault()}
        onClick={() => {if (value) onChange(''); input.current?.focus(); show(!value && !listed);}}
        className="absolute inset-y-0 right-0 grid w-10 place-items-center rounded-r-lg text-surface-500 hover:text-surface-700 dark:hover:text-surface-200">{value ? <X size={15}/> : <ChevronDown size={16}/>}</button>}
      {listed && <ul ref={list} id={`${id}-list`} role="listbox" aria-label="Groups" className="absolute inset-x-0 top-full z-10 mt-1 max-h-52 overflow-y-auto rounded-lg border border-surface-200 bg-white py-1 shadow-xl dark:border-surface-600 dark:bg-surface-800">
        {shown.map((name, index) => <li key={name} id={`${id}-${index}`} role="option" aria-selected={groupKey(name) === key} title={name}
          onMouseDown={event => event.preventDefault()} onClick={() => choose(name)} onPointerMove={() => setActive(index)}
          className={`flex cursor-pointer items-center gap-2 px-3 py-2 ${index === active ? 'bg-surface-100 dark:bg-surface-700' : ''}`}>
          <span className="mr-auto min-w-0 truncate">{name}</span>{groupKey(name) === key && <Check size={15} className="shrink-0 text-accent-600 dark:text-accent-400" aria-hidden="true"/>}</li>)}</ul>}
    </div>
    <p id={`${id}-hint`} className="mt-1 break-words text-xs text-surface-500 empty:hidden">{fresh ? `New group “${groupName(value)}”` : groups.length ? '' : 'Agents with the same group stand together in your lists, for example one team. Nothing else changes.'}</p>
  </div>;
}
