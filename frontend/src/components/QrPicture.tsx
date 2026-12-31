import {useMemo} from 'react';
import {encode} from 'uqr';

/** Pixels. A whole number keeps all dots equal, and a camera needs that. */
const DOT = 4;

/** Drawn here, so that no service sees the text. Black on white also in dark mode, for the camera. */
export function QrPicture({text, label}: {text: string; label: string}) {
  const {size, path} = useMemo(() => {
    const {size, data} = encode(text, {ecc: 'M', border: 4});
    let path = '';
    data.forEach((row, y) => {
      for (let x = 0; x < size; x++) {
        const start = x;
        while (row[x]) x++;
        if (x > start) path += `M${start} ${y}h${x - start}v1h${start - x}z`;
      }
    });
    return {size, path};
  }, [text]);
  return <svg role="img" aria-label={label} viewBox={`0 0 ${size} ${size}`} width={size * DOT} shapeRendering="crispEdges" className="block h-auto max-w-full rounded-lg ring-1 ring-surface-200 dark:ring-surface-600" data-testid="qr-picture">
    <path fill="#fff" d={`M0 0h${size}v${size}H0z`}/><path fill="#000" d={path}/></svg>;
}
