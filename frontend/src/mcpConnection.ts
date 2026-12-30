// How a harness that already runs in the person's own terminal joins Nexus.
export type McpClient = 'claude' | 'codex' | 'antigravity' | 'pi' | 'other';
export const MCP_CLIENTS: readonly {id: McpClient; label: string; harness: 'claude_code' | 'codex' | 'antigravity' | 'pi' | null}[] = [
  {id: 'claude', label: 'Claude Code', harness: 'claude_code'}, {id: 'codex', label: 'Codex', harness: 'codex'},
  {id: 'antigravity', label: 'Antigravity', harness: 'antigravity'}, {id: 'pi', label: 'Pi', harness: 'pi'}, {id: 'other', label: 'Another client', harness: null},
];

/** The key and the address come from this Server, so they need no other quoting. */
export function mcpCommand(client: McpClient, origin: string, key: string): string {
  const url = `${origin}/mcp`;
  if (client === 'claude') return `claude mcp add --transport http okto-nexus "${url}" --header "x-api-key: ${key}"`;
  if (client === 'pi') return `pi mcp add okto-nexus --url "${url}" --header "x-api-key=${key}"`;
  if (client === 'antigravity') return `agy mcp add --header "x-api-key: ${key}" okto-nexus "${url}"`;
  // The command of Codex accepts no header.
  if (client === 'codex') return `[mcp_servers.okto-nexus]\nurl = "${url}"\nhttp_headers = { "x-api-key" = "${key}" }`;
  return JSON.stringify({mcpServers: {'okto-nexus': {type: 'http', url, headers: {'x-api-key': key}}}}, null, 2);
}

export function mcpInstruction(client: McpClient): string {
  if (client === 'codex') return 'Add this to ~/.codex/config.toml, and start Codex again.';
  if (client === 'other') return 'Add this to the MCP configuration of the client, and start it again.';
  return 'Run this in the project folder, and start the harness again.';
}

const ACTIVE_MS = 5 * 60_000;
/** A client that uses MCP calls Nexus when it needs to. It holds no open connection. */
export function mcpActivity(agent: {is_active: boolean; last_seen_at: string | null; mcp?: {at: string} | null}, now = Date.now()): {text: string; live: boolean} {
  if (!agent.is_active) return {text: 'Disabled', live: false};
  const seen = Math.max(...[agent.last_seen_at, agent.mcp?.at].map(value => value ? Date.parse(value) || 0 : 0));
  if (!seen) return {text: 'Not connected yet', live: false};
  const age = Math.max(0, now - seen);
  if (age < ACTIVE_MS) return {text: 'Connected', live: true};
  const minutes = Math.floor(age / 60_000), hours = Math.floor(minutes / 60), days = Math.floor(hours / 24);
  const [count, unit] = days ? [days, 'day'] : hours ? [hours, 'hour'] : [minutes, 'minute'];
  return {text: `Last active ${count} ${unit}${count === 1 ? '' : 's'} ago`, live: false};
}

/** The identity is what the person typed, in the form that Nexus accepts. */
export function connectionId(name: string): string {
  return name.normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 64);
}
