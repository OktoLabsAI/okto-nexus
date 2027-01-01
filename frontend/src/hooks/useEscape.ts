import {useEffect, useRef} from 'react';

type Close = () => void;
const open: {current: Close}[] = [];

export function closeTopWindow(event: Pick<KeyboardEvent, 'key' | 'defaultPrevented'>): void {
  if (event.key === 'Escape' && !event.defaultPrevented) open[open.length - 1]?.current();
}

/** Escape closes the last window that opened. A window inside another one comes later. */
export function useEscape(onClose: Close | null): void {
  const latest = useRef<Close>(() => undefined), active = onClose !== null;
  latest.current = onClose ?? (() => undefined);
  useEffect(() => {
    if (!active) return;
    open.push(latest);
    if (open.length === 1) window.addEventListener('keydown', closeTopWindow);
    return () => {
      open.splice(open.indexOf(latest), 1);
      if (!open.length) window.removeEventListener('keydown', closeTopWindow);
    };
  }, [active]);
}
