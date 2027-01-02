import assert from 'node:assert/strict';
import test from 'node:test';
import {moduleURL} from './homeR1Support.mjs';

const groups = await import(await moduleURL('agentGroups.ts'));
const {readList, writeList} = await import(await moduleURL('hooks/useGroupMemory.ts', {react: 'data:text/javascript,export const useCallback=0,useState=0'}));
const ring = await import(await moduleURL('groupRing.ts', {'./teamPresentation': 'data:text/javascript,export const MAP={width:400,height:280}'}));
const agent = (agent_id, group) => ({agent_id, group}), of = item => item.group;
const team = [agent('nova', 'Backend'), agent('theo', null), agent('iris', 'frontend'), agent('atlas', 'backend'), agent('milo', undefined), agent('sage', 'Team 10'), agent('ada', 'Team 2')];
const sections = groups.groupSections(team, of);

test('groups stand by name without case, agents keep their order, and the ones without a group are last', () => {
  assert.deepEqual(sections.map(({name, agents}) => [name, agents.map(item => item.agent_id)]),
    [['Backend', ['nova', 'atlas']], ['frontend', ['iris']], ['Team 2', ['ada']], ['Team 10', ['sage']], [null, ['theo', 'milo']]]);
  assert.deepEqual(groups.groupNames(team), ['Backend', 'frontend', 'Team 2', 'Team 10']);
  assert.equal(groups.sectionName(sections.at(-1)), 'Without a group');
});

test('without any group there is nothing to divide, also with an older Nexus', () => {
  for (const agents of [[], [agent('a', null), agent('b', '')], [{agent_id: 'a'}]]) assert.deepEqual(groups.groupSections(agents, of), []);
  assert.deepEqual(groups.groupSections([agent('a', 'One')], of).map(section => section.name), ['One']);
});

test('a name has one form, and other letters are the same group', () => {
  assert.equal(groups.groupName('  Back \t end '), 'Back end');
  assert.equal(groups.groupKey('BÜRO'), groups.groupKey('bu\u0308ro'));
  assert.deepEqual([null, undefined, '', '  '].map(groups.groupKey), ['', '', '', '']);
  // The rule of Nexus, so that the page warns before two groups become one.
  for (const [one, other] of [['Straße', 'STRASSE'], ['ΟΔΟΣ', 'οδος'], ['ﬁnance', 'FINANCE'], ['Web', 'We\u200db\u2800'], ['❤️ Web', '❤ web']])
    assert.equal(groups.groupKey(one), groups.groupKey(other), one);
  assert.notEqual(groups.groupKey('Yazı'), groups.groupKey('Yazi'));
  assert.equal(groups.sameGroup(['Straße'], null, 'STRASSE'), 'Straße');
});

test('the suggestions complete the text, and a complete name offers all groups again', () => {
  const names = ['Backend', 'Frontend', 'Release'];
  assert.deepEqual([groups.suggestedGroups(names, ''), groups.suggestedGroups(names, 'END'), groups.suggestedGroups(names, 'backend'), groups.suggestedGroups(names, 'Docs')],
    [names, ['Backend', 'Frontend'], names, []]);
});

test('a closed group says who waits for the person, or else who works', () => {
  const say = (...agents) => groups.groupState(agents);
  assert.deepEqual(say({working: true}, {asks: true}, {}), {text: '1 waits for you', asks: true});
  assert.deepEqual(say({asks: true}, {asks: true}), {text: '2 wait for you', asks: true});
  assert.deepEqual(say({working: true}, {working: true}, {}), {text: '2 working', asks: false});
  assert.equal(say({}, {}), null);
});

test('no choice and every group are the same, and a group that went away leaves the choice', () => {
  const choose = (chosen, key) => groups.toggleGroup(chosen, key, sections);
  assert.deepEqual(choose([], 'team 2'), ['team 2']);
  assert.deepEqual(choose(['team 2'], 'backend'), ['backend', 'team 2']);
  assert.deepEqual(choose(['backend', 'team 2'], 'team 2'), ['backend']);
  assert.deepEqual(choose(['backend', 'frontend', 'team 2', 'team 10'], ''), []);
  assert.deepEqual(groups.groupChoice(['removed', ''], sections), ['']);
  assert.deepEqual(groups.groupChoice(['removed'], sections), []);
});

test('a message counts with both sides in view, and the others are only a number', () => {
  const view = new Set(['a', 'b']), inside = id => view.has(id), known = id => 'abcd'.includes(id);
  const message = (from, ...to) => ({from_agent_id: from, deliveries: to.map(recipient_agent_id => ({recipient_agent_id}))});
  assert.deepEqual([message('a', 'b'), message('a', 'c', 'b'), message('a', 'c'), message('c', 'b'), message('a', 'operator')].map(item => groups.messageInView(item, inside)), [true, true, false, false, false]);
  const link = (from, to, count) => ({from, to, count, last_at: ''});
  assert.equal(groups.messagesOutside([link('a', 'b', 9), link('a', 'c', 2), link('d', 'b', 3), link('c', 'd', 9), link('operator', 'a', 9), link('removed', 'a', 9)], inside, known), 5);
  assert.deepEqual([{from: 'a', to: 'b'}, {from: 'operator', to: 'a'}, {from: 'a', to: null}, {from: null, to: 'a'}, {from: 'a', to: 'c'}, {from: null, to: 'c'}].map(item => groups.momentInView(item, inside)),
    [true, true, true, true, false, false]);
});

test('a form sends the group only when the person changed it', () => {
  assert.deepEqual([groups.changedGroup('Backend', ' Backend '), groups.changedGroup(null, ''), groups.changedGroup(undefined, 'Docs'), groups.changedGroup('Backend', ' ')], [{}, {}, {group: 'Docs'}, {group: null}]);
});

test('one group is saved with as few calls as possible', () => {
  const change = (old, name, ...chosen) => groups.groupChanges(team, old, name, new Set(chosen));
  assert.deepEqual(change('Backend', 'Backend', 'nova', 'atlas').map(item => item.agents), [['atlas']], 'the other spelling becomes the same');
  assert.deepEqual(change('frontend', 'frontend', 'iris'), []);
  assert.deepEqual(change('frontend', 'frontend', 'iris', 'theo'), [{agents: ['theo'], group: 'frontend'}]);
  assert.deepEqual(change('frontend', ' Web ', 'iris'), [{agents: ['iris'], group: 'Web'}]);
  assert.deepEqual(change('Backend', 'Core', 'nova', 'sage'), [{agents: ['atlas'], group: null}, {agents: ['nova', 'sage'], group: 'Core'}]);
  assert.deepEqual(change(null, 'Docs', 'theo', 'milo'), [{agents: ['theo', 'milo'], group: 'Docs'}]);
});

test('the name of another group makes the two one, with the spelling that exists', () => {
  const names = groups.groupNames(team);
  assert.deepEqual([groups.sameGroup(names, 'Backend', 'FRONTEND'), groups.sameGroup(names, 'Backend', 'BACKEND'), groups.sameGroup(names, null, 'backend'), groups.sameGroup(names, null, 'New')], ['frontend', null, 'Backend', null]);
  assert.deepEqual(groups.groupChanges(team, 'Team 2', 'FRONTEND', new Set(['ada', 'iris'])), [{agents: ['ada'], group: 'frontend'}]);
});

test('the window of a group keeps what the person chose, and follows what happens elsewhere', () => {
  const first = new Set(['nova', 'atlas']), members = (agents, ...touched) => [...groups.groupMembers(agents, 'Backend', first, new Map(touched))];
  assert.deepEqual(members(team), ['nova', 'atlas']);
  assert.deepEqual(members(team, ['atlas', false], ['iris', true], ['gone', true]), ['nova', 'iris'], 'an agent that went away is no reason to stop');
  // Somebody took Nova out and put Milo in.
  const later = team.map(item => item.agent_id === 'nova' ? agent('nova', null) : item.agent_id === 'milo' ? agent('milo', 'backend') : item);
  assert.deepEqual(members(later), ['nova', 'atlas', 'milo']);
  assert.deepEqual(members(later, ['milo', false]), ['nova', 'atlas']);
  assert.deepEqual([...groups.groupMembers(team, null, new Set(), new Map([['theo', true]]))], ['theo']);
});

/** A Nexus that fails at some calls. `lost`: it makes the change, and only the answer gets lost. */
function nexus(agents, {fails = [], lost = [], unread = []} = {}) {
  const sent = []; let reads = 0;
  return {sent, read: async () => {if (unread.includes(reads++)) throw new Error('No answer.'); return agents;}, send: async change => {
    const call = sent.push(change) - 1;
    if (fails.includes(call)) throw new Error('Nothing was sent.');
    agents = agents.map(item => change.agents.includes(item.agent_id) ? {...item, group: change.group} : item);
    if (lost.includes(call)) throw new Error('No answer.');
  }};
}
test('a save uses the agents of now, and says when only a part is done', async () => {
  const wanted = agents => groups.groupChanges(agents, 'Backend', 'Backend', new Set(['nova', 'iris'])), leave = {agents: ['atlas'], group: null}, join = {agents: ['iris'], group: 'Backend'};
  const save = async options => {const there = nexus(team, options), words = await groups.saveGroup(there.read, wanted, there.send).then(() => 'saved', reason => reason.message); return [words, there.sent];};
  assert.deepEqual(await save(), ['saved', [leave, join]]);
  assert.deepEqual(await save({fails: [0]}), ['Nothing was sent.', [leave]]);
  assert.deepEqual(await save({fails: [1]}), ['Only a part of the change was saved. Save again for the rest.', [leave, join]]);
  assert.deepEqual(await save({lost: [1]}), ['saved', [leave, join]], 'everything is done, only the answer got lost');
  assert.deepEqual(await save({unread: [0]}), ['No answer.', []]);
  assert.deepEqual(await save({fails: [1], unread: [1]}), ['Only a part of the change was saved. Save again for the rest.', [leave, join]]);
  // The next save sends only what is left.
  const there = nexus(team, {fails: [1]});
  await groups.saveGroup(there.read, wanted, there.send).catch(() => {}); await groups.saveGroup(there.read, wanted, there.send);
  assert.deepEqual(there.sent, [leave, join, join]);
});

test('this browser remembers a short list, and a page works without storage', () => {
  const kept = new Map(), store = {getItem: key => kept.get(key) ?? null, setItem: (key, value) => kept.set(key, value)};
  writeList('closed-groups-agents', ['backend', ''], store);
  assert.deepEqual([...kept.keys()], ['okto-nexus-closed-groups-agents']);
  assert.deepEqual(readList('closed-groups-agents', store), ['backend', '']);
  assert.deepEqual(readList('closed-groups-chat', store), []);
  const broken = {getItem() {throw new Error('blocked');}, setItem() {throw new Error('full');}};
  writeList('x', ['a'], broken); writeList('x', ['a'], null);
  for (const other of [broken, null, {getItem: () => '{"a":1}'}, {getItem: () => 'not json'}]) assert.deepEqual(readList('x', other), []);
  assert.deepEqual(readList('x', {getItem: () => '["a",1,null]'}), ['a']);
});

test('on the map the agents of one group stand side by side inside the picture, with their name', () => {
  const make = sizes => sizes.map((size, group) => ({name: group === sizes.length - 1 && size === 1 ? null : `Group number ${group}`, ids: Array.from({length: size}, (_, index) => `${group}-${index}`)}));
  for (const scale of [.8, 1.25]) for (const sizes of [[1, 2], [3, 3, 2, 1], [2, 2, 2, 2, 2, 2], [6, 6], [11, 1]]) {
    const given = make(sizes), {places, areas, part} = ring.groupRing(given, scale), said = `${sizes} at ${scale}`;
    assert.equal(places.size, sizes.reduce((sum, size) => sum + size, 0)); assert.equal(areas.length, given.filter(group => group.name).length, said);
    const far = (a, b) => Math.hypot(places.get(a).x - places.get(b).x, places.get(a).y - places.get(b).y) * scale;
    for (const [id, {x, y}] of places) {
      assert.ok(x * scale >= 38 && (400 - x) * scale >= 38 && (y - part.top) * scale >= 30 && (part.top + part.height - y) * scale >= 46, `${id} of ${said}`);
      // A face never stands on the area of another group.
      for (const other of places.keys()) if (other[0] !== id[0]) assert.ok(far(id, other) > ring.AREA / 2 + 20, `${id} and ${other} of ${said}`);
    }
  }
  const [one, two] = [ring.groupRing(make([2, 2]), 1), ring.groupRing(make([2, 2]), 1)];
  assert.deepEqual([...one.places], [...two.places]);
  assert.deepEqual(one.areas.map(area => area.below), [false, true]);
  assert.ok(one.places.get('0-0').x < one.places.get('0-1').x && one.places.get('0-0').y < one.places.get('1-0').y);
});

test('the name of an agent never covers the name of a group, and the name of a group stays in the picture', () => {
  // Names of agents and groups can be as long as their places.
  for (const scale of [.75, 1, 1.28]) for (const sizes of [[1, 2], [3, 3], [3, 3, 3], [1, 4, 1], [2, 2, 2, 2], [5, 3, 1], [4, 4, 4], [1, 2, 3, 4, 2], [11, 1]]) {
    const given = sizes.map((size, group) => ({name: 'x'.repeat(40), ids: Array.from({length: size}, (_, index) => `${group}-${index}`)})), {places, areas, part, room} = ring.groupRing(given, scale);
    assert.ok(room >= ring.AREA && room <= 104);
    for (const {words, below} of areas) {
      const line = [...words.matchAll(/(-?[\d.]+) (-?[\d.]+)/g)].map(found => found.slice(1).map(part => part * scale));
      for (let index = 1; index < line.length; index++) for (const high of below ? [-15, -9, -4] : [3, 9, 13]) {
        const [[fromX, fromY], [toX, toY]] = [line[index - 1], line[index]], long = Math.hypot(toX - fromX, toY - fromY);
        const x = (fromX + toX) / 2 + (toY - fromY) / long * high, y = (fromY + toY) / 2 - (toX - fromX) / long * high, said = `${sizes} at ${scale}: ${Math.round(x)} ${Math.round(y)}`;
        assert.ok(x >= 0 && x <= 400 * scale && y >= part.top * scale && y <= (part.top + part.height) * scale, said);
        // The name of an agent is 18 pixels high and starts 2 pixels below its face.
        for (const place of places.values()) assert.ok(Math.abs(x - place.x * scale) >= room / 2 || Math.abs(y - place.y * scale - 31) >= 9, said);
      }
    }
  }
});

test('two agents of two groups stand side by side, each below the name of its group', () => {
  const {places, areas} = ring.groupRing([{name: 'Backend', ids: ['a']}, {name: 'Docs', ids: ['b']}], 1.25), ends = path => [...path.matchAll(/([\d.]+) ([\d.]+)/g)].map(found => found.slice(1).map(Number));
  assert.ok(places.get('a').x < places.get('b').x); assert.equal(Math.round(places.get('a').y), Math.round(places.get('b').y));
  for (const [index, id] of ['a', 'b'].entries()) {
    const [[left, top], [right, same]] = ends(areas[index].words);
    assert.equal(top, same); assert.ok(top < places.get(id).y && Math.abs((left + right) / 2 - places.get(id).x) < .1 && left >= 0 && right <= 400);
  }
  assert.deepEqual(areas.map(area => [area.label, area.below]), [['Backend', false], ['Docs', false]]);
});

test('a name that is too long ends with three dots, and never cuts a letter in two', () => {
  assert.deepEqual([ring.shorten('Backend', 7), ring.shorten('Backend', 5), ring.shorten('Back end', 6), ring.shorten('🐙🐙🐙', 2), ring.shorten('Docs', 0)], ['Backend', 'Back…', 'Back…', '🐙…', 'D…']);
});
