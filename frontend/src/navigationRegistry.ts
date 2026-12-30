/** Presentation only. Existing API authorization and feature checks remain authoritative. */
export const VIEW_IDS = ['Consoles', 'Chat', 'Artifacts', 'Attention', 'Advanced', 'Graph', 'Workspaces', 'History', 'Handoffs',
  'Rules', 'Remote', 'Memory', 'Settings'] as const;
export type ViewId = typeof VIEW_IDS[number];
export type NavigationSection = 'primary' | 'secondary' | 'advanced' | 'utility';
export interface NavigationFeatures { memoryEnabled: boolean }
export interface NavigationEntry {
  readonly id: ViewId;
  readonly label: string;
  readonly description: string;
  readonly section: NavigationSection;
  readonly feature?: 'memory';
  /** Pages with several subjects show one at a time. The first one opens first. */
  readonly tabs?: readonly string[];
}
export const NAVIGATION_REGISTRY: readonly NavigationEntry[] = [
  {id: 'Consoles', label: 'Agents', section: 'primary', description: 'Create agents and work in their terminal.'},
  {id: 'Chat', label: 'Conversations', section: 'primary', description: 'Talk to one agent, or to all of them.'},
  {id: 'Artifacts', label: 'Files', section: 'primary', description: 'Find the files that agents delivered.'},
  {id: 'Advanced', label: 'Advanced', section: 'secondary', description: 'See the history, the rules, other machines and the settings.'},
  {id: 'Attention', label: 'Needs attention', section: 'utility', description: 'Review questions, approvals and issues requiring attention.'},
  {id: 'Graph', label: 'Graph', section: 'advanced', description: 'See the agents and what moves between them.'},
  {id: 'Workspaces', label: 'Workspace statistics', section: 'advanced', description: 'See the activity and the health of each project.'},
  {id: 'Handoffs', label: 'Handoffs', section: 'advanced', description: 'Follow the work that one agent gave to another.'},
  {id: 'History', label: 'History', section: 'advanced', tabs: ['Messages', 'Events', 'Execution records'],
    description: 'Search every message, event and execution record.'},
  {id: 'Rules', label: 'Rules', section: 'advanced', tabs: ['Permissions', 'Policies', 'Guardrails', 'Approvals', 'Tags and capabilities'],
    description: 'Decide what agents may do, and what needs your approval.'},
  {id: 'Remote', label: 'Remote machines and Codex', section: 'advanced', tabs: ['Connections', 'Work', 'Diagnostics'],
    description: 'Run agents that Nexus starts on another machine, or in Codex.'},
  {id: 'Memory', label: 'Shared memory', section: 'advanced', feature: 'memory', description: 'Read what the agents wrote in the shared memory.'},
  {id: 'Settings', label: 'System settings', section: 'advanced', description: 'Change this Nexus: appearance, notifications, access and data.'},
];
export const PRIMARY_NAVIGATION = NAVIGATION_REGISTRY.filter(entry => entry.section === 'primary');
export const SECONDARY_NAVIGATION = NAVIGATION_REGISTRY.filter(entry => entry.section === 'secondary');

export interface Destination { id: ViewId; tab?: string }
/** Pages of earlier versions that are now one part of another page. */
const MOVED: Readonly<Record<string, Destination>> = {
  Messages: {id: 'History', tab: 'Messages'}, 'Message history': {id: 'History', tab: 'Messages'}, Events: {id: 'History', tab: 'Events'},
  'Execution log': {id: 'History', tab: 'Execution records'}, 'Execution records': {id: 'History', tab: 'Execution records'},
  Policies: {id: 'Rules', tab: 'Policies'}, Guardrails: {id: 'Rules', tab: 'Guardrails'}, Approvals: {id: 'Rules', tab: 'Approvals'},
  'Approval history': {id: 'Rules', tab: 'Approvals'}, Registry: {id: 'Rules', tab: 'Tags and capabilities'},
  'Tags and capabilities': {id: 'Rules', tab: 'Tags and capabilities'}, Runtimes: {id: 'Remote', tab: 'Diagnostics'},
  'Runtime administration': {id: 'Remote', tab: 'Diagnostics'}, Home: {id: 'Remote', tab: 'Work'}, 'Work overview': {id: 'Remote', tab: 'Work'},
  'Agent administration': {id: 'Consoles'}, 'Meta-harness': {id: 'Chat'}, 'Message console': {id: 'Chat'},
};

export function getNavigationEntry(id: ViewId): NavigationEntry {
  const entry = NAVIGATION_REGISTRY.find(value => value.id === id);
  if (!entry) throw new Error('Unknown navigation destination.');
  return entry;
}
/** Resolve ids, labels and pages that moved; never fall back to an unrelated destination. */
export function resolveDestination(value: unknown): Destination | null {
  if (typeof value !== 'string') return null;
  const entry = NAVIGATION_REGISTRY.find(item => item.id === value) ?? NAVIGATION_REGISTRY.find(item => item.label === value);
  if (entry) return {id: entry.id};
  return Object.hasOwn(MOVED, value) ? MOVED[value] : null;
}
export function isNavigationVisible(entry: NavigationEntry, features: NavigationFeatures): boolean {
  return entry.feature !== 'memory' || features.memoryEnabled;
}
export function getAdvancedEntries(features: NavigationFeatures): NavigationEntry[] {
  return NAVIGATION_REGISTRY.filter(entry => entry.section === 'advanced' && isNavigationVisible(entry, features));
}
export interface NavigationBreadcrumb { id: ViewId; label: string }
export function getNavigationBreadcrumb(id: ViewId): NavigationBreadcrumb[] {
  const entry = getNavigationEntry(id);
  const current = {id: entry.id, label: entry.label};
  return entry.section === 'advanced' ? [{id: 'Advanced', label: getNavigationEntry('Advanced').label}, current] : [current];
}
/** Used for sidebar selection only, never as an access-control decision. */
export function getNavigationSectionId(id: ViewId): ViewId {
  return getNavigationEntry(id).section === 'advanced' ? 'Advanced' : id;
}
