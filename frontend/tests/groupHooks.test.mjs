import assert from 'node:assert/strict';
import {existsSync, readFileSync} from 'node:fs';
import test from 'node:test';
import ts from 'typescript';

/** Runs a hook of the page again and again like React does: first the drawing, then the effects that changed, and once more for each new state. */
function runner() {
  let slots = [], at = 0, again = false, effects = [];
  const slot = first => {if (at === slots.length) slots.push(first()); return slots[at++];};
  const same = (a, b) => Boolean(a && b) && a.length === b.length && a.every((value, index) => Object.is(value, b[index]));
  const effect = (run, needs) => {const own = slot(() => ({})); effects.push(() => {if (same(own.needs, needs)) return; own.leave?.(); own.needs = needs; own.leave = run();});};
  const memo = (run, needs) => {const own = slot(() => ({})); if (!same(own.needs, needs)) Object.assign(own, {needs, value: run()}); return own.value;};
  const react = {useRef: first => slot(() => ({current: first})), useEffect: effect, useLayoutEffect: effect, useMemo: memo, useCallback: (run, needs) => memo(() => run, needs),
    useState: first => {const own = slot(() => ({value: typeof first === 'function' ? first() : first})); return [own.value, next => {
      const value = typeof next === 'function' ? next(own.value) : next; if (!Object.is(value, own.value)) {own.value = value; again = true;}}];}};
  return {react, draw(hook, painted = () => {}) {
    let result;
    do {again = false; at = 0; effects = []; result = hook(); painted(result); effects.forEach(run => run());} while (again);
    return result;
  }};
}
function load(name, given) {
  const url = new URL(`../src/${name}`, import.meta.url), module = {exports: {}};
  const code = ts.transpileModule(readFileSync(url, 'utf8'), {compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022}}).outputText;
  new Function('exports', 'require', code)(module.exports, name => given[name] ?? load(new URL(existsSync(new URL(`${name}.ts`, url)) ? `${name}.ts` : `${name}.tsx`, url).pathname.split('/src/')[1], given));
  return module.exports;
}
const at = '2030-01-01T10:00:00Z', message = (from, to, id = `${from} ${to}`) => ({message_id: id, from_agent_id: from, deliveries: [{recipient_agent_id: to}], preview: id, created_at: at});
const row = (id, group) => ({id, group, identity: {name: id}, doing: 'ready'});

test('the list shows the row of a closed group only after the group is open', () => {
  const {react, draw} = runner(), {useOpenRow} = load('hooks/useOpenRow.ts', {react}), seen = [], sections = [{}];
  let open = false, here = 'a', drawn;
  const list = {querySelector: () => ({scrollIntoView: () => seen.push([here, drawn])})};
  const page = (given = sections) => draw(() => {const ref = useOpenRow(here, given, () => {open = true;}); ref.current = list; return open;}, now => {drawn = now ? 'open' : 'closed';});
  page([]); seen.length = 0;
  page(); assert.deepEqual(seen, [['a', 'open']]);
  // New data of the same conversation does not move the list.
  page([{}]); assert.equal(seen.length, 1);
  open = false; here = 'b'; page(); assert.deepEqual(seen.at(-1), ['b', 'open']);
});

test('the older messages of a quiet group come with the next reading after a problem', async () => {
  const calls = [], answers = {'c a': [message('c', 'a')], 'd a': [message('d', 'a')]}; let broken = ['d a'];
  const api = {messages: async ({agent, peer}) => {calls.push(`${agent} ${peer}`); if (broken.includes(`${agent} ${peer}`)) throw new Error('503'); return {items: answers[`${agent} ${peer}`]};}};
  globalThis.window = {localStorage: {getItem: key => key === 'okto-nexus-home-view' ? '["groups"]' : null, setItem() {}}};
  try {
    const {react, draw} = runner(), {useTeamView} = load('hooks/useTeamView.ts', {react, '../api': {api}});
    const rows = ['a', 'c', 'd'].map(id => row(id, 'Web')), pairs = ['c', 'd'].map(id => ({a: id, b: 'a', count: 1, lastAt: at, lastFrom: id}));
    const reading = () => ({generated_at: at, window_hours: 24, links: [], exchanges: [], work: {active: [], ended: []}});
    let team = reading(); const quiet = {playing: [], said: null}, look = async () => {draw(() => useTeamView(rows, pairs, team, quiet)); await new Promise(setImmediate); return draw(() => useTeamView(rows, pairs, team, quiet)).exchanges.map(item => item.message_id).sort();};
    assert.deepEqual(await look(), ['c a'], 'the answers that came are there');
    await look(); assert.equal(calls.length, 2, 'no second call without a new reading');
    broken = []; team = reading();
    assert.deepEqual(await look(), ['c a', 'd a']);
    team = reading(); await look(); assert.equal(calls.length, 4, 'nothing is missing any more');
  } finally {delete globalThis.window;}
});

test('a message outside the view does not wait in the line of the map, and does not end the words of one inside', t => {
  t.mock.timers.enable({apis: ['setTimeout']});
  globalThis.window = {setTimeout: (...given) => setTimeout(...given), clearTimeout: timer => clearTimeout(timer), matchMedia: () => ({matches: false})}; globalThis.document = {hidden: false};
  const now = t.mock.method(performance, 'now', () => 0);
  try {
    const reading = names => ({generated_at: at, window_hours: 24, exchanges: [], work: {active: [], ended: []},
      links: names.map((name, index) => ({from: name[0], to: name[1], count: 1, last_at: `2030-01-01T10:00:0${index}Z`}))});
    const play = (names, shows) => {
      const {react, draw} = runner(), {useTeamMoments} = load('hooks/useTeamMoments.ts', {react}), ref = shows && {current: shows}; let team = reading([]);
      const see = () => {const {playing, said} = draw(() => useTeamMoments(team, null, ref)); return [playing.map(item => item.from + item.to).join(), said && said.from + said.to];};
      see(); team = reading(names); see();
      return ms => {t.mock.timers.tick(ms); return see();};
    };
    const inside = ({from}) => from === 'a', many = ['xy', 'yx', 'xz', 'zx', 'yz', 'zy', 'xa', 'ab'];
    const late = play(many, inside), first = play(['ab', 'xy'], inside), everybody = play(many);
    assert.deepEqual([late(1), first(0), everybody(0)], [['ab', 'ab'], ['ab', 'ab'], ['xy', 'xy']], 'the one in view starts now');
    assert.deepEqual([late(4000), first(0)], [['', 'ab'], ['', 'ab']], 'its words stay as long as always');
  } finally {now.mock.restore(); delete globalThis.window; delete globalThis.document;}
});
