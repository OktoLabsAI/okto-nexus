// The files that the person sends with a message. The Server has the same limits.

export const MAX_FILES = 20, MAX_FILE_BYTES = 25 * 1024 * 1024;

/** ``id`` is set after the upload, so a second try sends no second copy. */
export interface Attachment {key: string; file: File; uploaded?: {workspace: string; id: string}}

let count = 0;

/** Adds what fits, and says what does not. */
export function addFiles(current: Attachment[], added: File[]): {files: Attachment[]; problem: string | null} {
  const large = added.filter(file => file.size > MAX_FILE_BYTES);
  // The same file twice is a mistake of the person, and Nexus refuses it.
  const same = (one: File, other: File) => one.name === other.name && one.size === other.size && one.lastModified === other.lastModified;
  const files = [...current];
  let left = 0;
  for (const file of added) {
    if (file.size > MAX_FILE_BYTES || files.some(item => same(item.file, file))) continue;
    if (files.length === MAX_FILES) left += 1;
    else files.push({key: `file-${++count}`, file});
  }
  const problems = [large.length ? `${large.map(file => file.name).join(', ')} ${large.length === 1 ? 'is' : 'are'} larger than 25 MB.` : null,
    left ? `One message can have ${MAX_FILES} files.` : null].filter(Boolean);
  return {files, problem: problems.join(' ') || null};
}

/** A message needs words, also when the person sends only files. */
export const wordsWithFiles = (text: string, files: number) =>
  text.trim() || (files === 1 ? 'See the attached file.' : files > 1 ? 'See the attached files.' : '');

export const fileSize = (bytes: number) => bytes < 1024 ? `${bytes} B` : bytes < 1024 * 1024 ? `${Math.round(bytes / 1024)} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`;

/** A small picture can show in the conversation. */
export const isPicture = (file: {media_type?: string | null; size_bytes?: number}) =>
  /^image\/(png|jpeg|gif|webp|avif|bmp|svg\+xml)$/.test(file.media_type ?? '') && (file.size_bytes ?? 0) <= 10 * 1024 * 1024;

/** The files in a drag or in the clipboard. A folder has no content of its own. */
export function transferred(data: DataTransfer): {files: File[]; folders: boolean} {
  const entries = [...data.items].filter(item => item.kind === 'file');
  const folder = (item: DataTransferItem) => !!item.webkitGetAsEntry?.()?.isDirectory;
  return {files: entries.filter(item => !folder(item)).map(item => item.getAsFile()).filter((file): file is File => !!file), folders: entries.some(folder)};
}
