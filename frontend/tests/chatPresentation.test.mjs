import assert from 'node:assert/strict';
import test from 'node:test';
import {moduleURL} from './homeR1Support.mjs';

const harness = await moduleURL('harnessIdentity.ts');
const chat = await import(await moduleURL('chatPresentation.ts', {'./agentConsolePresentation': await moduleURL('agentConsolePresentation.ts'), './agentIdentity': await moduleURL('agentIdentity.ts', {'./harnessIdentity': harness})}));
const agent = (agent_id, extra = {}) => ({agent_id, is_active: true, metadata: {}, ...extra});
const own = extra => ({agent_id: 'reviewer', name: 'Reviewer', harness: 'pi', harness_label: 'Pi', answering: false, waiting_messages: 0, open_conversation: null, answers_paused: false, ...extra});

test('the last conversation is first and nobody talks to the operator', () => {
  const list = chat.contactList([own()], [agent('operator'), agent('zed', {metadata: {display_name: 'Ana'}}), agent('reviewer'), agent('old', {is_active: false}),
    agent('talked', {is_active: false})], [{peer: 'reviewer', count: 1, last_at: '2026-01-02'}, {peer: 'talked', count: 1, last_at: '2026-01-03'}]);
  assert.deepEqual(list.map(item => item.name), ['talked', 'Reviewer', 'Ana']);
  assert.equal(list[1].console.name, 'Reviewer');
  assert.deepEqual(list[1].identity.harness, {id: 'pi', label: 'Pi'});
  // An answer to another agent is activity too.
  const [busy] = chat.contactList([own({conversations: [{last_opened_at: '2026-01-05'}]})], [agent('reviewer')], [{peer: 'reviewer', count: 1, last_at: '2026-01-02'}]);
  assert.equal(busy.lastAt, '2026-01-05');
});

test('one line says what happens with the last message', () => {
  const say = extra => chat.chatStatus({id: 'reviewer', name: 'Reviewer', console: own(extra)}, []);
  assert.equal(say({}), null);
  assert.equal(say({answering: true, waiting_messages: 1}), 'Reviewer is working…');
  assert.equal(say({open_conversation: 'x', activity: {state: 'working'}}), 'Reviewer is working…');
  assert.equal(say({open_conversation: 'x', activity: {state: 'asks'}}), 'Reviewer waits for you in its terminal.');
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

test('the history says who receives a message between agents and shows a sender once', () => {
  const row = (from, ...to) => ({from_agent_id: from, deliveries: to.map(recipient_agent_id => ({recipient_agent_id, status: 'unread'}))});
  const to = message => chat.otherRecipients({id: 'claude'}, message);
  assert.equal(to(row('operator', 'claude')), null);
  assert.equal(to(row('claude', 'operator')), null);
  assert.equal(to(row('pi', 'claude')), null);
  assert.deepEqual(to(row('claude', 'pi', 'ana')), ['pi', 'ana']);
  assert.deepEqual(to(row('claude')), []);
  assert.equal(chat.continues(undefined, row('claude', 'pi')), false);
  assert.equal(chat.continues(row('claude', 'pi', 'ana'), row('claude', 'ana', 'pi')), true);
  assert.equal(chat.continues(row('claude', 'pi'), row('claude', 'operator')), false);
  assert.equal(chat.continues(row('pi', 'claude'), row('claude', 'pi')), false);
  // The line about the last message follows the person, not the other agents.
  assert.match(chat.chatStatus({id: 'laptop', name: 'Laptop', console: null}, [row('operator', 'laptop'), row('laptop', 'pi')]), /next time it checks/);
});

test('a handoff notice is a sentence and any other text stays as it is', () => {
  const read = message => chat.messageContent({preview: '', ...message});
  const notice = extra => read({body: JSON.stringify({kind: 'handoff.directed', handoff_id: 'hof_1', next_step: 'handoff_claim', ...extra})}).text;
  assert.equal(notice({}), 'Handed over some work.');
  assert.equal(notice({kind: 'handoff.completed', result: 'The notes are ready.'}), 'Finished the work.\n\nThe notes are ready.');
  assert.equal(notice({kind: 'handoff.rejected', reason: 'No access.'}), 'Did not accept the work.\n\nNo access.');
  assert.equal(notice({kind: 'handoff.new_state'}), 'The state of a handoff changed.');
  for (const text of ['Hello', '{ not json', '{"kind":"note"}', '{"a":1}']) assert.deepEqual(read({body: text}), {text, state: null});
  assert.equal(read({preview: 'only a preview'}).text, 'only a preview');
});

test('work that was handed over shows its words and its present state', () => {
  const body = JSON.stringify({kind: 'handoff.directed', handoff_id: 'hof_1'});
  const read = (status, text = 'Review the cart.') => chat.messageContent({body, preview: '', handoff: {handoff_id: 'hof_1', status, text}});
  assert.deepEqual(read('OPEN'), {text: 'Review the cart.', state: 'Not started'});
  assert.equal(read('CLAIMED').state, 'In progress');
  assert.equal(read('COMPLETED').state, 'Done');
  assert.equal(read('NEW_STATE').state, 'Unknown state');
  assert.equal(read('OPEN', '').text, 'Handed over some work.');
  // The result is a message of its own, so it does not repeat the state.
  assert.equal(chat.messageContent({body: JSON.stringify({kind: 'handoff.completed', result: 'Done.'}), preview: '', handoff: {handoff_id: 'h', status: 'COMPLETED', text: 'x'}}).state, null);
});

test('the composer offers only the ways that reach the agent', () => {
  assert.deepEqual(chat.askOptions(null, true), {separate: null, because: null});
  assert.equal(chat.askOptions({answers_messages: true, nexus_tools: true}, true).separate, 'choice');
  assert.equal(chat.askOptions({answers_messages: true, nexus_tools: false}, false).separate, 'choice');
  assert.equal(chat.askOptions({answers_messages: true, nexus_tools: false}, true).separate, 'always');
  const silent = chat.askOptions({answers_messages: false, nexus_tools: true}, false);
  assert.equal(silent.separate, 'always'); assert.match(silent.because, /does not receive messages/);
});

test('the history reads as words and does not repeat a line', () => {
  const lines = message => chat.historyLines({subject: null, preview: '', ...message});
  assert.deepEqual(lines({subject: 'One question.', preview: 'One question.'}), {title: 'One question.', detail: ''});
  assert.deepEqual(lines({subject: 'Plan', preview: 'First\n second'}), {title: 'Plan', detail: 'First second'});
  const body = JSON.stringify({kind: 'handoff.directed', handoff_id: 'hof_1'});
  const work = lines({subject: 'handoff hof_1 directed to you', body, handoff: {handoff_id: 'hof_1', status: 'CLAIMED', text: 'Review the cart.\nWrite notes.'}});
  assert.deepEqual(work, {title: 'Review the cart.', detail: 'In progress · Write notes.'});
  assert.deepEqual(lines({subject: 'x', body: '{"kind":"handoff.completed","result":"All good."}'}), {title: 'Finished the work.', detail: 'All good.'});
});

test('the conversation with all agents says who works', () => {
  const person = (name, answering) => ({name, console: answering === null ? null : own({answering})});
  assert.equal(chat.workingLine([person('Ana', false), person('Laptop', null)]), null);
  assert.equal(chat.workingLine([person('Ana', true), person('Bo', false)]), 'Ana is working…');
  assert.equal(chat.workingLine([person('Ana', true), person('Bo', true)]), 'Ana, Bo are working…');
  assert.equal(chat.workingLine(['a', 'b', 'c', 'd'].map(name => person(name, true))), '4 agents are working…');
});
