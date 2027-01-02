// What the page about the phones says.
import {conversationLabel} from './agentConsolePresentation';
import {ApiError} from './api';
import type {Phone, PhoneList, PhoneServer} from './phonesApi';

/** A name that says the model already needs no second one. */
export const phoneModel = (phone: {name: string; model: string}): string =>
  phone.name.toLowerCase().includes(phone.model.toLowerCase()) ? '' : phone.model;

export const phoneState = (phone: Pick<Phone, 'online' | 'last_seen_at'>, now = new Date()): string =>
  phone.online ? 'Connected' : phone.last_seen_at ? `Not connected · last seen ${conversationLabel(phone.last_seen_at, now)}` : 'Allowed, and its app did not connect yet';

/** Nexus is asked and cannot connect. The person can do something about it. */
export const serverFails = (server: PhoneServer | null): boolean => !!server && ['no_answer', 'unknown', 'refused'].includes(server.state);

export const codeMinutes = (seconds: number): string => {
  const minutes = Math.max(1, Math.ceil(seconds / 60));
  return `This code works once, for ${minutes} more ${minutes === 1 ? 'minute' : 'minutes'}.`;
};

/** `null` while the phone can be away from home too. */
export function phonePlace({server, sign_in: account}: Pick<PhoneList, 'server' | 'sign_in'>): string | null {
  if (server?.state === 'connected' || account?.connection === 'connected') return null;
  const fails = serverFails(server) || account?.connection === 'trying';
  return `${fails ? 'The server does not work now, so the' : 'The'} phone must be in the same network as this computer, for example in the same Wi\u2011Fi.`;
}

/** The address comes from a server of somebody else, and this page has the power of a shell. So it never runs something like `javascript:`. */
export const isLoginPage = (address: string): boolean => address.startsWith('https://');

export type ConnectStep = 'opening' | 'failed' | 'scan' | 'compare' | 'over' | 'allowed' | 'refused';
/** Answers in a row without a QR code and without a phone. One is normal: the phone reads the code and shows up a moment later. */
export const GONE = 2;
export function connectStep({list, qr, gone, failed, decided}: {
  list: PhoneList | null; qr: string | null; gone: number; failed: boolean; decided: 'allowed' | 'refused' | null;
}): ConnectStep {
  if (decided) return decided;
  if (list?.pending) return 'compare';
  if (gone >= GONE) return 'over';
  return qr ? 'scan' : failed ? 'failed' : 'opening';
}

/** The browser has an own text for a server that is away, and each browser another one. */
export const saidWhy = (reason: unknown): string =>
  reason instanceof ApiError ? reason.message : 'Nexus does not answer. Check if it still runs on this computer.';
