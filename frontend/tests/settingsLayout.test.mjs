import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import {moduleURL} from './homeR1Support.mjs';

const layout = await import(await moduleURL('settingsLayout.ts'));
const item = (key, group, value = 1) => ({key, group, value});
const items = [item('feature_hitl', 'features'), item('feature_dag', 'features'), item('trust_mode', 'general'), item('retention_messages_keep_days', 'general'),
  item('retention_events_keep_days', 'general'), item('presence_ttl_seconds', 'general'), item('attention_unclaimed_seconds', 'interface'), item('metrics_mode', 'metrics'),
  item('meta_harness_receipt_display', 'interface'), item('feature_observations', 'features', false), item('observation_max_events', 'observations'), item('dashboard_local_only', 'general', true)];

test('a setting is on the first page or in one expert tab, never in both', () => {
  const tabs = Object.fromEntries(items.map(entry => [entry.key, layout.expertTab(entry)]));
  assert.deepEqual(tabs, {feature_hitl: null, feature_dag: 'Coordination', trust_mode: 'Security', retention_messages_keep_days: null, retention_events_keep_days: 'Retention',
    presence_ttl_seconds: 'Connections', attention_unclaimed_seconds: 'Attention', metrics_mode: null, meta_harness_receipt_display: null,
    feature_observations: 'Observations', observation_max_events: 'Observations', dashboard_local_only: null});
  const seen = layout.EXPERT_TABS.flatMap(tab => layout.expertItems(items, tab, {feature_observations: true}).map(entry => entry.key));
  assert.equal(new Set(seen).size, seen.length);
});

test('the limits of external observations appear after somebody turns them on', () => {
  const keys = values => layout.expertItems(items, 'Observations', values).map(entry => entry.key);
  assert.deepEqual(keys({}), ['feature_observations']);
  assert.deepEqual(keys({feature_observations: true}), ['feature_observations', 'observation_max_events']);
});

test('every essential setting exists on the Server', () => {
  const server = readFileSync(new URL('../../src/okto_nexus/config.py', import.meta.url), 'utf8');
  for (const key of Object.keys({...layout.ESSENTIAL, ...layout.ACCESS})) assert.ok(server.includes(key), key);
});

test('a cleanup is a sentence', () => {
  const tables = {messages: {deleted: 3}, events: {deleted: 0}, receipts: {deleted: 2}};
  assert.equal(layout.cleanupSummary({tables}, true), 'A cleanup would delete 3 messages, 2 other records.');
  assert.equal(layout.cleanupSummary({tables}, false), 'Deleted 3 messages, 2 other records.');
  assert.equal(layout.cleanupSummary({tables: {}}, true), 'There is nothing to delete.');
  assert.equal(layout.cleanupSummary({}, false), 'There was nothing to delete.');
});
