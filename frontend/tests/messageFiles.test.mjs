import assert from 'node:assert/strict';
import test from 'node:test';
import {moduleURL} from './homeR1Support.mjs';

const files = await import(await moduleURL('messageFiles.ts'));
const file = (name, size = 10, lastModified = 1) => ({name, size, lastModified});

test('a message takes files up to its limits and says what it left out', () => {
  const first = files.addFiles([], [file('a.txt'), file('big.zip', files.MAX_FILE_BYTES + 1), file('a.txt')]);
  assert.deepEqual(first.files.map(item => item.file.name), ['a.txt']);
  assert.equal(first.problem, 'big.zip is larger than 25 MB.');
  const many = files.addFiles(first.files, Array.from({length: 21}, (_, index) => file(`${index}.txt`)));
  assert.equal(many.files.length, 20);
  assert.equal(many.problem, 'One message can have 20 files.');
  assert.equal(new Set(many.files.map(item => item.key)).size, 20);
  assert.equal(files.addFiles(first.files, [file('b.txt', files.MAX_FILE_BYTES)]).problem, null);
});

test('files alone are a message too', () => {
  assert.equal(files.wordsWithFiles('  ', 0), '');
  assert.equal(files.wordsWithFiles('', 1), 'See the attached file.');
  assert.equal(files.wordsWithFiles('', 2), 'See the attached files.');
  assert.equal(files.wordsWithFiles(' Read this ', 2), 'Read this');
});

test('only a picture of a normal size shows in the conversation', () => {
  assert.ok(files.isPicture({media_type: 'image/png', size_bytes: 1000}));
  for (const other of [{media_type: 'image/tiff'}, {media_type: 'text/html'}, {}, {media_type: 'image/png', size_bytes: 20 * 1024 * 1024}]) assert.ok(!files.isPicture(other));
  assert.deepEqual([500, 2048, 1572864].map(files.fileSize), ['500 B', '2 KB', '1.5 MB']);
});

test('a dropped folder is not a file', () => {
  const item = (name, isDirectory) => ({kind: 'file', getAsFile: () => file(name), webkitGetAsEntry: () => ({isDirectory})});
  const found = files.transferred({items: [item('notes.md', false), item('photos', true), {kind: 'string'}]});
  assert.deepEqual([found.files.map(entry => entry.name), found.folders], [['notes.md'], true]);
});
