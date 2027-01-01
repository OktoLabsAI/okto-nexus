import assert from 'node:assert/strict';
import test from 'node:test';
import {moduleURL} from './homeR1Support.mjs';

const harness = await moduleURL('harnessIdentity.ts');
const team = await import(await moduleURL('teamPresentation.ts', {'./agentConsolePresentation': await moduleURL('agentConsolePresentation.ts'),
  './mcpConnection': await moduleURL('mcpConnection.ts'), './agentIdentity': await moduleURL('agentIdentity.ts', {'./harnessIdentity': harness})}));
const now = Date.parse('2026-12-29T12:00:00Z'), ago = minutes => new Date(now - minutes * 60_000).toISOString();
const agent = (agent_id, extra = {}) => ({agent_id, is_active: true, metadata: {}, last_seen_at: null, ...extra});
const own = (agent_id, state, extra = {}) => ({agent_id, name: agent_id, harness: 'pi', harness_label: 'Pi', active: true, answering: false, calls: 0, waiting_messages: 0,
  answers_paused: false, conversations: [], open_conversation: state === 'off' ? null : 'x', activity: {state, since: ago(4), tasks: []}, ...extra});

test('Home is the first page from the first active agent', () => {
  const none = [agent('operator'), agent('gone', {is_active: false})];
  assert.deepEqual([[], none, [...none, agent('a')], [...none, agent('a'), agent('b')]].map(team.firstPage), ['Consoles', 'Consoles', 'Home', 'Home']);
  assert.deepEqual(team.activeAgents([...none, agent('a')]).map(item => item.agent_id), ['a']);
});

test('who waits for the person is first, then who works', () => {
  const task = {text: 'Review the cart', from: 'pi', separate: false, since: ago(4)};
  const consoles = [own('idle', 'idle'), own('off', 'off'), own('busy', 'working', {activity: {state: 'working', since: ago(4), tasks: [task]}}), own('asks', 'asks'),
    own('called', 'off', {calls: 1, activity: {state: 'off', since: null, tasks: [{...task, separate: true}]}})];
  const rows = team.teamRows(consoles, [agent('operator'), agent('gone', {is_active: false}), agent('mine', {last_seen_at: ago(0)}), agent('late', {last_seen_at: ago(90)}),
    ...consoles.map(item => agent(item.agent_id))], now);
  assert.deepEqual(rows.map(row => [row.id, row.doing]), [['asks', 'asks'], ['busy', 'working'], ['called', 'working'], ['idle', 'ready'], ['mine', 'ready'], ['late', 'away'], ['off', 'away']]);
  assert.deepEqual(rows.map(row => row.text), ['Waits for you in its terminal', 'Working', 'Working', 'Ready', 'Connected', 'Last active 1 hour ago', 'Not used yet']);
  assert.deepEqual(rows[1].tasks, [task]);
  assert.deepEqual([rows[1].since, rows[3].since], [ago(4), null]);
});

test('both directions of two agents are one line, without the person or removed agents', () => {
  const link = (from, to, count, minutes) => ({from, to, count, last_at: ago(minutes)});
  const pairs = team.teamPairs([link('a', 'b', 2, 5), link('b', 'a', 3, 1), link('operator', 'a', 9, 0), link('c', 'a', 1, 9), link('a', 'removed', 4, 1), link('a', 'a', 1, 1)], id => 'abc'.includes(id));
  assert.deepEqual(pairs, [{a: 'a', b: 'b', count: 5, lastAt: ago(1), lastFrom: 'b'}, {a: 'a', b: 'c', count: 1, lastAt: ago(9), lastFrom: 'c'}]);
  assert.equal(team.dayLine(pairs, 1), 'Last 24 hours: 6 messages between agents · 1 handoff done');
  assert.equal(team.dayLine([], 0), null);
});

test('the map keeps the agents that talk when not all of them fit', () => {
  const ids = Array.from({length: 15}, (_, index) => `agent-${String(index).padStart(2, '0')}`);
  const shown = team.mapAgents(ids, [{a: ids[13], b: ids[14], count: 5}]);
  assert.equal(shown.length, team.MAP_AGENTS);
  assert.deepEqual(shown.slice(-2), [ids[13], ids[14]]);
  assert.deepEqual(team.mapAgents(ids.slice(0, 3), []), ids.slice(0, 3));
  for (let count = 1; count <= team.MAP_AGENTS; count++) for (let index = 0; index < count; index++) {
    const {x, y} = team.ringPlace(index, count);
    assert.ok(x > 40 && x < team.MAP.width - 40 && y > 20 && y < team.MAP.height - 40, `${index} of ${count}`);
  }
  // Two agents stand side by side, in a part of the map that has room for the face and the name.
  const [left, right] = [0, 1].map(index => team.ringPlace(index, 2)), part = team.mapPart(2);
  assert.ok(left.x < right.x && Math.abs(left.y - right.y) < .01);
  assert.ok(left.y - part.top > 40 && part.top + part.height - left.y > 40 && part.height < team.mapPart(3).height / 2);
});

test('lines grow with the messages and stop growing', () => {
  assert.ok(team.linkWidth(1) < team.linkWidth(8) && team.linkWidth(8) < team.linkWidth(500));
  assert.equal(team.linkWidth(500), team.linkWidth(5000));
  assert.deepEqual([team.isFresh(ago(.5), now), team.isFresh(ago(2), now)], [true, false]);
  assert.match(team.linkPath({x: 0, y: 0}, {x: 10, y: 10}), /^M0\.0 0\.0Q[\d.]+ [\d.]+ 10\.0 10\.0$/);
});

test('time is short and never wrong for a missing date', () => {
  assert.deepEqual([ago(0), ago(4), ago(130), ago(3000), null].map(value => team.elapsed(value, now)), ['just now', '4 min', '2 h', '2 d', '']);
});

test('a sign follows the line between two agents', () => {
  const from = {x: 40, y: 40}, to = {x: 300, y: 200}, [, bx, by] = team.linkPath(from, to).match(/Q([\d.]+) ([\d.]+)/).map(Number);
  assert.deepEqual([team.linkPoint(from, to, 0), team.linkPoint(from, to, 1)], [from, to]);
  const middle = team.linkPoint(from, to, .5);
  assert.ok(Math.abs(middle.x - (from.x + 2 * bx + to.x) / 4) < .1 && Math.abs(middle.y - (from.y + 2 * by + to.y) / 4) < .1);
});
