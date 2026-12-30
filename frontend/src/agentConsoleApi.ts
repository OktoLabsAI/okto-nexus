// Persistent agents and their terminal. The native conversation id is a handle
// for the API and is never shown to the person.
import {call} from './api';
import type {TeamTask} from './teamPresentation';

export interface ConsoleHarness {id: string; label: string; available: boolean; version: string | null; unconfirmed: boolean; permission_modes: string[]}
export interface ConsoleConversation {id: string; created_at: string; last_opened_at: string}
/** `open`: the terminal runs and its harness reported nothing yet. `tasks` includes the separate sessions. */
export interface ConsoleActivity {state: 'working' | 'asks' | 'idle' | 'open' | 'off'; since: string | null; tasks: TeamTask[]}
export interface ConsoleAgent {
  agent_id: string; workspace_id: string; name: string; active: boolean; color: string | null; avatar: string | null;
  harness: string; harness_label: string; project: string;
  model: string | null; instructions: string | null; permission_mode: string | null; thinking: string | null; answers_messages: boolean; accepts_calls: boolean; nexus_tools: boolean;
  // `calls` are separate sessions that run now. They leave the conversation alone.
  answering: boolean; calls: number; waiting_messages: number; answers_paused: boolean;
  conversations: ConsoleConversation[]; open_conversation: string | null; activity: ConsoleActivity;
}
export interface ConsoleModel {id: string; name: string; description: string | null; group: string | null; thinking: string[]}
export interface ConsoleModels {default_thinking: string[]; models: ConsoleModel[]}
/** A session that the person started in their own terminal. ``open``: `null` when the harness does not tell. */
export interface HarnessSession {
  id: string; folder: string; name: string | null; request: string | null; model: string | null; thinking: string | null;
  permission_mode: string | null; used_at: string; open: boolean | null;
}
export interface Folder {name: string; path: string}
/** ``parents`` goes from the disk to the open folder, which is the last one. */
export interface FolderList {path: string; home: string; parents: Folder[]; folders: Folder[]; truncated: boolean}
export interface ConsoleList {allowed: boolean; harnesses: ConsoleHarness[]; items: ConsoleAgent[]}
export interface ConsoleDefinition {
  harness: string; project_root: string; model: string | null; instructions: string | null; permission_mode: string | null;
  thinking: string | null; answers_messages: boolean; accepts_calls: boolean; nexus_tools: boolean;
  // A field that is not sent does not change.
  name?: string; color?: string | null; avatar?: string | null;
}
export interface ConsoleAnswer {state: 'waiting' | 'running' | 'answered' | 'failed' | 'skipped'; answer: string | null}

const path = (agentId: string, action: string) => `/api/v1/consoles/${encodeURIComponent(agentId)}/${action}`;
const send = <T>(url: string, method: string, body: unknown = {}) => call<T>(url, {method, body: JSON.stringify(body)});

export const agentConsoleApi = {
  list: (signal?: AbortSignal) => call<ConsoleList>('/api/v1/consoles', {signal}),
  folders: (folder: string | null, hidden: boolean, signal?: AbortSignal) =>
    call<FolderList>(`/api/v1/consoles/folders?${new URLSearchParams({...(folder ? {path: folder} : {}), ...(hidden ? {hidden: 'true'} : {})})}`, {signal}),
  models: (harness: string, signal?: AbortSignal) =>
    call<ConsoleModels>(`/api/v1/consoles/harnesses/${encodeURIComponent(harness)}/models`, {signal}),
  sessions: (harness: string, signal?: AbortSignal) =>
    call<{sessions: HarnessSession[]; more: boolean}>(`/api/v1/consoles/harnesses/${encodeURIComponent(harness)}/sessions`, {signal}),
  create: (definition: ConsoleDefinition & {name: string; session?: {id: string; copy: boolean}}) =>
    send<{agent_id: string}>('/api/v1/consoles', 'POST', definition),
  save: (agentId: string, definition: ConsoleDefinition) =>
    send<{agent_id: string}>(path(agentId, 'profile'), 'PUT', definition),
  open: (agentId: string, conversation: string, columns: number, rows: number) =>
    send<{conversation: string}>(path(agentId, 'open'), 'POST', {conversation, columns, rows}),
  /** ``work`` records a handoff with a state and a result. ``files`` are in Files of the project of the agent. */
  ask: (agentId: string, text: string, {stateless = false, work = false, files = [] as string[]} = {}) =>
    send<{message_id: string | null; handoff_id: string | null; approval_required: boolean}>(path(agentId, 'ask'), 'POST', {text, stateless, work, artifact_ids: files}),
  answer: (agentId: string, messageId: string, signal?: AbortSignal) =>
    call<ConsoleAnswer>(path(agentId, `answers/${encodeURIComponent(messageId)}`), {signal}),
  end: (agentId: string) => send<{ended: boolean}>(path(agentId, 'end'), 'POST'),
  remove: (agentId: string) => call<unknown>(`/api/v1/agents/${encodeURIComponent(agentId)}`, {method: 'DELETE'}),
  streamUrl: (agentId: string) =>
    `${window.location.protocol === 'https:' ? 'wss' : 'ws'}://${window.location.host}${path(agentId, 'stream')}`,
};
