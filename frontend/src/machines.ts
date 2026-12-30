// The other computers whose harnesses this Nexus uses.
import type {ConsoleMachine} from './agentConsoleApi';
import {conversationLabel} from './agentConsolePresentation';

/** What the Connector accepts as a name: "My Mac mini" becomes "My-Mac-mini". */
export const machineName = (text: string): string =>
  text.trim().replace(/\s+/g, '-').replace(/[^A-Za-z0-9._-]/g, '').replace(/^[._-]+/, '').slice(0, 40);

export const connectCommand = (address: string, name: string): string =>
  `okto-nexus-connector connect ${address}${name ? ` --name ${name}` : ''}`;

/** "mini.local · macOS". The name of the computer adds nothing when both are the same. */
export const machineDetails = (machine: {name: string; host_name: string | null; platform: string | null}): string => {
  const host = machine.host_name?.replace(/\.(local|lan|home)$/i, '');
  return [host && host.toLowerCase() !== machine.name.toLowerCase() ? host : null, machine.platform].filter(Boolean).join(' · ');
};

export function machineState(machine: Pick<ConsoleMachine, 'online' | 'removed' | 'last_seen_at'>, now = new Date()): string {
  if (machine.removed) return 'Removed. Its agents work again after you connect it, or when you give them another computer.';
  if (machine.online) return 'Connected';
  return machine.last_seen_at ? `Not connected · last seen ${conversationLabel(machine.last_seen_at, now)}` : 'Not connected';
}

export const agentCount = (count: number): string => count === 0 ? 'No agents' : count === 1 ? '1 agent' : `${count} agents`;
