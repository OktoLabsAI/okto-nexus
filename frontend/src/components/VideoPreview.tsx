import {useState, type MutableRefObject} from 'react';
import {VideoOff} from 'lucide-react';

/** Plays a stored video from its own address, so the browser loads only what it needs.
 * ``position`` keeps the moment when the small and the large view replace each other. */
export function VideoPreview({address, name, position, expanded}: {address: string; name: string; position: MutableRefObject<number>; expanded: boolean}) {
  const [failed, setFailed] = useState(false);
  if (failed) return <div className="flex items-start gap-2 rounded-lg border border-dashed border-surface-300 p-4 text-xs text-surface-500 dark:border-surface-700">
    <VideoOff size={15} aria-hidden="true" className="mt-0.5 shrink-0"/>This browser cannot play this video. Download it to watch it in another program.</div>;
  return <video controls playsInline preload="metadata" src={address} aria-label={name} data-testid="video-preview"
    onLoadedMetadata={event => {if (position.current) event.currentTarget.currentTime = position.current;}}
    onTimeUpdate={event => {position.current = event.currentTarget.currentTime;}} onError={() => setFailed(true)}
    className={`${expanded ? 'mx-auto max-h-full' : 'max-h-[55vh] w-full'} max-w-full rounded-lg bg-black`}/>;
}
