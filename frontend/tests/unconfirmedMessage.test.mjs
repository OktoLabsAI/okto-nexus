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
function load(url) {
  const filename = fileURLToPath(url);
  if (modules.has(filename)) return modules.get(filename).exports;
  const module = {exports: {}}; modules.set(filename, module);
  const code = ts.transpileModule(readFileSync(filename, 'utf8'), {fileName: filename, compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX}}).outputText;
  const local = name => {
    if (name.endsWith('.css')) return {};
    if (!name.startsWith('.')) return require(name);
    const path = ['', '.ts', '.tsx', '/index.ts'].map(ext => new URL(name + ext, url)).find(item => /\.tsx?$/.test(item.pathname) && existsSync(item));
    assert.ok(path, name); return load(path);
  };
  new Function('require', 'module', 'exports', code)(local, module, module.exports); return module.exports;
}
const {AttentionView} = load(new URL('../src/views/AttentionView.tsx', import.meta.url));
const {CanonicalInspection} = load(new URL('../src/components/AttentionInspection.tsx', import.meta.url));

const {Rest} = load(new URL('../src/rest.ts', import.meta.url));

const ACTIONS = ['inspect_delivery', 'send_again', 'dismiss_delivery'];
const item = (patch = {}) => ({attention_id: 'att_one', kind: 'delivery_parked', category: 'action_required', severity: 'warning', priority: 20,
  agent_id: 'reviewer', workspace_id: null, session_id: null, operation_id: null, message_id: 'msg_one', result_id: null, executor_id: null,
  source_type: 'message_delivery', source_id: 'del_one', source_revision: 'one', first_detected_at: '2030-01-01T00:00:00Z', last_changed_at: '2030-01-01T00:00:00Z',
  freshness: 'current', summary_code: 'delivery_parked', allowed_actions: ACTIONS, resolution: 'open', active: true, next_change_at: null,
  seen_state: {seen: false, seen_at: null, snoozed: false, snoozed_until: null, revision: 0}, ...patch});
const filters = {state: 'active', seen: 'all'}, nothing = async () => {};
const page = (row, state = {}) => renderToStaticMarkup(React.createElement(AttentionView, {filters, onFiltersChange() {}, onRefresh() {}, onLoadMore() {}, onOpen() {},
  onSeen: nothing, onSnooze: nothing, onAnswerDelivery: nothing, state: {summary: null, status: 'ready', loading: false, loadingMore: false, pendingIds: [], error: null, notice: null, streamStatus: 'live',
    page: {filters, total: 1, counts: {action_required: 1, watch: 0}, items: [row], next_cursor: null, observed_at: '2030-01-01T00:00:00Z'}, ...state}}));
const buttons = html => [...html.matchAll(/<button[^>]*>(.*?)<\/button>/g)].map(found => found[1].replace(/<[^>]+>/g, ''));

test('the card of an unconfirmed message has three buttons and says before what a second sending can do', () => {
  const html = page(item());
  assert.deepEqual(buttons(html), ['Filters', 'Refresh', 'Send again', 'Dismiss', 'See the message']);
  assert.ok(html.indexOf('the agent can do it twice') > 0 && html.indexOf('the agent can do it twice') < html.indexOf('Send again<'));
  assert.deepEqual([...html.matchAll(/<button[^>]*btn-primary[^>]*>(?:<svg.*?<\/svg>)?([^<]*)/g)].map(found => found[1]), ['Send again'], 'one normal choice');
  assert.match(html, /aria-label="Send again: message to reviewer"/);
  assert.doesNotMatch(html, /Mark as read|Remind me later|<select/);
});

test('a card shows no button that Nexus does not offer, and every other kind keeps its own', () => {
  for (const row of [item({allowed_actions: ['inspect_delivery']}), item({kind: 'approval_pending', source_type: 'approval', allowed_actions: ['inspect_approval']})]) {
    const shown = buttons(page(row));
    assert.ok(shown.includes('Mark as read') && shown.includes('Remind me later'));
    assert.ok(!shown.includes('Send again') && !shown.includes('Dismiss'));
  }
  const off = page(item({allowed_actions: ['inspect_delivery', 'dismiss_delivery']}));
  assert.deepEqual(buttons(off).slice(2), ['See the message', 'Dismiss']);
  assert.match(off, /This agent is disabled, so you cannot send the message again/);
});

test('a message that was hidden until later can be shown again, and a running answer stops both buttons', () => {
  const hidden = {seen: false, seen_at: null, snoozed: true, snoozed_until: '2030-01-02T00:00:00Z', revision: 1};
  assert.deepEqual(buttons(page(item({seen_state: hidden}))).slice(2), ['Send again', 'Dismiss', 'See the message', 'Show again']);
  const html = page(item(), {pendingIds: ['att_one']});
  assert.equal(html.match(/<button[^>]*disabled=""[^>]*aria-label="(?:Send again|Dismiss)/g).length, 2);
});

test('the result stays in view, and the list asks for a refresh only when it does not refresh itself', () => {
  assert.match(page(item(), {notice: 'Sent again to reviewer.'}), /class="[^"]*sticky[^"]*"><p(?![^>]*alert)[^>]*>Sent again to reviewer\./);
  assert.match(page(item(), {notice: 'Not sent again. No.', noticeIsProblem: true}), /<p role="alert"[^>]*>Not sent again\. No\./);
  assert.doesNotMatch(page(item()), /sticky/);
  const stale = patch => /may be out of date/.test(page(item(), {status: 'stale', ...patch}));
  assert.equal(stale({streamStatus: 'reconnecting'}), true);
  assert.equal(stale({streamStatus: 'live'}), false);
  assert.equal(stale({streamStatus: 'reconnecting', error: 'Nexus does not answer.'}), false, 'one line is enough');
  assert.equal(stale({streamStatus: 'off', loading: true}), false);
});

test('the window of the message offers the same answers, and only for this notice', () => {
  const window = row => renderToStaticMarkup(React.createElement(CanonicalInspection, {target: {kind: 'message', id: 'msg_one', workspace: null},
    item: row, action: 'inspect_delivery', onClose() {}, onChanged() {}}));
  const html = window(item());
  assert.deepEqual(buttons(html), ['Send again', 'Dismiss']);
  assert.ok(html.indexOf('the agent can do it twice') < html.indexOf('Send again<'));
  assert.doesNotMatch(html, /message_delivery|del_one/);
  assert.match(html, /<p role="status"[^>]*><\/p>/);
  assert.deepEqual(buttons(window(item({allowed_actions: ['inspect_delivery']}))), []);
});

test('a second press never answers the message that takes the place of the first one', () => {
  const rest = new Rest();
  rest.look(new Map([['one', 300], ['two', 550]]), 1000);
  assert.equal(rest.allows(1499), false, 'they just appeared');
  assert.equal(rest.allows(1500), true);
  // The first card leaves 120 ms after the press, and the second press comes 150 ms after the first one.
  rest.look(new Map([['two', 300]]), 2120);
  assert.equal(rest.allows(2150), false);
  assert.equal(rest.allows(2620), true);
  rest.look(new Map([['two', 303]]), 3000);
  assert.equal(rest.allows(3000), true, 'nothing moved that a person can see');
  rest.scrolled(new Map([['two', 40]]));
  rest.look(new Map([['two', 40]]), 4000);
  assert.equal(rest.allows(4000), true, 'the person moved the page');
});
