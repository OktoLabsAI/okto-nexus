// Persistent agents and their terminal. The native conversation id is a handle
// for the API and is never shown to the person.
import {call} from './api';
import type {TeamTask} from './teamPresentation';

export interface ConsoleHarness {id: string; label: string; available: boolean; version: string | null; unconfirmed: boolean; permission_modes: string[]}
/** Another computer that runs harnesses for this Nexus. ``name`` is `null` after it was removed. */
export interface AgentMachine {id: string; name: string | null; online: boolean}
export interface ConsoleMachine {
  id: string; name: string; host_name: string | null; platform: string | null; last_seen_at: string | null;
  removed: boolean; online: boolean; agents: number; harnesses: ConsoleHarness[];
}
/** A computer that waits for the person. Both screens show the same code. */
export interface PendingMachine {id: string; name: string; host_name: string | null; platform: string | null; code: string; address: string}
export interface MachineList {machines: ConsoleMachine[]; pending: PendingMachine[]; expects_seconds: number; problem: string | null; address: string}
export interface ConsoleConversation {id: string; created_at: string; last_opened_at: string}
/** `open`: the terminal runs and its harness reported nothing yet. `tasks` includes the separate sessions. */
export interface ConsoleActivity {state: 'working' | 'asks' | 'idle' | 'open' | 'off'; since: string | null; tasks: TeamTask[]}
export interface ConsoleAgent {
  agent_id: string; workspace_id: string; name: string; active: boolean; color: string | null; avatar: string | null; group?: string | null;
  harness: string; harness_label: string; project: string;
  /** `null` is the computer of Nexus. */
  machine: AgentMachine | null;
  model: string | null; instructions: string | null; permission_mode: string | null; thinking: string | null; answers_messages: boolean; accepts_calls: boolean; nexus_tools: boolean;
  /** The agent that created this one. */
  creates_agents: boolean; creates_elsewhere: boolean; created_by: string | null;
  // `calls` are separate sessions that run now. They leave the conversation alone.
  answering: boolean; calls: number; waiting_messages: number; answers_paused: boolean;
  /** The last message of the person in the open terminal has no answer yet, and Nexus will ask the agent for it. */ answer_pending?: boolean;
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
/** What another harness reads of the chat before its first answer. */
export type HarnessHistory = 'none' | 'short' | 'medium' | 'long';
/** ``all``: this size has every message. ``tokens`` is an estimate. */
export interface HistorySize {id: Exclude<HarnessHistory, 'none'>; messages: number; tokens: number; all: boolean}
export interface ConsoleList {allowed: boolean; harnesses: ConsoleHarness[]; items: ConsoleAgent[]; message_choice: boolean}
export interface ConsoleDefinition {
  harness: string; project_root: string; model: string | null; instructions: string | null; permission_mode: string | null;
  thinking: string | null; answers_messages: boolean; accepts_calls: boolean; nexus_tools: boolean; creates_agents: boolean; creates_elsewhere: boolean; machine_id: string | null;
  // A field that is not sent does not change.
  name?: string; color?: string | null; avatar?: string | null; group?: string | null;
  // Only with another harness. Without it, the terminal of the earlier one stays open.
  history?: HarnessHistory;
}
export interface ConsoleAnswer {state: 'waiting' | 'running' | 'answered' | 'failed' | 'skipped'; answer: string | null}

const path = (agentId: string, action: string) => `/api/v1/consoles/${encodeURIComponent(agentId)}/${action}`;
const on = (machine: string | null) => machine ? {machine} : undefined;
const ask = (url: string, values: Record<string, string> = {}) => {const query = new URLSearchParams(values).toString(); return query ? `${url}?${query}` : url;};
const MACHINES = '/api/v1/consoles/machines';
const send = <T>(url: string, method: string, body: unknown = {}) => call<T>(url, {method, body: JSON.stringify(body)});

export const agentConsoleApi = {
  list: (signal?: AbortSignal) => call<ConsoleList>('/api/v1/consoles', {signal}),
  machines: (signal?: AbortSignal) => call<MachineList>(MACHINES, {signal}),
  /** Open the port and expect a new computer for some minutes. */
  expectMachine: () => send<unknown>(`${MACHINES}/connect`, 'POST'),
  decideMachine: (pendingId: string, allow: boolean) =>
    send<{id: string} | null>(`${MACHINES}/pending/${encodeURIComponent(pendingId)}/${allow ? 'allow' : 'refuse'}`, 'POST'),
  renameMachine: (machineId: string, name: string) => send<unknown>(`${MACHINES}/${encodeURIComponent(machineId)}`, 'PATCH', {name}),
  removeMachine: (machineId: string) => call<unknown>(`${MACHINES}/${encodeURIComponent(machineId)}`, {method: 'DELETE'}),
  // ``machine``: `null` is the computer of Nexus.
  folders: (machine: string | null, folder: string | null, hidden: boolean, signal?: AbortSignal) =>
    call<FolderList>(ask('/api/v1/consoles/folders', {...on(machine), ...(folder ? {path: folder} : {}), ...(hidden ? {hidden: 'true'} : {})}), {signal}),
  models: (machine: string | null, harness: string, signal?: AbortSignal) =>
    call<ConsoleModels>(ask(`/api/v1/consoles/harnesses/${encodeURIComponent(harness)}/models`, on(machine)), {signal}),
  sessions: (machine: string | null, harness: string, signal?: AbortSignal) =>
    call<{sessions: HarnessSession[]; more: boolean}>(ask(`/api/v1/consoles/harnesses/${encodeURIComponent(harness)}/sessions`, on(machine)), {signal}),
  create: (definition: ConsoleDefinition & {name: string; session?: {id: string; copy: boolean}}) =>
    send<{agent_id: string}>('/api/v1/consoles', 'POST', definition),
  save: (agentId: string, definition: ConsoleDefinition) =>
    send<{agent_id: string}>(path(agentId, 'profile'), 'PUT', definition),
  /** The sizes that the history of this agent has now, from the smallest. */
  history: (agentId: string, signal?: AbortSignal) => call<{sizes: HistorySize[]}>(path(agentId, 'history'), {signal}),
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
