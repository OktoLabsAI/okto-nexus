import assert from 'node:assert/strict';
import test from 'node:test';
import {moduleURL} from './homeR1Support.mjs';

const colors = await moduleURL('graph/agentColor.ts'), harnessUrl = await moduleURL('harnessIdentity.ts');
const look = await import(await moduleURL('agentLook.ts', {'./graph/agentColor': colors}));
const harness = await import(harnessUrl);
const {identities, harnessText} = await import(await moduleURL('agentIdentity.ts', {'./harnessIdentity': harnessUrl}));
const {PALETTE} = await import(colors);

test('an agent without a choice always has the same face, and an unknown one changes nothing', () => {
  const own = look.drawing('claude');
  assert.equal(own.kind, 'face');
  assert.deepEqual(look.drawing('claude', null), own);
  for (const value of ['face:future', 'symbol:future', 'face:constructor', 'face', '', 'other:okto']) assert.deepEqual(look.drawing('claude', value), own);
  assert.equal(look.drawing('claude', 'face:okto').label, 'Okto');
  assert.equal(look.drawing('claude', 'symbol:bug').kind, 'symbol');
  const faces = new Set(Array.from({length: 200}, (_, index) => look.autoAvatar(`agent-${index}`)));
  assert.equal(faces.size, look.AVATARS.faces.length);
});

test('every value that the picker offers has the form that the server accepts and is drawn', () => {
  for (const value of [...look.AVATARS.faces, ...look.AVATARS.symbols]) {
    assert.match(value, /^(?:face|symbol):[a-z]{1,20}$/);
    assert.equal(look.avatarValue(look.drawing('x', value)), value);
  }
  for (const face of Object.values(look.FACES)) assert.ok(face.label && face.antennas.length && face.shapes.length);
});

test('a new agent gets a color and a face that nobody has', () => {
  const others = [];
  for (let index = 0; index < look.AVATARS.faces.length; index++) others.push({agent_id: `a${index}`, ...look.freshLook(others, index / 13)});
  assert.equal(new Set(others.map(item => item.avatar)).size, others.length);
  assert.equal(new Set(others.map(item => item.color)).size, others.length);
  const first = look.freshLook([], 1);
  assert.ok(PALETTE.includes(first.color) && look.AVATARS.faces.includes(first.avatar));
});

test('harness names from Nexus, its adapters and MCP clients lead to one mark', () => {
  const names = {claude_code: 'claude_code', 'Claude Code': 'claude_code', 'claude-code': 'claude_code', claude_stream: 'claude_code', pi: 'pi', 'pi-coding-agent': 'pi', pi_rpc: 'pi',
    codex_app_server: 'codex', 'codex-mcp-client': 'codex', Codex: 'codex', Claude: null, pipeline: null, Cursor: null, '': null};
  for (const [name, id] of Object.entries(names)) assert.equal(harness.harnessId(name), id, name);
  assert.equal(harness.harnessId(undefined), null);
  for (const mark of Object.values(harness.HARNESSES)) assert.match(mark.path, /^[A-Za-z0-9 .,-]+$/);
});

test('the connected client is more exact than the chosen harness, and a removed agent stays recognisable', () => {
  const row = (agent_id, metadata = {}, mcp = null) => ({agent_id, metadata, mcp, color: null, avatar: null});
  const who = identities([row('laptop', {display_name: 'Laptop', harness: 'pi'}), row('desk', {harness: 'pi'}, {client: 'Cursor'}), row('claude')],
    [{agent_id: 'claude', name: 'Claude', color: '#111111', avatar: 'face:okto', harness: 'claude_code', harness_label: 'Claude Code'}]);
  assert.deepEqual(identities([{...row('shop', {}, {client: 'Cursor'}), harness: 'claude_code'}])('shop').harness, {id: 'claude_code', label: 'Claude Code'});
  assert.deepEqual(who('laptop').harness, {id: 'pi', label: 'Pi'});
  assert.deepEqual(who('desk').harness, {id: null, label: 'Cursor'});
  assert.deepEqual([who('claude').avatar, who('claude').harness.id], ['face:okto', 'claude_code']);
  assert.deepEqual([who('gone').name, who('gone').harness.label], ['gone', null]);
  assert.equal(harnessText(who('claude')), 'Claude Code');
  assert.equal(harnessText({name: 'Pi', harness: {id: 'pi', label: 'Pi'}}), null);
});
