import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import ts from 'typescript';

const source = ts.transpileModule(readFileSync(new URL('../src/hooks/useEscape.ts', import.meta.url), 'utf8'),
  {compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022}}).outputText;

test('Escape closes only the window on top, and then the one below it', () => {
  const listeners = new Set(), leave = [];
  globalThis.window = {addEventListener: (_, run) => listeners.add(run), removeEventListener: (_, run) => listeners.delete(run)};
  const react = {useRef: current => ({current}), useEffect: run => leave.push(run())}, module = {exports: {}};
  new Function('exports', 'require', source)(module.exports, () => react);
  const press = (event = {key: 'Escape', defaultPrevented: false}) => listeners.forEach(run => run(event));
  const closed = [];
  module.exports.useEscape(() => closed.push('detail'));
  module.exports.useEscape(null);
  module.exports.useEscape(() => closed.push('confirm'));
  press({key: 'a', defaultPrevented: false});
  press({key: 'Escape', defaultPrevented: true});
  press();
  assert.deepEqual(closed, ['confirm']);
  leave.pop()();
  press();
  assert.deepEqual(closed, ['confirm', 'detail']);
  leave.shift()();
  assert.equal(listeners.size, 0);
  delete globalThis.window;
});
