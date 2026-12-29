import {readFile} from 'node:fs/promises';
import assert from 'node:assert/strict';
import test from 'node:test';
import ts from 'typescript';

const source = await readFile(new URL('../src/chatPresentation.ts', import.meta.url), 'utf8');
const compiled = ts.transpileModule(source, {compilerOptions: {module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022}}).outputText;
const chat = await import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`);
const agent = (agent_id, extra = {}) => ({agent_id, is_active: true, metadata: {}, ...extra});
const own = extra => ({agent_id: 'reviewer', name: 'Reviewer', answering: false, waiting_messages: 0, open_conversation: null, answers_paused: false, ...extra});

test('the last conversation is first and nobody talks to the operator', () => {
  const list = chat.contactList([own()], [agent('operator'), agent('zed', {metadata: {display_name: 'Ana'}}), agent('reviewer'), agent('old', {is_active: false}),
    agent('talked', {is_active: false})], [{peer: 'reviewer', count: 1, last_at: '2026-01-02'}, {peer: 'talked', count: 1, last_at: '2026-01-03'}]);
  assert.deepEqual(list.map(item => item.name), ['talked', 'Reviewer', 'Ana']);
  assert.equal(list[1].console.name, 'Reviewer');
  // An answer to another agent is activity too.
  const [busy] = chat.contactList([own({conversations: [{last_opened_at: '2026-01-05'}]})], [agent('reviewer')], [{peer: 'reviewer', count: 1, last_at: '2026-01-02'}]);
  assert.equal(busy.lastAt, '2026-01-05');
});

test('one line says what happens with the last message', () => {
  const say = extra => chat.chatStatus({id: 'reviewer', name: 'Reviewer', console: own(extra)}, []);
  assert.equal(say({}), null);
  assert.equal(say({answering: true, waiting_messages: 1}), 'Reviewer is working…');
  assert.match(say({waiting_messages: 1, open_conversation: 'x'}), /close the terminal/);
  assert.match(say({waiting_messages: 1, open_conversation: 'x', nexus_tools: true}), /Waiting for the terminal/);
  const asked = chat.chatStatus({id: 'reviewer', name: 'Reviewer', console: own({open_conversation: 'x', nexus_tools: true})}, [{from_agent_id: 'operator', deliveries: []}]);
  assert.equal(asked, 'Reviewer received this in its terminal.');
  assert.match(say({waiting_messages: 1, answers_paused: true}), /hourly limit/);
  assert.equal(say({waiting_messages: 1}), 'Waiting…');
  const outside = (from, status) => chat.chatStatus({id: 'laptop', name: 'Laptop', console: null}, [{from_agent_id: from, deliveries: [{recipient_agent_id: 'laptop', status}]}]);
  assert.match(outside('operator', 'unread'), /next time it checks/);
  assert.equal(outside('operator', 'read'), null);
  assert.equal(outside('laptop', 'unread'), null);
});

test('the history names the other agent and leaves the messages of the person alone', () => {
  const name = id => ({pi: 'Pi', claude: 'Claude'})[id] ?? id;
  const row = (from, ...to) => ({from_agent_id: from, deliveries: to.map(recipient_agent_id => ({recipient_agent_id, status: 'unread'}))});
  const party = message => chat.otherParty({id: 'claude'}, message, name);
  assert.equal(party(row('operator', 'claude')), null);
  assert.equal(party(row('claude', 'operator')), null);
  assert.equal(party(row('claude', 'pi')), 'To Pi');
  assert.equal(party(row('claude', 'pi', 'ana')), 'To Pi and ana');
  assert.equal(party(row('claude', 'pi', 'ana', 'zed')), 'To 3 agents');
  assert.equal(party(row('pi', 'claude')), 'From Pi');
  assert.equal(party(row('claude')), 'Not delivered');
  // The line about the last message follows the person, not the other agents.
  assert.match(chat.chatStatus({id: 'laptop', name: 'Laptop', console: null}, [row('operator', 'laptop'), row('laptop', 'pi')]), /next time it checks/);
});
