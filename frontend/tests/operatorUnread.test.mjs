import {readFile} from 'node:fs/promises';
import assert from 'node:assert/strict';
import test from 'node:test';
import ts from 'typescript';

const source = await readFile(new URL('../src/operatorUnread.ts', import.meta.url), 'utf8');
const compiled = ts.transpileModule(source, {compilerOptions: {module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022}}).outputText;
const {newItems, toastText, toastTitle} = await import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`);

const item = (id, subject = null, preview = '') => ({message_id: id, workspace_id: 'w', from_agent_id: 'lead', subject, preview, created_at: '2030-01-01T00:00:01+00:00'});

test('newItems skips messages that the toast logic already reported', () => {
  const found = newItems([item('a'), item('b'), item('c')], new Set(['b']));
  assert.deepEqual(found.map(entry => entry.message_id), ['a', 'c']);
});

test('toastText prefers the subject, then the preview', () => {
  assert.equal(toastText(item('a', 'Milestone', 'body')), 'Milestone');
  assert.equal(toastText(item('a', null, 'body')), 'body');
  assert.equal(toastText(item('a')), '(no text)');
});

test('a notice has names and words, never an id', () => {
  const work = {...item('a', 'handoff hof_7fd9f3 directed to you', '{"kind": "handoff.directed"'), handoff: {kind: 'handoff.directed', text: '\nReview the cart\nin detail'}};
  assert.deepEqual([toastTitle(work, 'Docs writer'), toastText(work)], ['Docs writer gave you work', 'Review the cart']);
  assert.equal(toastText(item('a', 'Re: handoff hof_7fd9f3 directed to you', 'All done')), 'All done');
  assert.deepEqual([toastTitle(item('a'), 'Lead'), toastTitle(item('a'))], ['New message from Lead', 'New message from lead']);
});
