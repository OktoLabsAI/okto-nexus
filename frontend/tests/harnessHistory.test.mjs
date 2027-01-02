import assert from 'node:assert/strict';
import test from 'node:test';
import {moduleURL} from './homeR1Support.mjs';
const {firstHistory, offeredHistory, sizeLabel, terminalNote} = await import(await moduleURL('harnessHistory.ts'));
const size = (id, messages, tokens, all = false) => ({id, messages, tokens, all});

test('a size says how many messages it brings and what they cost', () => {
  const label = (...values) => sizeLabel(size('short', ...values));
  assert.equal(label(20, 2900), 'Last 20 messages, about 2,900 tokens');
  assert.equal(label(12, 800, true), 'All 12 messages, about 800 tokens');
  assert.equal(label(1234, 60000, true), 'All 1,234 messages, about 60,000 tokens');
  assert.equal(label(1, 1, true), '1 message, about 1 token');
  assert.equal(label(1, 3000), 'Last message, about 3,000 tokens');
});

test('the choice starts with the medium size, or with the largest one', async () => {
  const first = async (...sizes) => firstHistory(await offeredHistory(Promise.resolve({sizes})));
  const short = size('short', 20, 2900), medium = size('medium', 100, 14500), long = size('long', 300, 41000, true);
  assert.equal(await first(short, medium, long), 'medium');
  assert.equal(await first(short, long), 'long');
  assert.equal(await first(size('short', 12, 800, true)), 'short');
  assert.equal(await first(), 'none');
});

test('a list that Nexus cannot give leaves the three sizes without a number of tokens', async () => {
  for (const reason of [{status: 500}, {status: 0}, new TypeError('Failed to fetch'), null]) {
    const options = await offeredHistory(Promise.reject(reason));
    assert.deepEqual(options.map(item => [item.id, item.label]), [['short', 'Last 20 messages'], ['medium', 'Last 100 messages'], ['long', 'Last 500 messages']]);
    assert.equal(firstHistory(options), 'medium');
  }
});

test('an older Nexus without this question gets no answer to it', async () => {
  assert.equal(await offeredHistory(Promise.reject({status: 404})), null);
});

test('the last line says what saving does to the open terminal', () => {
  const agent = (state, changes) => ({open_conversation: 'x', harness_label: 'Claude Code', activity: {state, since: null, tasks: []}, ...changes});
  assert.equal(terminalNote(null, false), null);
  assert.equal(terminalNote(agent('off', {open_conversation: null}), true), null);
  assert.match(terminalNote(agent('working'), false), /^The harness is running now\. Stop it/);
  assert.equal(terminalNote(agent('idle'), true), 'Saving ends the terminal of Claude Code.');
  for (const state of ['working', 'asks']) assert.match(terminalNote(agent(state), true), /^Saving ends the terminal of Claude Code\. .* stops\.$/);
});
