import {readFile} from 'node:fs/promises';
import assert from 'node:assert/strict';
import test from 'node:test';
import ts from 'typescript';

const source = await readFile(new URL('../src/navigationRegistry.ts', import.meta.url), 'utf8');
const compiled = ts.transpileModule(source, {compilerOptions: {module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022}}).outputText;
const nav = await import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`);

test('every page and every earlier page name opens the page that has its content now', () => {
  assert.deepEqual(nav.NAVIGATION_REGISTRY.map(x => x.id).sort(), [...nav.VIEW_IDS].sort());
  for (const id of nav.VIEW_IDS) assert.deepEqual(nav.resolveDestination(id), {id});
  assert.deepEqual(nav.resolveDestination('Conversations'), {id: 'Chat'});
  assert.deepEqual(nav.resolveDestination('Shared memory'), {id: 'Memory'});
  const moved = {Messages: ['History', 'Messages'], 'Message history': ['History', 'Messages'], Events: ['History', 'Events'], 'Execution log': ['History', 'Execution records'],
    Policies: ['Rules', 'Policies'], Guardrails: ['Rules', 'Guardrails'], Approvals: ['Rules', 'Approvals'], Registry: ['Rules', 'Tags and capabilities'],
    Runtimes: ['Remote', 'Diagnostics'], 'Meta-harness': ['Chat'], 'Agent administration': ['Consoles'], Graph: ['Home'], 'Workspace statistics': ['Home'], 'Work overview': ['Remote', 'Work']};
  for (const [name, [id, tab]] of Object.entries(moved)) assert.deepEqual(nav.resolveDestination(name), tab ? {id, tab} : {id}, name);
  for (const input of ['Harnesses','Sessions','Executions','Monitoring','__proto__','constructor','',null,{},42]) assert.equal(nav.resolveDestination(input), null);
});

test('a page name that moved always leads to a tab that exists', () => {
  for (const name of ['Messages','Message history','Events','Execution log','Execution records','Policies','Guardrails','Approvals','Approval history','Registry','Tags and capabilities','Runtimes','Runtime administration','Home','Work overview']) {
    const {id, tab} = nav.resolveDestination(name);
    if (tab) assert.ok(nav.getNavigationEntry(id).tabs.includes(tab), name);
  }
});

test('sidebar has three everyday destinations, the Administrator and Advanced, Home only for a team, and Phones only with the mobile app; Attention is utility', () => {
  const shown = team => nav.PRIMARY_NAVIGATION.filter(x => nav.isNavigationVisible(x, {memoryEnabled: false, team})).map(x => [x.id,x.label]);
  assert.deepEqual(shown(true)[0], ['Home','Home']);
  assert.deepEqual(shown(true).slice(1), shown(false));
  assert.deepEqual(shown(false), [['Consoles','Agents'],['Chat','Conversations'],['Artifacts','Files']]);
  const second = mobileApp => nav.SECONDARY_NAVIGATION.filter(x => nav.isNavigationVisible(x, {memoryEnabled: false, mobileApp})).map(x => x.label);
  assert.deepEqual(second(undefined), ['Administrator','Advanced']);
  assert.deepEqual(second(true), ['Administrator','Phones','Advanced']);
  assert.equal(nav.getNavigationEntry('Attention').section, 'utility');
});

test('Advanced is one short list, and shared memory appears only when it is on', () => {
  const ids = memoryEnabled => nav.getAdvancedEntries({memoryEnabled}).map(x => x.id);
  assert.deepEqual(ids(true).filter(id => !ids(false).includes(id)), ['Memory']);
  assert.ok(ids(false).length <= 7);
  for (const entry of nav.NAVIGATION_REGISTRY) assert.ok(entry.description.length > 10);
  assert.equal(nav.isNavigationVisible(nav.getNavigationEntry('Rules'), {memoryEnabled:false}), true);
});

test('breadcrumb and selected sidebar section retain exact destination and public label', () => {
  assert.deepEqual(nav.getNavigationBreadcrumb('Remote'), [{id:'Advanced',label:'Advanced'},{id:'Remote',label:'Managed connections'}]);
  assert.equal(nav.getNavigationSectionId('Remote'), 'Advanced');
  assert.deepEqual(nav.getNavigationBreadcrumb('Chat'), [{id:'Chat',label:'Conversations'}]);
  assert.equal(nav.getNavigationSectionId('Chat'), 'Chat');
  assert.equal(nav.getNavigationSectionId('Attention'), 'Attention');
});
