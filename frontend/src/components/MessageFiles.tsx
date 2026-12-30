import {useRef, useState, type ClipboardEvent, type DragEvent} from 'react';
import {FileText, Image, Paperclip, X} from 'lucide-react';
import {api, type MessageRow} from '../api';
import {addFiles, fileSize, isPicture, transferred, type Attachment} from '../messageFiles';

/** What waits to be sent, and the ways to add to it. */
export function useAttachments(onProblem: (message: string | null) => void) {
  const [files, setFiles] = useState<Attachment[]>([]);
  const [over, setOver] = useState(false);
  const depth = useRef(0);
  const add = (added: File[], folders = false) => {
    const next = addFiles(files, added);
    setFiles(next.files);
    onProblem([next.problem, folders ? 'A folder cannot be attached. Attach its files.' : null].filter(Boolean).join(' ') || null);
  };
  /** Each file goes to Files of this project first. The message then carries only its identity. */
  const upload = async (workspace: string) => {
    const ids: string[] = [];
    for (const item of files) {
      if (item.uploaded?.workspace !== workspace) {
        const {artifact_id} = await api.uploadMetaHarnessArtifact(workspace, item.file);
        item.uploaded = {workspace, id: artifact_id};
      }
      ids.push(item.uploaded.id);
    }
    return ids;
  };
  const withFiles = (event: DragEvent) => [...event.dataTransfer.types].includes('Files');
  const drop = {
    onDragEnter: (event: DragEvent) => {if (withFiles(event)) {event.preventDefault(); depth.current += 1; setOver(true);}},
    onDragOver: (event: DragEvent) => {if (withFiles(event)) event.preventDefault();},
    onDragLeave: (event: DragEvent) => {if (withFiles(event) && --depth.current <= 0) {depth.current = 0; setOver(false);}},
    onDrop: (event: DragEvent) => {
      if (!withFiles(event)) return;
      event.preventDefault(); depth.current = 0; setOver(false);
      const found = transferred(event.dataTransfer);
      add(found.files, found.folders);
    },
  };
  const paste = (event: ClipboardEvent) => {
    const found = transferred(event.clipboardData);
    // A copy from a spreadsheet has a picture beside the text. The person wants the text. A copied file has its name as text.
    const cells = ['text/plain', 'text/html'].every(type => event.clipboardData.types.includes(type));
    if (found.files.length && !cells) {event.preventDefault(); add(found.files, found.folders);}
  };
  return {files, add, over, drop, paste, upload, clear: () => setFiles([]), remove: (key: string) => setFiles(current => current.filter(item => item.key !== key))};
}
export type Attachments = ReturnType<typeof useAttachments>;

export function AttachButton({attachments, disabled}: {attachments: Attachments; disabled: boolean}) {
  const input = useRef<HTMLInputElement>(null);
  return <><input ref={input} type="file" multiple hidden data-testid="attach-input" onChange={event => {
    attachments.add([...event.target.files ?? []]); event.target.value = '';}}/>
    <button type="button" className="btn btn-secondary" aria-label="Attach files" title="Attach files. You can also drop or paste them here." disabled={disabled} onClick={() => input.current?.click()}><Paperclip size={15}/></button></>;
}

export function AttachedFiles({attachments, busy}: {attachments: Attachments; busy: boolean}) {
  if (!attachments.files.length) return null;
  return <ul aria-label="Attached files" className="mb-2 flex flex-wrap gap-2">{attachments.files.map(({key, file}) =>
    <li key={key} className="inline-flex max-w-full items-center gap-2 rounded-lg border border-surface-200 bg-surface-50 py-1 pl-2.5 pr-1 text-xs dark:border-surface-700 dark:bg-surface-800">
      {file.type.startsWith('image/') ? <Image size={14} aria-hidden="true" className="shrink-0"/> : <FileText size={14} aria-hidden="true" className="shrink-0"/>}
      <span className="truncate" title={file.name}>{file.name}</span><span className="shrink-0 text-surface-500">{fileSize(file.size)}</span>
      <button type="button" aria-label={`Remove ${file.name}`} disabled={busy} onClick={() => attachments.remove(key)} className="rounded p-1 hover:bg-surface-200 dark:hover:bg-surface-700"><X size={12}/></button></li>)}</ul>;
}

/** The files of one message. A click opens the file in Files. */
export function MessageFiles({message, onOpen}: {message: Pick<MessageRow, 'files' | 'artifacts' | 'workspace_id'>; onOpen: (artifactId: string) => void}) {
  const files: NonNullable<MessageRow['files']> = message.files ?? message.artifacts?.map(artifact_id => ({artifact_id})) ?? [];
  if (!files.length) return null;
  return <ul aria-label="Files" className="mt-2 flex flex-wrap gap-2">{files.map(file => <li key={file.artifact_id} className="max-w-full">
    {!file.name ? <span className="inline-flex items-center gap-1.5 text-xs text-surface-500"><FileText size={14} aria-hidden="true"/>This file is not in Files any more</span>
      : <button type="button" onClick={() => onOpen(file.artifact_id)} title={`Open ${file.name} in Files`}
        className="block max-w-full overflow-hidden rounded-lg border border-surface-300/70 bg-white text-left text-xs hover:border-accent-400 dark:border-surface-600 dark:bg-surface-900">
        {isPicture(file) && <img src={api.artifactAddress(message.workspace_id, file.artifact_id)} alt="" loading="lazy" className="max-h-48 min-h-12 w-full max-w-72 object-contain"/>}
        <span className="flex items-center gap-2 px-2.5 py-1.5"><FileText size={14} aria-hidden="true" className="shrink-0 text-surface-500"/><span className="truncate">{file.name}</span>
          <span className="shrink-0 text-surface-500">{fileSize(file.size_bytes ?? 0)}</span></span></button>}</li>)}</ul>;
}
