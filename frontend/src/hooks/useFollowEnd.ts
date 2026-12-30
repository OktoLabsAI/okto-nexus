import {useEffect, useRef} from 'react';

/** Keeps the end of a conversation in view, until the person moves up. ``last`` changes with each new message. */
export function useFollowEnd(last: string | number | undefined) {
  const box = useRef<HTMLDivElement>(null), content = useRef<HTMLDivElement>(null);
  const reading = useRef({atEnd: true, top: 0});
  const toEnd = () => {if (box.current) box.current.scrollTop = box.current.scrollHeight;};
  useEffect(() => {reading.current.atEnd = true; toEnd();}, [last]);
  // The end also moves without a new message: "is working…", a picture, a larger field to write in.
  useEffect(() => {
    const observer = new ResizeObserver(() => {if (reading.current.atEnd) toEnd();});
    observer.observe(box.current!); observer.observe(content.current!);
    return () => observer.disconnect();
  }, []);
  const scrolled = () => {
    const {scrollTop, scrollHeight, clientHeight} = box.current!;
    // Only the person moves up. When the end moves away, the list follows it.
    if (scrollHeight - scrollTop - clientHeight < 40) reading.current.atEnd = true;
    else if (scrollTop < reading.current.top) reading.current.atEnd = false;
    reading.current.top = scrollTop;
  };
  return {box, content, scrolled};
}
