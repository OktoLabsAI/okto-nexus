import assert from 'node:assert/strict';
import test from 'node:test';
import {moduleURL} from './homeR1Support.mjs';

const {administratorStatus, waitingActions} = await import(await moduleURL('administratorApi.ts', {'./api': 'data:text/javascript,export const call = () => {}'}));
const action = (id, state) => ({id, title: `Change ${id}`, state, reason: null, details: [], problem: null});
const message = (id, ...actions) => ({id, author: 'administrator', state: 'done', text: '', created_at: '', actions});

test('one line says what happens now', () => {
  assert.equal(administratorStatus({working: false, messages: [message(1, action(1, 'done'))]}), null);
  assert.equal(administratorStatus({working: true, messages: []}), 'The Administrator is working…');
  assert.equal(administratorStatus({working: true, messages: [message(1, action(1, 'done'), action(2, 'running'))]}), 'Change 2…');
  assert.equal(administratorStatus({working: false, messages: [message(1, action(1, 'waiting'))]}), 'One change waits for you.');
  assert.equal(administratorStatus({working: false, messages: [message(1, action(1, 'waiting')), message(2, action(2, 'waiting'))]}), '2 changes wait for you.');
});

test('only open questions wait, also those of an earlier answer', () => {
  assert.deepEqual(waitingActions([message(1, action(1, 'waiting'), action(2, 'refused')), message(2, action(3, 'waiting'), action(4, 'failed'))]).map(item => item.id), [1, 3]);
});
