import {mkdtemp, readFile, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath, pathToFileURL} from 'node:url';
import assert from 'node:assert/strict';
import test from 'node:test';
import {transform} from 'esbuild';
import {loadConfigFromFile} from 'vite';

// The minifier breaks this function of xterm for older targets. The terminal then stays black.
test('the built terminal answers a harness that asks for a mode', async () => {
  const {config} = await loadConfigFromFile({command: 'build', mode: 'production'}, fileURLToPath(new URL('../vite.config.ts', import.meta.url)));
  const source = await readFile(new URL('../node_modules/@xterm/xterm/lib/xterm.mjs', import.meta.url), 'utf8');
  const {code} = await transform(source, {minify: true, format: 'esm', target: config.build.target ?? ['es2020', 'edge88', 'firefox78', 'chrome87', 'safari14']});
  const folder = await mkdtemp(join(tmpdir(), 'okto-xterm-'));
  try {
    await writeFile(join(folder, 'xterm.mjs'), code);
    const {Terminal} = await import(pathToFileURL(join(folder, 'xterm.mjs')).href);
    const terminal = new Terminal({cols: 80, rows: 24, allowProposedApi: true}), sent = [];
    terminal.onData(data => sent.push(data));
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('The terminal did not read the text.')), 2000);
      terminal.write('\x1b[?2026$phello', () => {clearTimeout(timer); resolve();});
    });
    assert.match(sent.join(''), /^\x1b\[\?2026;\d\$y$/);
    assert.equal(terminal.buffer.active.getLine(0).translateToString(true), 'hello');
  } finally {
    await rm(folder, {recursive: true});
  }
});
