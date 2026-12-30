import {readFile} from 'node:fs/promises';
import assert from 'node:assert/strict';
import test from 'node:test';
import ts from 'typescript';

const source = await readFile(new URL('../src/mcpConnection.ts', import.meta.url), 'utf8');
const compiled = ts.transpileModule(source, {compilerOptions: {module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022}}).outputText;
const mcp = await import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`);
const key = 'nxs_' + '0'.repeat(48);

test('each client receives one command for this Server', () => {
  const origin = 'http://127.0.0.1:8202';
  assert.equal(mcp.mcpCommand('claude', origin, key), `claude mcp add --transport http okto-nexus "${origin}/mcp" --header "x-api-key: ${key}"`);
  assert.equal(mcp.mcpCommand('pi', origin, key), `pi mcp add okto-nexus --url "${origin}/mcp" --header "x-api-key=${key}"`);
  assert.equal(mcp.mcpCommand('codex', origin, key), `[mcp_servers.okto-nexus]\nurl = "${origin}/mcp"\nhttp_headers = { "x-api-key" = "${key}" }`);
  assert.equal(mcp.mcpCommand('antigravity', origin, key), `agy mcp add --header "x-api-key: ${key}" okto-nexus "${origin}/mcp"`);
  assert.match(mcp.mcpInstruction('codex'), /config\.toml/);
  assert.match(mcp.mcpInstruction('pi'), /^Run this/);
  assert.equal(JSON.parse(mcp.mcpCommand('other', origin, key)).mcpServers['okto-nexus'].url, `${origin}/mcp`);
});

test('a client is connected while it keeps calling Nexus', () => {
  const now = Date.parse('2026-12-29T18:00:00Z');
  const at = (last_seen_at, is_active = true) => mcp.mcpActivity({is_active, last_seen_at}, now);
  assert.deepEqual(at(null), {text: 'Not connected yet', live: false});
  assert.deepEqual(at('2026-12-29T17:58:00Z'), {text: 'Connected', live: true});
  assert.equal(at('2026-12-29T17:40:00Z').text, 'Last active 20 minutes ago');
  assert.equal(at('2026-12-29T17:00:00Z').text, 'Last active 1 hour ago');
  assert.equal(at('2026-12-26T17:00:00Z').text, 'Last active 3 days ago');
  assert.equal(at('2026-12-29T17:59:00Z', false).text, 'Disabled');
  // The start of an MCP session is not agent activity, but the client is connected.
  assert.equal(mcp.mcpActivity({is_active: true, last_seen_at: null, mcp: {at: '2026-12-29T17:59:00Z'}}, now).text, 'Connected');
});

test('the identity keeps the name that the person typed', () => {
  assert.equal(mcp.connectionId('  Portátil do João '), 'portatil-do-joao');
  assert.equal(mcp.connectionId('!!!'), '');
});
