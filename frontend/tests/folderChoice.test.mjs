import assert from 'node:assert/strict';
import test from 'node:test';
import {moduleURL} from './homeR1Support.mjs';
const {folderAbove, folderSteps, matchingFolders, recentFolders} = await import(await moduleURL('folderChoice.ts'));
const step = path => ({name: path.split('/').pop() || '/', path});

test('the path starts at the home folder when it is inside it', () => {
  const home = '/Users/ana';
  assert.deepEqual(folderSteps({home, parents: ['/', '/Users', home, `${home}/code`].map(step)}).map(item => item.name), ['Home', 'code']);
  assert.deepEqual(folderSteps({home, parents: ['/', '/Users', home].map(step)}).map(item => item.name), ['Home']);
  assert.deepEqual(folderSteps({home, parents: ['/', '/opt'].map(step)}).map(item => item.name), ['/', 'opt']);
});

test('the list starts beside the chosen folder', () => {
  assert.equal(folderAbove('/Users/ana/code/shop'), '/Users/ana/code');
  assert.equal(folderAbove('/Users/ana/code/shop/'), '/Users/ana/code');
  assert.equal(folderAbove('/shop'), '/');
  assert.equal(folderAbove('/'), '/');
});

test('known projects are offered once, without the chosen one', () => {
  assert.deepEqual(recentFolders(['/a', '/b', '/a', '', '/c', '/d', '/e', '/f'], '/b'), ['/a', '/c', '/d', '/e']);
});

test('the filter ignores the case', () => {
  const folders = [step('/x/Shop'), step('/x/api')];
  assert.deepEqual(matchingFolders(folders, ' sho ').map(item => item.name), ['Shop']);
  assert.equal(matchingFolders(folders, '').length, 2);
});
