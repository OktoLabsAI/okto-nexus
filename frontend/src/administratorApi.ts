// The chat with the Administrator, which sets up Nexus for the person.
import {call} from './api';

export type ActionState = 'waiting' | 'running' | 'done' | 'failed' | 'refused';
export interface AdministratorAction {id: number; title: string; state: ActionState; reason: string | null; details: {name: string; value: string}[]; problem: string | null}
export interface AdministratorMessage {
  id: number; author: 'person' | 'administrator'; state: 'working' | 'done' | 'failed' | 'stopped'; text: string; created_at: string; actions: AdministratorAction[];
}
/** `supported`: the harness can work with the tools of Nexus and nothing else. */
export interface AdministratorHarness {id: string; label: string; available: boolean; supported: boolean}
export interface AdministratorChat {
  allowed: boolean; working: boolean; harnesses: AdministratorHarness[]; messages: AdministratorMessage[];
  administrator: {harness: string; harness_label: string; model: string | null} | null;
}

const PATH = '/api/v1/administrator';
const send = (path: string, body: unknown = {}, method = 'POST') => call<unknown>(PATH + path, {method, body: JSON.stringify(body)});

export const administratorApi = {
  read: (signal?: AbortSignal) => call<AdministratorChat>(PATH, {signal}),
  choose: (harness: string, model: string | null) => send('', {harness, model}, 'PUT'),
  send: (text: string) => send('/messages', {text}),
  stop: () => send('/stop'),
  decide: (actions: number[], allow: boolean) => send('/decisions', {action_ids: actions, allow}),
  newConversation: () => send('/conversation'),
};

export const waitingActions = (messages: AdministratorMessage[]) => messages.flatMap(message => message.actions.filter(action => action.state === 'waiting'));

/** The one line under the chat while something is open. */
export function administratorStatus({working, messages}: Pick<AdministratorChat, 'working' | 'messages'>): string | null {
  if (working) {
    const running = messages[messages.length - 1]?.actions.find(action => action.state === 'running');
    return running ? `${running.title}…` : 'The Administrator is working…';
  }
  const waiting = waitingActions(messages).length;
  return waiting ? waiting === 1 ? 'One change waits for you.' : `${waiting} changes wait for you.` : null;
}
