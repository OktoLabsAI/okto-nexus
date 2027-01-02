import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import test from 'node:test';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import ts from 'typescript';

const source = name => readFileSync(new URL('../src/' + name, import.meta.url), 'utf8');
const require = createRequire(import.meta.url), module = {exports: {}};
new Function('require', 'module', 'exports', ts.transpileModule(source('components/OpenAtNexus.tsx'), {compilerOptions: {
  module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX}}).outputText)(
  name => name === '../api' ? {api: {}} : require(name), module, module.exports);
const text = address => renderToStaticMarkup(React.createElement(module.exports.OpenAt, {address}));

test('the dashboard names the address where Nexus listens', () => {
  assert.match(text('http://[::1]:8202'), /open <code>http:\/\/\[::1\]:8202<\/code>/);
  assert.doesNotMatch(text(null), /open <code>|SSH/);
  assert.match(text(null), /--host 127\.0\.0\.1/);
  for (const view of ['views/ConsolesView.tsx', 'views/AdministratorView.tsx', 'views/PhonesView.tsx', 'components/OperatorSignIn.tsx']) {
    assert.doesNotMatch(source(view), /127\.0\.0\.1/);
    assert.match(source(view), /<OpenAtNexus\/>/);
  }
});
