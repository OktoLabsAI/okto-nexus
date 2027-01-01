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

// Nexus writes the sentence. The owner wants it on the page without a click while nobody is signed in.
const LOCAL = 'The app works only in your local network.';
const HOME = 'The app works in your local network.', AWAY = ' To use it away from home too, sign in on the page Phones.';

const server = (state, patch = {}) => ({state, address: 'relay1.example.com', computer: 'm3dzx6qzbbxcgkdjrozwdszhh4', reason: null, text: `About ${state}.`, ...patch});
const account = (state, patch = {}) => ({state, email: state === 'in' ? 'ana@example.com' : null, connection: state === 'in' ? 'connected' : null, text: state === 'in' ? 'Signed in as ana@example.com. About it.' : LOCAL,
  works: state === 'in', problem: false, button: null, failed: null, ...patch});
const list = (patch = {}) => ({enabled: true, phones: [], pending: null, expects_seconds: 0, port: 8211, problem: null, way: 'sign_in', server: null, sign_in: account('out'), ...patch});
const phone = (patch = {}) => ({id: 'a', name: "Ana's phone", model: 'Pixel 9', app_version: '0.1.0', created_at: '2026-12-31T10:00:00Z', last_seen_at: null, online: false, open_at_home: false, ...patch});
const page = (data, patch = {}) => html(PhonesPage, {data, error: null, connecting: false, onLoad: none, onSettings: none, onConnect: none, onTryServer: none, onSignIn: none, onSignOut: none, onPhone: none, ...patch});
const steps = (step, patch = {}) => html(ConnectSteps, {step, list: list(), qr: 'okto-nexus-phone:1?f=x', busy: false, failure: null, onDecide: none, onNewCode: none, ...patch});

test('without a sign-in, the page and the window with the QR code say that the app works only at home', () => {
  // Above the list and before the QR code, with and without phones, and without a click.
  for (const state of ['none', 'out', 'ended']) for (const mine of [[], [phone()]]) {
    const data = list({phones: mine, sign_in: account(state)}), listed = page(data), shown = steps('scan', {list: data});
    assert.ok(words(mine.length ? listed.slice(0, listed.indexOf('phone-list')) : listed).includes(LOCAL));
    assert.ok(words(shown.slice(0, shown.indexOf('qr-picture'))).includes(LOCAL));
    assert.equal(/>Sign in</.test(listed), state !== 'none'); assert.doesNotMatch(listed, /Sign out/);
  }
  for (const other of [list({sign_in: account('in'), phones: [phone()]}), list({way: 'own', server: server('connected'), sign_in: null, phones: [phone()]})])
    for (const markup of [page(other), steps('scan', {list: other})]) assert.ok(!words(markup).includes(LOCAL));
  assert.ok(readFileSync(new URL('../../src/okto_nexus/application/phone_account.py', import.meta.url), 'utf8').includes(`LOCAL_ONLY = "${LOCAL}"`));
});

test('the page of the sign-in has the text of Nexus and the buttons for it', () => {
  const box = patch => page(list({sign_in: account('in', patch)})), buttons = markup => [...markup.slice(markup.indexOf('phone-sign-in')).split('</section>')[0].matchAll(/<button[^>]*>([^<]*)</g)].map(found => found[1]);
  assert.deepEqual(buttons(box()), ['Sign out']); assert.match(words(box()), /Signed in as ana@example\.com\. About it\./);
  assert.deepEqual(buttons(box({connection: 'trying', problem: true, button: 'try_again'})), ['Try again', 'Sign out']);
  assert.deepEqual(buttons(box({connection: 'trying', problem: true, button: 'use_here'})), ['Use this computer too', 'Sign out']);
  assert.deepEqual(buttons(box({connection: 'trying', problem: true})), ['Sign out']);
  assert.match(box({failed: 'The sign-in did not finish.'}), /role="alert"[^>]*>The sign-in did not finish\.</);
  assert.match(box({text: '<img src=x>'}), /&lt;img src=x&gt;/);
  const away = 'Open the app once at home, so that it also works away from home.';
  assert.ok(words(page(list({sign_in: account('in'), phones: [phone({open_at_home: true})]}))).includes(away));
  assert.ok(!words(page(list({sign_in: account('in'), phones: [phone()]}))).includes(away));
});

test('the dashboard goes only to a login page with https', () => {
  assert.ok(phones.isLoginPage('https://login.example.com/oauth2/authorize?x'));
  for (const wrong of ['javascript:alert(1)', 'http://login.example.com', ' https://x', '//x', '', 'data:text/html,x', 'HTTPS://x']) assert.ok(!phones.isLoginPage(wrong), wrong);
});

test('the settings have only the switch, and say how to use the app away from home when Nexus knows a service', () => {
  const field = more => words(html(SettingField, {item: {key: 'mobile_app_enabled', type: 'bool', value: false, default: false, editable: true}, draft: undefined, onChange: none, more}));
  assert.equal(field(), 'Enable the mobile app' + HOME); assert.equal(field(layout.SIGN_IN_HELP), 'Enable the mobile app' + HOME + AWAY);
  assert.deepEqual(Object.keys(layout.MOBILE), ['mobile_app_enabled']);
  assert.equal(layout.expertTab({key: 'mobile_app_enabled', group: 'mobile', value: true}), null);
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
  assert.match(words(page(list({enabled: false, sign_in: null}))), /The mobile app is off\. To use it, enable it in System settings\./);
  assert.doesNotMatch(page(list({enabled: false, sign_in: null})), /Connect a phone/);
  assert.match(page(list({problem: 'Another program uses port 8211.'})), /role="alert"[^>]*>Another program uses port 8211\. Nexus tries again by itself\./);
  assert.match(page(null, {error: phones.saidWhy(new TypeError('Failed to fetch'))}), /role="alert"[^>]*>Nexus does not answer\..*Try again/);
  assert.equal(phones.saidWhy(new ApiError(409, 'CONFLICT', 'The mobile app is off.')), 'The mobile app is off.');
  assert.match(page(list({pending: {id: 'p', name: 'Pixel 9', model: '', code: 'A6Q-6VR'}})), /role="status".*Pixel 9<\/b> wants to connect.*Review/);
  assert.doesNotMatch(page(list({pending: {id: 'p', name: 'Pixel 9', model: '', code: 'A6Q-6VR'}}), {connecting: true}), /Review/);
  const elsewhere = html(PhonesElsewhere, {});
  assert.match(words(elsewhere).replace(/\s+/g, ' '), /Phones and the sign-in are only available on the computer of Nexus\. Is it somewhere else\? See how to open it from here\./);
  const [, file, place] = elsewhere.match(/href="https:\/\/github\.com\/OktoLabsAI\/okto-nexus\/blob\/main\/([^#"]+)#([^"]+)"/);
  const titles = readFileSync(new URL(`../../${file}`, import.meta.url), 'utf8').match(/^#+ .*$/gm).map(title => title.replace(/^#+ /, '').toLowerCase().replace(/[^a-z0-9 -]/g, '').replaceAll(' ', '-'));
  assert.ok(titles.includes(place), place);
});

test('the server box shows the number of the computer, and a way to try again only when that can help', () => {
  const box = (state, patch) => page(list({way: 'own', sign_in: null, server: server(state, patch)}));
  for (const state of ['no_answer', 'unknown', 'refused']) {
    assert.match(box(state), /Try again/); assert.match(box(state), /aria-label="Copy number"/); assert.match(box(state), /At home, the app works without this server\./);
  }
  for (const state of ['waiting', 'connecting', 'connected']) {assert.doesNotMatch(box(state), /Try again/); assert.match(box(state), /m3dzx6qzbbxcgkdjrozwdszhh4/);}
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
  const own = state => phones.phonePlace({server: server(state), sign_in: null}), signedIn = connection => phones.phonePlace({server: null, sign_in: account('in', {connection})});
  for (const text of [own('waiting'), signedIn('idle'), signedIn('connecting'), phones.phonePlace(list())]) assert.match(text, /^The phone must be in the same network/);
  for (const text of [own('connected'), signedIn('connected')]) assert.equal(text, null);
  for (const text of [own('no_answer'), own('unknown'), own('refused'), signedIn('trying')]) assert.match(text, /^The server does not work now, so the phone must/);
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
