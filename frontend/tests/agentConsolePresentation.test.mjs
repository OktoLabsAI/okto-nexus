import {readFile} from 'node:fs/promises';
import assert from 'node:assert/strict';
import test from 'node:test';
import ts from 'typescript';

const source = await readFile(new URL('../src/agentConsolePresentation.ts', import.meta.url), 'utf8');
const compiled = ts.transpileModule(source, {compilerOptions: {module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022}}).outputText;
const view = await import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`);

test('a conversation is named by when it was used', () => {
  const now = new Date(2026, 11, 29, 18, 0);
  const at = (...parts) => view.conversationLabel(new Date(...parts).toISOString(), now);
  assert.equal(at(2026, 11, 29, 9, 5), 'Today 09:05');
  assert.equal(at(2026, 11, 28, 23, 59), 'Yesterday 23:59');
  assert.equal(at(2026, 2, 12, 9, 10), '12 Mar 09:10');
  assert.match(at(2025, 2, 12, 9, 10), /^12 Mar 2025 09:10$/);
  assert.equal(view.conversationLabel('broken', now), 'Earlier conversation');
});

test('a project is named by its folder on every system', () => {
  assert.equal(view.folderName('/Users/ana/projects/shop/'), 'shop');
  assert.equal(view.folderName('C:\\work\\shop'), 'shop');
  assert.equal(view.folderName('/'), '/');
});

test('only a lost connection connects again', () => {
  for (const code of [4403, 4404, 1008]) assert.ok(view.streamClosed(code));
  for (const code of [1000, 1001, 1006, 1012]) assert.equal(view.streamClosed(code), null);
});

test('the window tries to connect again for ever, and fast at first', () => {
  assert.deepEqual([0, 1, 2, 3, 4, 5, 50].map(view.reconnectDelay), [500, 1000, 2000, 4000, 8000, 15000, 15000]);
});

test('an agent of another computer says where it works and when that computer is away', () => {
  const studio = online => ({id: 'm', name: 'studio', online});
  assert.equal(view.projectPlace({project: '/home/ana/shop', machine: studio(true)}), 'shop on studio');
  assert.equal(view.projectPlace({project: '/home/ana/shop', machine: null}), 'shop');
  assert.equal(view.machineProblem(studio(true)), null);
  assert.equal(view.machineProblem({id: 'm', name: null, online: false}), 'Its computer was removed');
  const agent = {active: true, open_conversation: 'x', answering: true, calls: 0, waiting_messages: 2, answers_paused: false, conversations: [], activity: {state: 'working'}, machine: studio(false)};
  assert.deepEqual(view.agentActivity(agent), {text: 'studio is not connected · 2 messages waiting', live: false});
  assert.deepEqual([view.isWorking(agent), view.isWorking({...agent, machine: studio(true)})], [false, true]);
});

test('Shift+Enter uses the sequence that each harness reads', () => {
  assert.equal(view.newLineSequence('claude_code'), '\x1b\r');
  assert.equal(view.newLineSequence('pi'), '\x1b[13;2u');
});

test('the card shows one state that a person understands', () => {
  const now = new Date(2026, 11, 29, 18, 0);
  const agent = {active: true, open_conversation: null, answering: false, calls: 0, waiting_messages: 0, answers_paused: false, conversations: []};
  const text = patch => view.agentActivity({...agent, ...patch}, now);
  assert.deepEqual(text({}), {text: 'Not used yet', live: false});
  assert.deepEqual(text({active: false, answering: true}), {text: 'Disabled', live: false});
  assert.deepEqual(text({open_conversation: 'x', waiting_messages: 1}), {text: 'Terminal open · 1 message waiting', live: true});
  assert.deepEqual(text({answering: true, waiting_messages: 2}), {text: 'Answering a message · 2 messages waiting', live: true});
  assert.deepEqual(text({calls: 2}), {text: 'Working on 2 separate tasks', live: true});
  assert.deepEqual(text({open_conversation: 'x', calls: 1}), {text: 'Terminal open · 1 separate task', live: true});
  const terminal = state => text({open_conversation: 'x', activity: {state}});
  assert.deepEqual([terminal('working'), terminal('idle'), terminal('open')].map(item => item.text), ['Working', 'Ready', 'Terminal open']);
  assert.deepEqual(terminal('asks'), {text: 'Waits for you in its terminal', live: true, asks: true});
  assert.deepEqual([{answering: true}, {answering: false, activity: {state: 'working'}}, {answering: false, activity: {state: 'asks'}}, null].map(view.isWorking), [true, true, false, false]);
  assert.deepEqual(text({waiting_messages: 3, answers_paused: true}), {text: 'Hourly limit reached · 3 messages waiting', live: false});
  assert.equal(text({conversations: [{last_opened_at: new Date(2026, 11, 29, 9, 5).toISOString()}]}).text, 'Last used Today 09:05');
});

test('each model offers its own thinking levels and a saved choice is never hidden', () => {
  const offer = {default_thinking: ['low', 'high'], models: [
    {id: 'opus', group: null, thinking: ['low', 'max']}, {id: 'old', group: 'Other versions', thinking: []}, {id: 'haiku', group: null, thinking: ['off']}]};
  assert.deepEqual(view.thinkingLevels(offer, '', ''), ['low', 'high']);
  assert.deepEqual(view.thinkingLevels(offer, 'opus', ''), ['low', 'max']);
  assert.deepEqual(view.thinkingLevels(offer, 'old', ''), []);
  assert.deepEqual(view.thinkingLevels(offer, 'typed-by-hand', 'ultra'), ['low', 'high', 'ultra']);
  assert.deepEqual(view.thinkingLevels(null, 'opus', 'max'), ['max']);
  assert.deepEqual(view.modelGroups(offer.models).map(([group, models]) => [group, models.map(item => item.id)]),
    [[null, ['opus', 'haiku']], ['Other versions', ['old']]]);
  assert.deepEqual(['off', 'medium', 'xhigh'].map(view.thinkingLabel), ['Off', 'Medium', 'Extra high']);
});
