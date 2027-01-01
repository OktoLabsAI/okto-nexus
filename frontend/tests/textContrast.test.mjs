import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import palette from 'tailwindcss/colors.js';
import config from '../tailwind.config.js';

const css = readFileSync(new URL('../src/styles.css', import.meta.url), 'utf8');
const {surface, accent} = config.theme.extend.colors;
const rgb = hex => [1, 3, 5].map(at => parseInt(hex.slice(at, at + 2), 16));
const light = color => color.map(value => value / 255).map(value => value <= .04045 ? value / 12.92 : ((value + .055) / 1.055) ** 2.4)
  .reduce((sum, value, at) => sum + value * [.2126, .7152, .0722][at], 0);
const contrast = (one, two) => {
  const [low, high] = [light(one), light(two)].sort((a, b) => a - b);
  return (high + .05) / (low + .05);
};
const tokens = selector => Object.fromEntries([...css.split(`${selector} {`)[1].split('}')[0]
  .matchAll(/--text-([a-z]+-\d+): (\d+) (\d+) (\d+);/g)].map(([, name, ...values]) => [name, values.map(Number)]));
const themes = {
  ':root': ['#ffffff', surface[50], surface[100]],
  'html.dark': [surface[950], surface[900], surface[800]],
};

for (const [selector, backgrounds] of Object.entries(themes)) test(`small text is readable in ${selector}`, () => {
  const found = tokens(selector), used = Object.entries(config.theme.extend.textColor).flatMap(([color, shades]) => Object.keys(shades).map(shade => `${color}-${shade}`));
  assert.deepEqual(Object.keys(found).sort(), used.sort());
  for (const [name, color] of Object.entries(found)) for (const background of backgrounds)
    assert.ok(contrast(color, rgb(background)) >= 4.5, `${name} on ${background}: ${contrast(color, rgb(background)).toFixed(2)}`);
});

test('accent links and white text on an accent badge are readable', () => {
  for (const background of ['#ffffff', surface[50], accent[50]]) assert.ok(contrast(rgb(accent[600]), rgb(background)) >= 4.5, background);
});

test('the colored titles of the permission groups are readable', () => {
  const editor = readFileSync(new URL('../src/components/PermissionFlagsEditor.tsx', import.meta.url), 'utf8');
  const titles = [...editor.split('GROUP_COLORS')[1].split('};')[0].matchAll(/text-([a-z]+)-(\d+) dark:text-([a-z]+)-(\d+)/g)];
  const value = (theme, color, shade) => tokens(theme)[`${color}-${shade}`] ?? rgb(palette[color][shade]);
  assert.ok(titles.length > 10);
  for (const [title, color, shade, darkColor, darkShade] of titles) {
    assert.ok(contrast(value(':root', color, shade), rgb(surface[50])) >= 4.5, title);
    assert.ok(contrast(value('html.dark', darkColor, darkShade), rgb(surface[900])) >= 4.5, title);
  }
});
