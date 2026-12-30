// Which files the page plays as a video.

const NAMES = /\.(mp4|m4v|webm|mov|ogv|mkv)$/i;

/** The name decides only when the type says nothing. ``video/mp2t`` is what many
 * systems call a TypeScript file because of its ``.ts``. */
export function isVideo(file: {media_type: string; filename: string}): boolean {
  const type = file.media_type.toLowerCase().split(';', 1)[0].trim();
  return type.startsWith('video/') ? type !== 'video/mp2t' : (!type || type === 'application/octet-stream') && NAMES.test(file.filename);
}
