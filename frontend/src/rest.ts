// A press that was meant for one message must not answer another one: the buttons rest for half a second after
// they appear or move. The mobile app has the same rule.
import { useLayoutEffect, useRef, type RefObject } from 'react';

const REST_MS = 500, MOVED_PX = 4;
type Places = Map<unknown, number>;

export class Rest {
  private places: Places = new Map();
  private until = 0;
  /** Where the buttons are now. Those that left do not count. */
  look(places: Places, now: number): void {
    if ([...places].some(([buttons, top]) => Math.abs(top - (this.places.get(buttons) ?? -Infinity)) > MOVED_PX)) this.until = now + REST_MS;
    this.places = places;
  }
  /** The person moved them. */
  scrolled(places: Places): void { this.places = places; }
  /** A press counts from the moment when it began. */
  allows(pressedAt: number): boolean { return pressedAt >= this.until; }
}

/** Use it in the element that holds the buttons. `data-rests` marks each group of them. */
export function useRest(box: RefObject<HTMLElement>): void {
  const rest = useRef(new Rest()).current;
  const places = (): Places => new Map([...box.current?.querySelectorAll('[data-rests]') ?? []].map(buttons => [buttons, buttons.getBoundingClientRect().top]));
  useLayoutEffect(() => rest.look(places(), performance.now()));
  useLayoutEffect(() => {
    const element = box.current!, watcher = new ResizeObserver(() => rest.look(places(), performance.now()));
    let pressedAt = 0;
    const pressed = () => { pressedAt = performance.now(); }, scrolled = () => rest.scrolled(places());
    const clicked = (event: MouseEvent) => {
      // Without a pointer (`detail` is 0) it is the keyboard.
      if ((event.target as Element).closest('[data-rests]') && !rest.allows(event.detail ? pressedAt : performance.now())) event.stopPropagation();
    };
    watcher.observe(element);
    element.addEventListener('pointerdown', pressed, true);
    element.addEventListener('click', clicked, true);
    document.addEventListener('scroll', scrolled, { capture: true, passive: true });
    return () => {
      watcher.disconnect();
      element.removeEventListener('pointerdown', pressed, true);
      element.removeEventListener('click', clicked, true);
      document.removeEventListener('scroll', scrolled, true);
    };
  }, []);
}
