import assert from 'node:assert/strict';
import {existsSync, readFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
import test from 'node:test';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import ts from 'typescript';

// Same actual-source SSR approach as homeUI.test.mjs; no browser or network.
const require = createRequire(import.meta.url), modules = new Map();
function load(url, react = {...React, useLayoutEffect() {}}) {
  const filename = fileURLToPath(url);
  if (modules.has(filename)) return modules.get(filename).exports;
  const module = {exports: {}};
  modules.set(filename, module);
  const compiled = ts.transpileModule(readFileSync(filename, 'utf8'), {fileName: filename, compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX}}).outputText;
  const localRequire = name => {
    // The server renderer has no layout, and says so for each of these effects.
    if (name === 'react') return react;
    if (!name.startsWith('.')) return require(name);
    if (name.endsWith('.css')) return {};
    const path = ['.ts', '.tsx', '/index.ts'].map(extension => new URL(name + extension, url)).find(path => existsSync(path));
    assert.ok(path, name);
    return load(path);
  };
  new Function('require', 'module', 'exports', compiled)(localRequire, module, module.exports);
  return module.exports;
}
globalThis.window = {matchMedia: () => ({matches: true})};
const states = [], {useLatest} = load(new URL('../src/hooks/useLatest.ts', import.meta.url),
  {useState: first => [first, next => states.push(next(states.at(-1) ?? first))], useRef: current => ({current}), useEffect() {}, useCallback: run => run});
modules.clear();
const {HomePage} = load(new URL('../src/views/HomeView.tsx', import.meta.url));

const at = new Date().toISOString(), noop = () => {};
const agent = (agent_id, group = null) => ({agent_id, is_active: true, metadata: {display_name: agent_id.toUpperCase()}, last_seen_at: null, group});
const message = (from, to, preview) => ({message_id: `${from} ${to} ${preview}`, from_agent_id: from, deliveries: [{recipient_agent_id: to}], preview, created_at: at});
const terminal = (agent_id, state) => ({agent_id, name: agent_id.toUpperCase(), harness: 'pi', harness_label: 'Pi', active: true, answering: false, calls: 0, waiting_messages: 0,
  answers_paused: false, conversations: [], open_conversation: 'x', machine: null, activity: {state, since: at, tasks: []}});
const handoff = (from, to, text) => ({handoff_id: text, status: 'OPEN', from, to, text, created_at: at, updated_at: at});
function page(ids, {messages = [], work = [], waiting = 0, talk = [], problem = null, allowed = true, consoles = [], groups = {}} = {}) {
  const links = messages.map(item => ({from: item.from_agent_id, to: item.deliveries[0].recipient_agent_id, count: 1, last_at: at}));
  const html = renderToStaticMarkup(React.createElement(HomePage, {people: {allowed, consoles, agents: [agent('operator'), ...ids.map(id => agent(id, groups[id]))]}, talk: {items: talk, error: problem}, error: null, waiting,
    team: {generated_at: at, window_hours: 24, links, exchanges: messages, work: {active: work, ended: [], active_total: work.length, completed: 0}},
    onRetry: noop, onCreate: noop, onChat: noop, onTerminal: noop, onAttention: noop, onHandoffs: noop}));
  return {html, map: html.includes('data-testid="team-map"'), panels: [...html.matchAll(/<section[^>]*aria-label="([^"]+)"/g)].map(found => found[1])};
}

test('without an agent, Home says what it shows and leads to the first agent', () => {
  const {html, map, panels} = page([]);
  assert.match(html, /Home shows what each agent does now/); assert.match(html, /New agent<\/button>/);
  assert.deepEqual([map, panels], [false, []]);
  const elsewhere = page([], {allowed: false}).html;
  assert.match(elsewhere, /Terminals open only on the computer of Nexus/); assert.doesNotMatch(elsewhere, /New agent/);
});

test('one agent has its state and its messages with the person, and no word about a team', () => {
  const empty = page(['a']);
  assert.deepEqual([empty.map, empty.panels], [false, ['Now', 'Latest messages']]);
  assert.match(empty.html, /What you and A write appears here/); assert.doesNotMatch(empty.html, /one agent gives|each other|between agents/i);
  const used = page(['a'], {talk: [message('a', 'operator', 'It is green.'), message('operator', 'a', 'Is it green?')], work: [handoff('operator', 'a', 'Write the notes')], waiting: 1});
  assert.deepEqual([used.map, used.panels], [false, ['Now', 'Handoffs', 'Latest messages']]);
  for (const words of ['It is green.', 'Is it green?', 'Write the notes', '>You<', '1 item needs your attention.']) assert.ok(used.html.includes(words), words);
  const broken = page(['a'], {talk: null, problem: 'The server could not answer.', consoles: [terminal('a', 'asks')]});
  assert.deepEqual(broken.panels, ['Now', 'Latest messages']);
  assert.match(broken.html, /Answer<\/button>/); assert.match(broken.html, /The server could not answer\..*Try again/); assert.doesNotMatch(broken.html, /Loading/);
});

test('two or more agents have a map only when they talked', () => {
  for (const ids of [['a', 'b'], ['a', 'b', 'c', 'd']]) {
    const quiet = page(ids), busy = page(ids, {messages: [message('a', 'b', 'Is the API ready?')]});
    for (const shown of [quiet, busy]) assert.deepEqual(shown.panels, ['Now', 'Handoffs', 'Between agents']);
    assert.deepEqual([quiet.map, busy.map], [false, true]);
    assert.match(quiet.html, /nothing from the last 24 hours/); assert.doesNotMatch(busy.html, /nothing from the last 24 hours/);
    // One line has nothing to be wider than.
    assert.match(busy.html, /A and B: 1 message, just now/); assert.doesNotMatch(busy.html, /A wider line/);
  }
  assert.match(page(['a', 'b', 'c'], {messages: [message('a', 'b', 'One'), message('c', 'b', 'Two')]}).html, /A wider line means more messages/);
});

test('what waits for the person is in the first panel', () => {
  const {html} = page(['a', 'b'], {waiting: 2});
  assert.ok(html.indexOf('2 items need your attention.') > 0 && html.indexOf('2 items need your attention.') < html.indexOf('data-testid="now-a"'));
  // The agent that waits in its terminal is not one of them.
  assert.match(page(['a', 'b'], {waiting: 1, consoles: [terminal('a', 'asks')]}).html, />1 other item needs your attention\.</);
});

const remember = values => {window.localStorage = {getItem: key => JSON.stringify(values[key.replace('okto-nexus-', '')] ?? []), setItem() {}};};
const talk = [message('a', 'b', 'One'), message('b', 'a', 'Two'), message('b', 'c', 'Three'), message('d', 'c', 'Four')];
const between = html => html.slice(html.indexOf('data-testid="team-map"'), html.indexOf('</ul>', html.indexOf('data-testid="team-exchanges"')));
const faces = html => [...html.matchAll(/title="Open the conversation with (\w)" class="team-map-agent/g)].map(found => found[1]);

test('without a group Home says nothing about groups, and "All agents" is the same map with them', t => {
  t.after(() => {delete window.localStorage;});
  const plain = page(['a', 'b', 'c', 'd'], {messages: talk}), groups = {a: 'Web', c: 'Web', b: 'Api'};
  assert.doesNotMatch(plain.html, /By group|Without a group|All agents/);
  const grouped = page(['a', 'b', 'c', 'd'], {messages: talk, groups});
  assert.match(grouped.html, /aria-pressed="true"[^>]*>All agents<.*aria-pressed="false"[^>]*>By group</);
  assert.equal(between(grouped.html), between(plain.html));
  assert.doesNotMatch(grouped.html, /team-group|group-chips/);
  // The name stands after the harness in "Now".
  assert.match(grouped.html, /title="Web">Web</);
  // A page without a group ignores what the browser remembers.
  remember({'home-view': ['groups'], 'home-groups': ['web']});
  assert.equal(page(['a', 'b', 'c', 'd'], {messages: talk}).html, plain.html);
});

test('"By group" puts the groups side by side, and shows only the chosen ones', t => {
  t.after(() => {delete window.localStorage;});
  const groups = {a: 'Web', c: 'Web', b: 'Api'}, show = chosen => {remember({'home-view': ['groups'], 'home-groups': chosen}); return page(['a', 'b', 'c', 'd'], {messages: talk, groups}).html;};
  const all = show([]), chips = html => [...html.slice(html.indexOf('group-chips')).matchAll(/aria-pressed="(\w+)"[^>]*>([^<]+)</g)].map(found => `${found[2]} ${found[1]}`);
  assert.deepEqual([faces(all), [...all.matchAll(/<title>(\w+)</g)].map(found => found[1])], [['B', 'A', 'C', 'D'], ['Api', 'Web']]);
  assert.deepEqual(chips(all).slice(0, 4), ['All groups true', 'Api false', 'Web false', 'Without a group false']);
  const two = show(['web', 'api', 'removed']);
  assert.deepEqual([faces(two), chips(two).slice(0, 3)], [['B', 'A', 'C'], ['All groups false', 'Api true', 'Web true']]);
  assert.match(two, /3 messages · 1 more message with agents of other groups/); assert.doesNotMatch(two, />Four</);
  const one = show(['web']);
  assert.deepEqual([one.includes('team-map"'), faces(one)], [false, []]);
  assert.match(one, /No messages between these agents in the last 24 hours\. There are 4 messages with agents of other groups\./);
});

test('the map gives advice only when other groups can help', t => {
  t.after(() => {delete window.localStorage;});
  const ids = [...'abcdefghijklmnop'], messages = ids.slice(1).map(id => message(id, 'a', id));
  const show = (groups, chosen) => {remember({'home-view': ['groups'], 'home-groups': chosen}); return page(ids, {messages, groups}).html.match(/The map has room for.*?(?=<)/)?.[0];};
  const one = Object.fromEntries(ids.map(id => [id, 'Web'])), two = {...one, o: 'Api', p: 'Docs'};
  assert.equal(show(one, []), 'The map has room for 12 of 16 agents.');
  assert.equal(show(two, ['web']), 'The map has room for 12 of 14 agents. 13 messages · 2 more messages with agents of other groups');
  assert.equal(show(two, []), 'The map has room for 12 of 16 agents. Choose groups to see the others.');
  assert.match(show(two, ['web', 'api']), /^The map has room for 12 of 15 agents\. Choose fewer groups to see the others\./);
});

test('a slow answer shows, an older one never replaces it, and an error stays until a good answer', async () => {
  const answers = [], {load: ask} = useLatest(() => new Promise((resolve, reject) => answers.push({resolve, reject})));
  const settle = () => new Promise(resolve => setImmediate(resolve));
  for (let turn = 0; turn < 4; turn++) ask();
  answers[1].resolve('second'); await settle(); answers[0].resolve('first'); await settle();
  assert.deepEqual(states, [{value: 'second', error: null}]);
  answers[2].reject(new Error('No answer')); await settle();
  assert.deepEqual(states.at(-1), {value: 'second', error: 'No answer'});
  answers[3].resolve('fourth'); await settle();
  assert.deepEqual(states.at(-1), {value: 'fourth', error: null});
});
