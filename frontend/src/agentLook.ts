// The look of an agent: a color and a face. The drawing comes from the Nexus
// mark, where one hub is linked to its satellites. Here the hub is the head and
// the satellites are the antennas. An agent without a choice gets its look from
// its own id, so it is always the same one.
import {agentColor, hashOf, PALETTE} from './graph/agentColor';

export interface Look {color: string | null; avatar: string | null}
type Shape =
  | {kind: 'dot'; x: number; y: number; r: number; light?: boolean}
  | {kind: 'line'; d: string; width?: number; square?: boolean}
  | {kind: 'fill'; d: string; light?: boolean};
/** `antennas` are angles in degrees around the head: 0 is right and -90 is up. */
export interface Face {label: string; antennas: number[]; shapes: Shape[]}

const dot = (x: number, y: number, r: number, light = false): Shape => ({kind: 'dot', x, y, r, light});
const line = (d: string, width = 2, square = false): Shape => ({kind: 'line', d, width, square});
const fill = (d: string, light = false): Shape => ({kind: 'fill', d, light});
const eyes = (r = 2.1) => [dot(18.6, 22.6, r), dot(29.4, 22.6, r)];
const SMILE = line('M19 28.6Q24 33 29 28.6');
const spark = (x: number, y: number) => fill(`M${x} ${y - 4}Q${x + .7} ${y - .7} ${x + 4} ${y}Q${x + .7} ${y + .7} ${x} ${y + 4}Q${x - .7} ${y + .7} ${x - 4} ${y}Q${x - .7} ${y - .7} ${x} ${y - 4}Z`);

export const FACES: Record<string, Face> = {
  hub: {label: 'Friendly', antennas: [-40, 220], shapes: [...eyes(), SMILE]},
  visor: {label: 'Visor', antennas: [-90], shapes: [fill('M18 18.2h12a4.4 4.4 0 0 1 0 8.8H18a4.4 4.4 0 0 1 0-8.8Z'), dot(19.4, 22.6, 1.7, true), dot(28.6, 22.6, 1.7, true), line('M21.4 31.4h5.2')]},
  scout: {label: 'One eye', antennas: [-122, -58], shapes: [dot(24, 22.6, 5.4), dot(25.9, 20.8, 1.7, true), line('M20.6 32Q24 34 27.4 32')]},
  wink: {label: 'Wink', antennas: [-60], shapes: [dot(18.6, 22.6, 2.1), line('M26.4 23.4Q29.4 20.4 32.4 23.4'), line('M18.6 28.4Q24 34 29.4 28.4')]},
  scholar: {label: 'Glasses', antennas: [180, 0], shapes: [line('M14.4 22.6a4 4 0 1 0 8 0a4 4 0 1 0-8 0M25.6 22.6a4 4 0 1 0 8 0a4 4 0 1 0-8 0M22.4 22.2q1.6-1 3.2 0', 1.7), dot(18.4, 22.8, 1.3), dot(29.6, 22.8, 1.3), line('M21 31.4Q24 33 27 31.4')]},
  calm: {label: 'Calm', antennas: [-90, 180, 0], shapes: [line('M15.6 22Q18.6 25 21.6 22M26.4 22Q29.4 25 32.4 22'), line('M20.6 29.8Q24 32.2 27.4 29.8')]},
  pixel: {label: 'Pixel', antennas: [-135, -45], shapes: [fill('M16.4 20.4h4.4v4.4h-4.4ZM27.2 20.4h4.4v4.4h-4.4Z'), line('M18.4 28.8v2.2h11.2v-2.2', 2, true)]},
  curious: {label: 'Curious', antennas: [-75, 215], shapes: [line('M14.8 22a3.6 3.6 0 1 0 7.2 0a3.6 3.6 0 1 0-7.2 0', 1.8), dot(18.4, 22, 1.5), dot(29.6, 22.6, 2), line('M22.3 31a1.9 1.9 0 1 0 3.8 0a1.9 1.9 0 1 0-3.8 0', 1.7)]},
  grin: {label: 'Grin', antennas: [-125, -90, -55], shapes: [...eyes(), fill('M17.4 27.4h13.2a6.6 6.6 0 0 1-13.2 0Z')]},
  focus: {label: 'Focused', antennas: [-155, -25], shapes: [dot(18.6, 23.6, 2.1), dot(29.4, 23.6, 2.1), line('M15.8 18.4h5.4M26.8 18.4h5.4'), line('M20 30.6Q25 31.8 28.4 29')]},
  star: {label: 'Dazzled', antennas: [-90, -162, -18], shapes: [spark(18.4, 22.6), spark(29.6, 22.6), SMILE]},
  okto: {label: 'Okto', antennas: [50, 77, 103, 130], shapes: [fill('M18.4 18.4a2.3 2.3 0 0 1 2.3 2.3v3.6a2.3 2.3 0 0 1-4.6 0v-3.6a2.3 2.3 0 0 1 2.3-2.3ZM29.6 18.4a2.3 2.3 0 0 1 2.3 2.3v3.6a2.3 2.3 0 0 1-4.6 0v-3.6a2.3 2.3 0 0 1 2.3-2.3Z'), dot(19, 20.6, .9, true), dot(30.2, 20.6, .9, true), line('M22 30.4Q24 32 26 30.4')]},
};
/** The same head with the job of the agent in place of a face. */
export const SYMBOLS: Record<string, string> = {
  code: 'Code', terminal: 'Terminal', bug: 'Bugs', review: 'Review', test: 'Tests', security: 'Security', data: 'Data',
  docs: 'Documents', design: 'Design', idea: 'Ideas', launch: 'Launch', plan: 'Planning',
};
const SYMBOL_ANTENNAS = [[-40, 220], [-90], [-122, -58], [180, 0], [-135, -45], [-60]];

export type Drawing = {kind: 'face'; id: string; label: string; antennas: number[]} | {kind: 'symbol'; id: string; label: string; antennas: number[]};
export const avatarValue = (drawing: Pick<Drawing, 'kind' | 'id'>) => `${drawing.kind}:${drawing.id}`;

const FACE_IDS = Object.keys(FACES), SYMBOL_IDS = Object.keys(SYMBOLS);
export const AVATARS = {faces: FACE_IDS.map(id => `face:${id}`), symbols: SYMBOL_IDS.map(id => `symbol:${id}`)};

export function autoAvatar(id: string): string {
  return `face:${FACE_IDS[hashOf(`${id}/face`) % FACE_IDS.length]}`;
}

/** An unknown value comes from another version, so the agent keeps its own look. */
export function drawing(id: string, avatar?: string | null): Drawing {
  const [kind, name] = (avatar ?? '').split(':');
  if (kind === 'symbol' && Object.hasOwn(SYMBOLS, name))
    return {kind, id: name, label: SYMBOLS[name], antennas: SYMBOL_ANTENNAS[SYMBOL_IDS.indexOf(name) % SYMBOL_ANTENNAS.length]};
  const face = kind === 'face' && Object.hasOwn(FACES, name) ? name : autoAvatar(id).slice(5);
  return {kind: 'face', id: face, label: FACES[face].label, antennas: FACES[face].antennas};
}

/** A first look for a new agent that differs from the ones already here. */
export function freshLook(others: {agent_id: string; color: string | null; avatar?: string | null}[], start = Math.random()): {color: string; avatar: string} {
  const colors = others.map(item => agentColor(item.agent_id, item.color).toLowerCase());
  const faces = others.map(item => avatarValue(drawing(item.agent_id, item.avatar)));
  const least = (options: string[], used: string[]) => {
    const count = (option: string) => used.filter(item => item === option).length;
    const fewest = Math.min(...options.map(count)), free = options.filter(option => count(option) === fewest);
    return free[Math.min(free.length - 1, Math.floor(start * free.length))];
  };
  return {color: least(PALETTE, colors), avatar: least(AVATARS.faces, faces)};
}
