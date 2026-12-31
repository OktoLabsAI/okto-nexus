import assert from 'node:assert/strict';
import {existsSync, readFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
import test from 'node:test';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import ts from 'typescript';
import {encode} from 'uqr';

const require = createRequire(import.meta.url), modules = new Map();
function load(url) {
  const filename = fileURLToPath(url);
  if (modules.has(filename)) return modules.get(filename).exports;
  const module = {exports: {}}; modules.set(filename, module);
  const code = ts.transpileModule(readFileSync(filename, 'utf8'), {fileName: filename, compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX}}).outputText;
  const localRequire = name => {
    if (name.endsWith('.css')) return {};
    if (!name.startsWith('.')) return require(name);
    const path = ['.ts', '.tsx'].map(ext => new URL(name + ext, url)).find(p => existsSync(p));
    assert.ok(path, name); return load(path);
  };
  new Function('require', 'module', 'exports', code)(localRequire, module, module.exports); return module.exports;
}
// The settings page asks for the colors of the system when it loads.
globalThis.window = {matchMedia: () => ({matches: false, addEventListener: () => {}})};
globalThis.document = {documentElement: {classList: {toggle: () => {}}}};
const source = name => load(new URL(`../src/${name}`, import.meta.url));
const phones = source('phones.ts'), layout = source('settingsLayout.ts'), {ApiError} = source('api.ts');
const {PhonesPage, PhonesElsewhere} = source('views/PhonesView.tsx'), {ConnectSteps} = source('components/ConnectPhone.tsx');
const {QrPicture} = source('components/QrPicture.tsx'), {SettingField} = source('views/SettingsView.tsx');
const html = (component, props) => renderToStaticMarkup(React.createElement(component, props));
const words = markup => markup.replace(/<[^>]+>/g, '').replaceAll('&#x27;', "'").replaceAll('&quot;', '"');
const none = () => {};

// The four texts of the section "On and off" of phone-port.md that Nexus shows. The owner decided them.
const FIELD_EMPTY = 'Without a server address, the app works only in your local network.';
const FIELD_SET = 'The app also works away from home, through this server.';
const PAGE = 'The app works only in your local network. To use it away from home, enter a server address in System settings.';

const server = (state, patch = {}) => ({state, address: 'relay1.example.com', computer: 'm3dzx6qzbbxcgkdjrozwdszhh4', reason: null, text: `About ${state}.`, ...patch});
const off = server('off', {address: null, computer: null, text: PAGE});
const list = (patch = {}) => ({enabled: true, phones: [], pending: null, expects_seconds: 0, port: 8211, problem: null, server: off, ...patch});
const phone = (patch = {}) => ({id: 'a', name: "Ana's phone", model: 'Pixel 9', app_version: '0.1.0', created_at: '2026-12-31T10:00:00Z', last_seen_at: null, online: false, ...patch});
const page = (data, patch = {}) => html(PhonesPage, {data, error: null, connecting: false, onLoad: none, onSettings: none, onConnect: none, onTryServer: none, onPhone: none, ...patch});
const steps = (step, patch = {}) => html(ConnectSteps, {step, list: list(), qr: 'okto-nexus-phone:1?f=x', busy: false, failure: null, onDecide: none, onNewCode: none, ...patch});

test('without a server address, the settings, the page and the window with the QR code say that the app works only at home', () => {
  const field = value => words(html(SettingField, {item: {key: 'mobile_server_address', type: 'text', value, default: '', editable: true}, draft: undefined, onChange: none}));
  assert.ok(field('').includes(FIELD_EMPTY)); assert.ok(!field('').includes(FIELD_SET));
  assert.ok(field('relay1.example.com').includes(FIELD_SET)); assert.ok(!field('relay1.example.com').includes(FIELD_EMPTY));
  assert.equal(layout.serverAddressHelp('  '), FIELD_EMPTY);
  // Above the list and before the QR code, with and without phones.
  for (const data of [list(), list({phones: [phone()]})]) assert.ok(words(page(data)).includes(PAGE));
  const listed = page(list({phones: [phone()]})), shown = steps('scan');
  assert.ok(words(listed.slice(0, listed.indexOf('phone-list'))).includes(PAGE));
  assert.ok(words(shown.slice(0, shown.indexOf('qr-picture'))).includes(PAGE));
  for (const state of ['waiting', 'connecting', 'connected', 'no_answer', 'unknown', 'refused']) {
    const other = list({server: server(state), phones: [phone()]});
    for (const markup of [page(other), steps('scan', {list: other})]) assert.doesNotMatch(words(markup), /only in your local network/);
  }
  // The text of the page comes from the Server.
  assert.ok(readFileSync(new URL('../../src/okto_nexus/adapters/outbound/phone_relay.py', import.meta.url), 'utf8').includes(PAGE));
});

test('the settings show the address only while the app is on, and never in the expert view', () => {
  const items = on => [{key: 'mobile_app_enabled', group: 'mobile', value: on}, {key: 'mobile_server_address', group: 'mobile', value: ''}];
  const keys = (on, drafts) => layout.mobileItems(items(on), drafts).map(item => item.key);
  assert.deepEqual(keys(false), ['mobile_app_enabled']);
  assert.deepEqual(keys(false, {mobile_app_enabled: true}), ['mobile_app_enabled', 'mobile_server_address']);
  assert.deepEqual(keys(true, {mobile_app_enabled: false}), ['mobile_app_enabled']);
  assert.deepEqual(layout.mobileItems([]), []);
  for (const item of items(true)) assert.equal(layout.expertTab(item), null);
});

test('the address is a text field, and the reason of a refusal belongs to it', () => {
  const field = patch => html(SettingField, {item: {key: 'mobile_server_address', type: 'text', value: '', default: '', editable: true}, draft: 'http://x', onChange: none, ...patch});
  assert.match(field(), /type="text"[^>]*value="http:\/\/x"/); assert.match(field(), /<label for="setting-input-mobile_server_address"[^>]*>Server address/);
  const wrong = field({problem: 'Enter only the name.'});
  assert.match(wrong, /aria-invalid="true" aria-describedby="setting-input-mobile_server_address-problem"/);
  assert.match(wrong, /id="setting-input-mobile_server_address-problem"[^>]*>Enter only the name\./);
  assert.ok(!words(wrong).includes(FIELD_SET));
});

test('a page without phones has one button, and a page with phones shows each one', () => {
  const empty = page(list());
  assert.match(empty, /Connect your first phone/); assert.equal(empty.match(/Connect a phone/g).length, 1);
  const full = page(list({phones: [phone({online: true}), phone({id: 'b', name: 'Pixel 7', model: 'Pixel 7'})]}));
  assert.equal(full.match(/Connect a phone/g).length, 1); assert.doesNotMatch(full, /first phone/);
  assert.match(words(full), /Ana's phone Pixel 9Connected/); assert.match(words(full), /Pixel 7 Allowed, and its app did not connect yet/);
  for (const label of ['Rename Ana&#x27;s phone', 'Remove Ana&#x27;s phone']) assert.ok(full.includes(`aria-label="${label}"`));
  const now = new Date(2026, 11, 29, 18, 0);
  assert.equal(phones.phoneState({online: false, last_seen_at: new Date(2026, 11, 29, 9, 5).toISOString()}, now), 'Not connected · last seen Today 09:05');
});

test('each problem says what it is and what to do', () => {
  assert.match(words(page(list({enabled: false, server: null}))), /The mobile app is off\. To use it, enable it in System settings\./);
  assert.doesNotMatch(page(list({enabled: false, server: null})), /Connect a phone/);
  assert.match(page(list({problem: 'Another program uses port 8211.'})), /role="alert"[^>]*>Another program uses port 8211\. Nexus tries again by itself\./);
  assert.match(page(null, {error: phones.saidWhy(new TypeError('Failed to fetch'))}), /role="alert"[^>]*>Nexus does not answer\..*Try again/);
  assert.equal(phones.saidWhy(new ApiError(409, 'CONFLICT', 'The mobile app is off.')), 'The mobile app is off.');
  assert.match(page(list({pending: {id: 'p', name: 'Pixel 9', model: '', code: 'A6Q-6VR'}})), /role="status".*Pixel 9<\/b> wants to connect.*Review/);
  assert.doesNotMatch(page(list({pending: {id: 'p', name: 'Pixel 9', model: '', code: 'A6Q-6VR'}}), {connecting: true}), /Review/);
  const before = globalThis.location; globalThis.location = {port: '8202'};
  try {assert.match(words(html(PhonesElsewhere, {})), /only on the computer of Nexus.*http:\/\/127\.0\.0\.1:8202/s);} finally {globalThis.location = before;}
});

test('the server box shows the number of the computer, and a way to try again only when that can help', () => {
  const box = (state, patch) => page(list({server: server(state, patch)}));
  for (const state of ['no_answer', 'unknown', 'refused']) {
    assert.match(box(state), /Try again/); assert.match(box(state), /aria-label="Copy number"/); assert.match(box(state), /At home, the app works without this server\./);
  }
  for (const state of ['waiting', 'connecting', 'connected']) {assert.doesNotMatch(box(state), /Try again/); assert.match(box(state), /m3dzx6qzbbxcgkdjrozwdszhh4/);}
  assert.doesNotMatch(box('off', {address: null, computer: null, text: PAGE}), /Copy number|Try again/);
  assert.match(box('no_answer', {reason: 'There was no answer in time.'}), /There was no answer in time\./);
  assert.doesNotMatch(box('refused', {reason: 'blocked'}), /blocked/);
});

test('the window follows the phone, and one empty answer is not the end of a code', () => {
  const step = patch => phones.connectStep({list: list({expects_seconds: 600}), qr: 'x', gone: 0, failed: false, decided: null, ...patch});
  const waits = list({pending: {id: 'p', name: 'Pixel 9', model: 'Pixel 9', code: 'A6Q-6VR'}});
  assert.equal(step({list: null, qr: null}), 'opening'); assert.equal(step({qr: null, failed: true}), 'failed');
  assert.equal(step(), 'scan'); assert.equal(step({gone: 1}), 'scan'); assert.equal(step({gone: phones.GONE}), 'over');
  assert.equal(step({list: waits, gone: phones.GONE}), 'compare'); assert.equal(step({list: waits, qr: null, failed: true}), 'compare');
  assert.equal(step({list: waits, decided: 'refused'}), 'refused'); assert.equal(step({decided: 'allowed', failed: true}), 'allowed');
  assert.deepEqual([600, 61, 60, 0].map(phones.codeMinutes), ['10 more minutes', '2 more minutes', '1 more minute', '1 more minute'].map(text => `This code works once, for ${text}.`));
});

test('the code is easy to compare, also for a screen reader, and both answers are there', () => {
  const markup = steps('compare', {list: list({pending: {id: 'p', name: 'Tablet', model: 'SM-X710', code: 'A6Q-6VR'}})});
  assert.match(words(markup), /Tablet wants to connect\. The characters are A 6 Q 6 V R\./); assert.match(markup, /aria-hidden="true"[^>]*data-testid="phone-code"/);
  assert.match(markup, /This one is a SM-X710\./); assert.match(markup, />Refuse<.*>Allow</s); assert.doesNotMatch(markup, /autofocus/i);
  assert.match(steps('over'), /does not work any more.*New QR code/s); assert.match(steps('refused', {name: 'Tablet'}), /You refused Tablet.*New QR code/s);
  assert.match(steps('allowed', {name: 'Tablet'}), /Tablet can now use this Nexus/); assert.match(steps('failed', {qr: null, failure: 'Why.'}), /role="alert"[^>]*>Why\..*Try again/s);
});

test('the phone must be at home, unless the server works', () => {
  assert.match(phones.phonePlace(off), /^The phone must be in the same network/); assert.equal(phones.phonePlace(server('connected')), null);
  for (const state of ['no_answer', 'unknown', 'refused']) assert.match(phones.phonePlace(server(state)), /^The server does not work now, so the phone must/);
});

test('the QR picture has every dot, a white edge and equal dots', () => {
  const text = 'okto-nexus-phone:1?f=hq2a-yYryoxWWBBZd9kDX9c3GkKepzw291boR3DcQ1Y&s=RVadpX9Le_Ry16hk70eBRRyuY4P-6fsK5AxZqhzkdbc&n=Ana%27s%20Mac&a=192.168.0.146%3A8211';
  const markup = html(QrPicture, {text, label: 'QR code'}), wanted = encode(text, {ecc: 'M', border: 4});
  const drawn = Array.from({length: wanted.size}, () => Array(wanted.size).fill(false));
  for (const [, x, y, wide] of markup.match(/fill="#000" d="([^"]+)"/)[1].matchAll(/M(\d+) (\d+)h(\d+)v1h-\d+z/g))
    for (let i = 0; i < +wide; i++) drawn[+y][+x + i] = true;
  assert.deepEqual(drawn, wanted.data); assert.ok(drawn.slice(0, 4).flat().every(dot => !dot));
  assert.match(markup, new RegExp(`role="img" aria-label="QR code" viewBox="0 0 ${wanted.size} ${wanted.size}" width="${wanted.size * 4}"`)); assert.match(markup, /fill="#fff" d="M0 0h/);
});
