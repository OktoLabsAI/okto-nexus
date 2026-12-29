import assert from 'node:assert/strict';
import {existsSync, readFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
import test from 'node:test';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import ts from 'typescript';

const require = createRequire(import.meta.url);
function load(url) {
  const module = {exports: {}};
  const code = ts.transpileModule(readFileSync(fileURLToPath(url), 'utf8'), {compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX}}).outputText;
  const local = name => name.startsWith('.')
    ? load(['.ts', '.tsx'].map(ext => new URL(name + ext, url)).find(path => existsSync(path))) : require(name);
  new Function('require', 'module', 'exports', code)(local, module, module.exports);
  return module.exports;
}
const {DeliveryFailure} = load(new URL('../src/components/DeliveryFailure.tsx', import.meta.url));
const failure = {operation_id: 'op-1', state: 'FAILED_FINAL', attempt_id: null, owner_epoch: null, may_have_run: false,
  code: 'PROFILE_DRIFT', reason: 'lead cannot start: its approved folder changed.', repair: 'Run Test, then choose Finish.'};
const render = patch => renderToStaticMarkup(React.createElement(DeliveryFailure, {agentId: 'lead',
  failure: {...failure, ...patch}, onSendAgain: async () => {}, onDismiss: async () => {}}));

test('a failed delivery names the agent, the cause, the repair and both ways out', () => {
  const html = render({});
  assert.match(html, /role="alert"/);
  for (const text of ['Not delivered to lead', failure.reason, failure.repair, 'Send again', 'Dismiss']) assert.ok(html.includes(text), text);
});

test('a delivery that may have run is not called undelivered', () => {
  const html = render({may_have_run: true});
  assert.ok(html.includes('Failed on lead'));
  assert.ok(!html.includes('Not delivered'));
});

test('a blocked connection never skips Finish, a healthy one still does (#106)', () => {
  const source = readFileSync(new URL('../src/components/AgentConnectionsPanel.tsx', import.meta.url), 'utf8');
  assert.match(source, /const keepConnection = connectionUnchanged && !repair;/);
  assert.match(source, /if \(keepConnection\) \{if \(!capacityPending\) onClose\(\); return;\}/);
  assert.equal(source.match(/setRepair\(setup\.repair \|\| null\)/g).length, 3, 'every setup read refreshes the repair notice');
});
