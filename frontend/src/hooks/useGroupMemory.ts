import {useCallback, useState} from 'react';

type Store = Pick<Storage, 'getItem' | 'setItem'>;
const browser = (): Store | null => {try {return window.localStorage;} catch {return null;}};

/** A short list of texts that this browser remembers. Without storage, the page remembers it until it closes. */
export function readList(name: string, store = browser()): string[] {
  try {
    const value: unknown = JSON.parse(store?.getItem(`okto-nexus-${name}`) ?? '[]');
    return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : [];
  } catch {return [];}
}
export function writeList(name: string, value: string[], store = browser()): void {
  try {store?.setItem(`okto-nexus-${name}`, JSON.stringify(value));} catch {/* No room, or not allowed. */}
}
export function useRememberedList(name: string): [string[], (value: string[]) => void] {
  const [value, setValue] = useState(() => readList(name));
  return [value, useCallback((next: string[]) => {setValue(next); writeList(name, next);}, [name])];
}

/** The groups that the person closed on one page. `keys` are the groups of now: one that went away is forgotten. */
export function useClosedGroups(page: string, keys: readonly string[]) {
  const [closed, setClosed] = useRememberedList(`closed-groups-${page}`);
  const change = (key: string, open: boolean) =>
    setClosed([...closed.filter(item => item !== key && keys.includes(item)), ...(open ? [] : [key])]);
  return {isOpen: (key: string) => !closed.includes(key), change};
}
