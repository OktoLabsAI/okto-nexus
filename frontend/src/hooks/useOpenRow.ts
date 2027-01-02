import {useEffect, useRef, useState} from 'react';

/** Shows the row of what just opened in a list with groups. `open` opens its group first, and only after that is the row in its place.
 * It happens once for each `here`, so the list stays still when it only gets new data. */
export function useOpenRow<T extends HTMLElement>(here: string | undefined, sections: readonly unknown[], open: () => void) {
  const list = useRef<T>(null), came = useRef<string>(), [placed, setPlaced] = useState<string>();
  useEffect(() => {
    if (!here || !sections.length || came.current === here) return;
    came.current = here; open(); setPlaced(here);
  }, [sections, here]);
  useEffect(() => {list.current?.querySelector('[aria-current]')?.scrollIntoView({block: 'nearest', inline: 'nearest'});}, [placed]);
  return list;
}
