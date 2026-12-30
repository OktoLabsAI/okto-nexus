import assert from 'node:assert/strict';
import test from 'node:test';
import {moduleURL} from './homeR1Support.mjs';
const presentation = await moduleURL('agentConsolePresentation.ts');
const {agentNameFor, copyAdvice, matchingSessions, sessionRequest, sessionTitle} =
  await import(await moduleURL('harnessSessions.ts', {'./agentConsolePresentation': presentation}));
const now = Date.parse('2026-03-12T12:00:00Z');
const session = changes => ({id: 'x', folder: '/Users/ana/code/shop', name: null, request: null, model: null, thinking: null,
  permission_mode: null, used_at: '2026-03-12T11:00:00Z', open: false, ...changes});

test('a session has its title, or the last request without one', () => {
  assert.equal(sessionTitle(session({name: 'Checkout', request: 'Fix it'})), 'Checkout');
  assert.equal(sessionRequest(session({name: 'Checkout', request: 'Fix it'})), 'Fix it');
  assert.equal(sessionTitle(session({request: 'Fix it'})), 'Fix it');
  assert.equal(sessionRequest(session({request: 'Fix it'})), null);
  assert.equal(sessionTitle(session({})), 'Session without a title');
});

test('the agent gets the title or the project as its first name', () => {
  assert.equal(agentNameFor(session({name: 'Checkout'})), 'Checkout');
  assert.equal(agentNameFor(session({request: 'Please fix the basket when it is empty'})), 'shop');
});

test('a person finds a session by its words or its project', () => {
  const list = [session({id: 'a', name: 'Checkout', request: 'Fix the basket'}), session({id: 'b', folder: '/srv/api', request: 'Fix the login'})];
  const ids = text => matchingSessions(list, text).map(item => item.id);
  assert.deepEqual([ids(''), ids('fix  BASKET'), ids('api login'), ids('shop login')], [['a', 'b'], ['a'], ['b'], []]);
});

test('a session that is open, or can be, continues in a copy', () => {
  const advice = changes => {const {required, start} = copyAdvice(session(changes), 'Pi', now); return [required, start];};
  assert.deepEqual(advice({open: true}), [true, true]);
  assert.deepEqual(advice({open: false}), [false, false]);
  assert.deepEqual(advice({open: null}), [false, false]);
  assert.deepEqual(advice({open: null, used_at: '2026-03-12T11:45:00Z'}), [false, true]);
  assert.match(copyAdvice(session({open: null}), 'Pi', now).note, /^Pi does not tell/);
  assert.match(copyAdvice(session({open: true}), 'Codex', now).note, /after its terminal closed/);
  assert.doesNotMatch(copyAdvice(session({open: true}), 'Claude Code', now).note, /after its terminal closed/);
});
