import {useCallback, useEffect, useRef, useState} from 'react';

/** One source of a page that reads it again and again, with its own error.
 * A slow answer shows until a newer one comes, and it never takes the page back. */
export function useLatest<T>(read: () => Promise<T>) {
  const [state, setState] = useState<{value: T | null; error: string | null}>({value: null, error: null});
  const asked = useRef(0), shown = useRef(0), open = useRef(true);
  useEffect(() => {open.current = true; return () => {open.current = false;};}, []);
  const load = useCallback(() => {
    const turn = ++asked.current;
    const show = (next: (old: typeof state) => typeof state) => {if (open.current && turn > shown.current) {shown.current = turn; setState(next);}};
    read().then(value => show(() => ({value, error: null})), reason => show(old => ({...old, error: (reason as Error).message})));
  }, [read]);
  return {...state, load};
}
