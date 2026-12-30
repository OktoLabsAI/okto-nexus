import assert from 'node:assert/strict';
import test from 'node:test';
import {moduleURL} from './homeR1Support.mjs';

const {isVideo} = await import(await moduleURL('videoFiles.ts'));

test('a video plays by its type, and by its name only when the type says nothing', () => {
  for (const [media_type, filename] of [['video/mp4', 'a'], ['Video/WebM; codecs=vp9', 'a.bin'], ['video/quicktime', 'a.mov'], ['application/octet-stream', 'A.MKV'], ['', 'a.mp4']])
    assert.ok(isVideo({media_type, filename}), `${media_type} ${filename}`);
  for (const [media_type, filename] of [['video/mp2t', 'app.ts'], ['text/plain', 'notes.mp4'], ['image/gif', 'a.gif'], ['audio/mpeg', 'a.mp3'], ['application/octet-stream', 'a.bin']])
    assert.ok(!isVideo({media_type, filename}), `${media_type} ${filename}`);
});
