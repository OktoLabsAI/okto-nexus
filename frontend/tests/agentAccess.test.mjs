import assert from 'node:assert/strict';
import test from 'node:test';
import {moduleURL} from './homeR1Support.mjs';

const access = await import(await moduleURL('agentAccess.ts'));
const {managedConnection} = await import(await moduleURL('managedConnection.ts'));
const agent = extra => ({permissions: null, preset_id: null, role: null, capabilities: {}, tags: {}, comm_scope: null, ...extra});

test('no stored permissions means full access, and a preset gives its name', () => {
  assert.equal(access.permissionSummary(agent(), [], {enabled: 1, total: 9}), 'Full access');
  const limited = agent({permissions: {direct: true}, preset_id: 'p1'});
  assert.equal(access.permissionSummary(limited, [{preset_id: 'p1', name: 'Worker'}], {enabled: 4, total: 9}), 'Worker: 4 of 9 allowed');
  assert.equal(access.permissionSummary({...limited, preset_id: 'gone'}, [], null), 'Custom');
});

test('role, capabilities and audience are words and not data', () => {
  assert.equal(access.roleSummary(agent()), 'None');
  assert.equal(access.roleSummary(agent({role: 'reviewer', capabilities: {python: true, docs: false}})), 'reviewer, python');
  assert.equal(access.audienceSummary(agent()), 'No tags · reaches everyone');
  assert.equal(access.audienceSummary(agent({policy_audiences: [{inbound: {team: ['web']}}]})), 'No tags · reaches only some agents');
  assert.equal(access.audienceSummary(agent({policy_audiences: []})), 'No tags · reaches everyone');
  assert.equal(access.audienceSummary(agent({tags: {team: ['web', 'api']}, comm_scope: {team: ['web']}})), 'team: web, team: api · reaches only some agents');
});

test('only an agent that Nexus starts through a connection is on the remote page', () => {
  const connection = extra => ({runtime_integrated: true, location: 'local', hosts: [], status: 'Ready', ...extra});
  const managed = (own, row = {}) => managedConnection({is_active: true, connection: own, ...row});
  assert.equal(managed(undefined), null);
  assert.equal(managed(connection({runtime_integrated: false, status: 'Local'})), null);
  assert.deepEqual(managed(connection()), {text: 'This machine · Ready', live: true, problem: null});
  assert.equal(managed(connection({location: 'remote', hosts: [{label: 'laptop'}], status: 'Offline'})).text, 'laptop · Offline');
  assert.equal(managed(connection(), {is_active: false}).text, 'This machine · Disabled');
  assert.equal(managed(connection({status: 'Blocked'}), {runtime_blocked: {reason: 'No login.', repair: 'Sign in.'}}).problem, 'No login. Sign in.');
});
