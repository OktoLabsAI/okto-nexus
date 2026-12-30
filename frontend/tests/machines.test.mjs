import {readFile} from 'node:fs/promises';
import assert from 'node:assert/strict';
import test from 'node:test';
import ts from 'typescript';

const compile = async (name, change = text => text) => {
  const source = await readFile(new URL(`../src/${name}.ts`, import.meta.url), 'utf8');
  const {outputText} = ts.transpileModule(change(source), {compilerOptions: {module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022}});
  return `data:text/javascript;base64,${Buffer.from(outputText).toString('base64')}`;
};
const texts = await compile('agentConsolePresentation');
const machines = await import(await compile('machines', source => source.replace("'./agentConsolePresentation'", `'${texts}'`)));

test('any text becomes a name that the Connector accepts', () => {
  assert.equal(machines.machineName('  My Mac mini '), 'My-Mac-mini');
  assert.equal(machines.machineName('--studio; rm'), 'studio-rm');
  assert.equal(machines.machineName('x'.repeat(60)).length, 40);
  assert.equal(machines.connectCommand('10.0.0.5:8210', 'studio'), 'okto-nexus-connector connect 10.0.0.5:8210 --name studio');
  assert.equal(machines.connectCommand('10.0.0.5:8210', ''), 'okto-nexus-connector connect 10.0.0.5:8210');
});

test('a computer is described without what the person already sees', () => {
  assert.equal(machines.machineDetails({name: 'studio', host_name: 'Studio.local', platform: 'macOS'}), 'macOS');
  assert.equal(machines.machineDetails({name: 'desk', host_name: 'ana-pc.lan', platform: 'Linux'}), 'ana-pc · Linux');
  const now = new Date(2026, 11, 29, 18, 0), state = patch => machines.machineState({online: false, removed: false, last_seen_at: null, ...patch}, now);
  assert.equal(state({online: true}), 'Connected');
  assert.equal(state({last_seen_at: new Date(2026, 11, 29, 9, 5).toISOString()}), 'Not connected · last seen Today 09:05');
  assert.match(state({removed: true}), /^Removed\./);
  assert.deepEqual([0, 1, 3].map(machines.agentCount), ['No agents', '1 agent', '3 agents']);
});
