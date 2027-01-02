// The phones that use this Nexus. Only the computer of Nexus gets an answer here.
import {call} from './api';

export interface Phone {
  id: string; name: string; model: string; app_version: string | null; created_at: string;
  /** `null`: its app did not use the connection yet. */
  last_seen_at: string | null; online: boolean;
  /** Others know the way from outside already, and this one does not. */
  open_at_home: boolean;
}
/** A phone that waits for the person. Both screens show the same code. */
export interface PendingPhone {id: string; name: string; model: string; code: string}
/** An own server, by variable or flag. `text` is a complete sentence, and `reason` is one only for `no_answer`. */
export interface PhoneServer {
  state: 'waiting' | 'connecting' | 'connected' | 'no_answer' | 'unknown' | 'refused';
  address: string; computer: string | null; reason: string | null; text: string;
}
/** The sign-in for the use away from home. `text` is complete, and `failed` is the end of a new sign-in while the older one still counts. */
export interface PhoneSignIn {
  state: 'none' | 'out' | 'in' | 'ended'; email: string | null; connection: 'idle' | 'connecting' | 'connected' | 'trying' | null;
  text: string; works: boolean; problem: boolean; button: 'try_again' | 'use_here' | null; failed: string | null;
}
/** `expects_seconds`: how long the QR code still works. `way` is how the app can work away from home. Then `server` or `sign_in` has the state,
 * and both are `null` while the mobile app is off or could not start. */
export interface PhoneList {
  enabled: boolean; phones: Phone[]; pending: PendingPhone | null; expects_seconds: number;
  port: number; problem: string | null; way: 'none' | 'own' | 'sign_in'; server: PhoneServer | null; sign_in: PhoneSignIn | null;
}

const PHONES = '/api/v1/phones';
const phone = (id: string) => `${PHONES}/${encodeURIComponent(id)}`;

export const phonesApi = {
  list: (signal?: AbortSignal) => call<PhoneList>(PHONES, {signal}),
  /** Make a new QR code. The older one and a phone that waits end. */
  connect: (signal?: AbortSignal) => call<{qr: string}>(`${PHONES}/connect`, {method: 'POST', signal}),
  decide: (pendingId: string, allow: boolean) =>
    call<{id: string} | null>(`${PHONES}/pending/${encodeURIComponent(pendingId)}/${allow ? 'allow' : 'refuse'}`, {method: 'POST'}),
  rename: (id: string, name: string) => call<null>(phone(id), {method: 'PATCH', body: JSON.stringify({name})}),
  remove: (id: string) => call<null>(phone(id), {method: 'DELETE'}),
  /** The address of the login page. `null`: the list of the phones has the reason. */
  signIn: () => call<{address: string | null}>(`${PHONES}/sign-in`, {method: 'POST'}),
  signOut: () => call<null>(`${PHONES}/sign-out`, {method: 'POST'}),
  tryServer: () => call<null>(`${PHONES}/server/retry`, {method: 'POST'}),
};
