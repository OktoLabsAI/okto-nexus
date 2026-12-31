// The phones that use this Nexus. Only the computer of Nexus gets an answer here.
import {call} from './api';

export interface Phone {
  id: string; name: string; model: string; app_version: string | null; created_at: string;
  /** `null`: its app did not use the connection yet. */
  last_seen_at: string | null; online: boolean;
}
/** A phone that waits for the person. Both screens show the same code. */
export interface PendingPhone {id: string; name: string; model: string; code: string}
/** The way to the phones away from home. `text` is a complete sentence, and `reason` is one only for `no_answer`. */
export interface PhoneServer {
  state: 'off' | 'waiting' | 'connecting' | 'connected' | 'no_answer' | 'unknown' | 'refused';
  address: string | null; computer: string | null; reason: string | null; text: string;
}
/** `expects_seconds`: how long the QR code still works. `server` is `null` while the mobile app is off or could not start. */
export interface PhoneList {
  enabled: boolean; phones: Phone[]; pending: PendingPhone | null; expects_seconds: number;
  port: number; problem: string | null; server: PhoneServer | null;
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
  tryServer: () => call<null>(`${PHONES}/server/retry`, {method: 'POST'}),
};
