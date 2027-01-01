import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import ts from 'typescript';

const source = ts.createSourceFile('OperatorAccess.tsx', readFileSync(new URL('../src/components/OperatorAccess.tsx', import.meta.url), 'utf8'),
  ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
const find = name => source.statements.find(node => ts.isFunctionDeclaration(node) && node.name?.text === name).getText(source);
const module = {exports: {}};
new Function('exports', ts.transpileModule(find('accountSaved'), {compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022}}).outputText)(module.exports);

// "nexus-auth-expired" stops the bell and clears what the pages know, until the page loads again.
test('a new operator account does not end the access of the person at this computer', () => {
  assert.equal(module.exports.accountSaved({authenticated: true}), 'nexus-operator-login');
  assert.equal(module.exports.accountSaved({authenticated: false}), 'nexus-auth-expired');
  assert.match(find('OperatorAccess'), /dispatchEvent\(new Event\(accountSaved\(next\)\)\)/);
});
