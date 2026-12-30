import assert from 'node:assert/strict';
import test from 'node:test';
import {moduleURL} from './homeR1Support.mjs';

const {agentChanges, momentRoute, momentWords, teamChanges} = await import(await moduleURL('teamMoments.ts'));
const now = Date.parse('2026-12-30T12:00:00Z'), at = seconds => new Date(now + seconds * 1000).toISOString();
const team = (seconds, {links = [], exchanges = [], active = [], ended = []} = {}) =>
  ({generated_at: at(seconds), window_hours: 24, links, exchanges, work: {active, ended, active_total: active.length, completed: 0}});
const link = (from, to, count, seconds) => ({from, to, count, last_at: at(seconds)});
const message = (id, from, to, seconds, extra = {}) => ({message_id: id, from_agent_id: from, created_at: at(seconds), preview: id, deliveries: [{recipient_agent_id: to}], ...extra});
const work = (handoff_id, status, created, updated = created, extra = {}) => ({handoff_id, status, from: 'pi', to: 'claude', text: 'x', created_at: at(created), updated_at: at(updated), ...extra});
const short = ({moments}) => moments.map(item => [item.kind, item.from, item.to, item.count]);
const name = id => id[0].toUpperCase() + id.slice(1), say = changes => changes.moments.map(item => momentWords(item, name));

test('the same reading has no news', () => {
  const value = team(0, {links: [link('pi', 'claude', 2, -9)], exchanges: [message('m1', 'pi', 'claude', -9)], active: [work('h1', 'OPEN', -9)]});
  assert.deepEqual(teamChanges(value, {...value, generated_at: at(3)}), {moments: [], marks: {}});
});

test('a question and its answer play in their order', () => {
  const before = team(0, {links: [link('pi', 'claude', 2, -90)]});
  const changes = teamChanges(before, team(9, {links: [link('claude', 'pi', 1, 6), link('pi', 'claude', 5, 4)],
    exchanges: [message('m2', 'claude', 'pi', 6), message('m1', 'pi', 'claude', 4)]}));
  assert.deepEqual(short(changes), [['message', 'pi', 'claude', 3], ['message', 'claude', 'pi', 1]]);
  assert.deepEqual(say(changes), ['Pi sent 3 messages to Claude.', 'Claude sent a message to Pi.']);
  assert.deepEqual(changes.marks, {m1: 'new', m2: 'new', numbers: 'new'});
});

test('a handoff is one thing from its start to its result, without its notices', () => {
  const directed = message('n1', 'pi', 'claude', 2, {handoff: {handoff_id: 'h1', status: 'OPEN', text: 'x'}});
  const created = team(3, {links: [link('pi', 'claude', 1, 2)], exchanges: [directed], active: [work('h1', 'OPEN', 2)]});
  const first = teamChanges(team(0), created);
  assert.deepEqual([say(first), first.marks.h1], [['Pi gave Claude a handoff.'], 'new']);
  const claimed = team(6, {...created, links: created.links, exchanges: created.exchanges, active: [work('h1', 'CLAIMED', 2, 5)]});
  assert.deepEqual(say(teamChanges(created, claimed)), ['Claude started the handoff from Pi.']);
  const completed = message('n2', 'claude', 'pi', 8, {handoff: {handoff_id: 'h1', status: 'COMPLETED', text: 'x'}});
  const done = teamChanges(claimed, team(9, {links: [...claimed.links, link('claude', 'pi', 1, 8)], exchanges: [completed, directed], ended: [work('h1', 'COMPLETED', 2, 8)]}));
  assert.deepEqual([say(done), done.marks.h1], [['Claude completed the handoff from Pi.'], 'done']);
  assert.deepEqual(momentRoute(done.moments[0]), {start: 'claude', end: 'pi'});
  // All of it between two readings.
  assert.deepEqual(short(teamChanges(team(0), team(9, {ended: [work('h1', 'COMPLETED', 2, 8)]}))).map(([kind]) => kind), ['handoff', 'done']);
  assert.deepEqual(say(teamChanges(claimed, team(9, {ended: [work('h1', 'REJECTED', 2, 8)]}))), ['The handoff from Pi ended without a result.']);
});

test('the person and any agent have their own words', () => {
  const changes = teamChanges(team(0), team(9, {links: [link('operator', 'pi', 1, 1)], exchanges: [], active: [work('h1', 'OPEN', 2, 2, {from: 'operator'}), work('h2', 'OPEN', 3, 3, {to: null}), work('h3', 'OPEN', 4, 4, {to: 'operator'})]}));
  assert.deepEqual(say(changes), ['You sent a message to Pi.', 'You gave Claude a handoff.', 'Pi created a handoff for any agent.', 'Pi gave you a handoff.']);
  assert.equal(momentWords({kind: 'done', from: 'operator', to: 'claude'}, name), 'Claude completed your handoff.');
});

test('an old record that appears again is not news, and the map plays only the last minute', () => {
  const old = team(0, {links: [], exchanges: []});
  assert.deepEqual(teamChanges(old, team(3, {links: [link('pi', 'claude', 4, -500)], exchanges: [message('m0', 'pi', 'claude', -500)], active: [work('h0', 'OPEN', -900)], ended: [work('h9', 'COMPLETED', -900, -800)]})), {moments: [], marks: {}});
  // The person was away for ten minutes.
  const back = teamChanges(old, team(600, {links: [link('pi', 'claude', 1, 60), link('claude', 'pi', 1, 590)], exchanges: [message('m2', 'claude', 'pi', 590), message('m1', 'pi', 'claude', 60)]}));
  assert.deepEqual([short(back), back.marks.m1, back.marks.m2], [[['message', 'claude', 'pi', 1]], 'new', 'new']);
});

test('the state of an agent marks its row', () => {
  const rows = states => Object.entries(states).map(([id, doing]) => ({id, doing}));
  const changes = agentChanges(rows({a: 'ready', b: 'working', c: 'working', d: 'away', e: 'ready'}), rows({a: 'working', b: 'asks', c: 'ready', d: 'ready', e: 'ready', f: 'away'}), at(0));
  assert.deepEqual(changes.marks, {'agent a': 'work', 'agent b': 'asks', 'agent c': 'done', 'agent d': 'new', 'agent f': 'new'});
  assert.deepEqual(say(changes), ['B waits for your answer.', 'D is ready.', 'F joined the team.']);
});
