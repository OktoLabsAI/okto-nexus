// Which settings a person meets first. The others keep their place in the expert view.
import type {SettingItem} from './api';

/** In the words of the person who decides, and not of the program. */
export const ESSENTIAL: Readonly<Record<string, {label: string; help: string; choices?: Record<string, string>}>> = {
  feature_hitl: {label: 'Ask for my approval', help: 'Actions that a policy marks wait for you in Needs attention.'},
  console_message_choice: {label: 'Choose when each agent receives messages', help: 'Shows “Receive messages at once” in the form of an agent. While it is hidden, a new agent receives them at once.'},
  feature_memory: {label: 'Shared memory', help: 'Agents write and search notes that all of them can read. It needs a restart of Nexus.'},
  embedding_mode: {label: 'Search messages by meaning', help: 'Finds a message also when you use other words. It needs the embeddings package of Nexus and a restart.',
    choices: {off: 'Off', local: 'On, with a model on this machine', stub: 'Test only'}},
  retention_messages_keep_days: {label: 'Days to keep messages', help: 'A cleanup deletes older messages for good.'},
  auto_prune_on_start: {label: 'Clean up when Nexus starts', help: 'Deletes the data that is older than the days that you chose.'},
};
/** They have their own panel on the first page, above the operator account. */
export const ACCESS: typeof ESSENTIAL = {
  dashboard_local_only: {label: 'Open Nexus only on this computer', help: 'Other computers cannot open this dashboard, not even with the operator account. Agents and connected computers keep working.'},
};
/** The mobile app has its own panel. */
export const MOBILE: typeof ESSENTIAL = {
  mobile_app_enabled: {label: 'Enable the mobile app', help: 'Use Nexus from your phone. While it is off, Nexus opens no port and no connection for phones.'},
  mobile_server_address: {label: 'Server address', help: ''},
};
/** The address appears only while the app is on, or will be after saving. */
export const mobileItems = (items: SettingItem[], values: Record<string, unknown> = {}): SettingItem[] => {
  const app = items.find(item => item.key === 'mobile_app_enabled'), address = items.find(item => item.key === 'mobile_server_address');
  return !app ? [] : address && (values[app.key] ?? app.value) ? [app, address] : [app];
};
export const serverAddressHelp = (address: unknown): string => String(address ?? '').trim()
  ? 'The app also works away from home, through this server.' : 'Without a server address, the app works only in your local network.';
/** Every setting that has the words of a person. */
export const NAMED: typeof ESSENTIAL = {...ESSENTIAL, ...ACCESS, ...MOBILE};
const SECURITY = ['trust_mode', 'transport_security', 'remote_machine_policy', 'connection_key_ttl_seconds', 'poll_token_ttl_seconds', 'expose_workspace_path'];
/** It changed a page that no longer exists, and metrics have their own window. */
const hidden = (item: SettingItem) => item.key === 'meta_harness_receipt_display' || item.group === 'metrics';

export const EXPERT_TABS = ['Attention', 'Connections', 'Coordination', 'Observations', 'Security', 'Retention'] as const;
export type ExpertTab = typeof EXPERT_TABS[number];

export function expertTab(item: SettingItem): ExpertTab | null {
  if (hidden(item) || Object.hasOwn(NAMED, item.key)) return null;
  if (SECURITY.includes(item.key)) return 'Security';
  if (item.key.startsWith('retention_')) return 'Retention';
  if (item.group === 'interface') return 'Attention';
  if (item.group === 'observations' || item.key === 'feature_observations') return 'Observations';
  return item.group === 'features' ? 'Coordination' : 'Connections';
}

/** The limits of external observations matter only while they are enabled. */
export function expertItems(items: SettingItem[], tab: ExpertTab, values: Record<string, unknown> = {}): SettingItem[] {
  const own = items.filter(item => expertTab(item) === tab);
  if (tab !== 'Observations') return own;
  const master = own.find(item => item.key === 'feature_observations');
  return master && (values[master.key] ?? master.value) ? own : own.filter(item => item === master);
}

const TABLES: Record<string, string> = {messages: 'messages', events: 'events', read_deliveries: 'read messages in inboxes', closed_sessions: 'ended sessions'};
/** What a cleanup deleted, or would delete. */
export function cleanupSummary(result: Record<string, unknown>, trial: boolean): string {
  const tables = (result.tables ?? {}) as Record<string, {deleted?: number}>;
  const parts = Object.entries(TABLES).flatMap(([name, label]) => tables[name]?.deleted ? [`${tables[name].deleted} ${label}`] : []);
  const others = Object.entries(tables).reduce((sum, [name, row]) => sum + (Object.hasOwn(TABLES, name) ? 0 : row.deleted ?? 0), 0);
  if (others) parts.push(`${others} other records`);
  return parts.length ? `${trial ? 'A cleanup would delete' : 'Deleted'} ${parts.join(', ')}.` : trial ? 'There is nothing to delete.' : 'There was nothing to delete.';
}
