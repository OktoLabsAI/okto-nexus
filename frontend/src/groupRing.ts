// Where the agents stand on the map when it shows groups: one ring, with a space between the groups and an area behind each one.
import {MAP} from './teamPresentation';

type Point = {x: number; y: number};
export interface GroupArea {
  name: string; /** As much of the name as its line has room for. */ label: string;
  /** The line through the faces, and the line that the name follows. */ path: string; words: string; /** The name stands on the lower half. */ below: boolean;
}
export interface GroupRing {places: Map<string, Point>; areas: GroupArea[]; part: {top: number; height: number}; /** In pixels: the room for the name of an agent. */ room: number}

/** In steps of the ring: the space between two groups, and how far a name goes past the last face. */
const GAP = .8, REACH = .5;
/** In pixels, because faces and words keep their size on a small map. A face has its name below it, so the middle of both is lower than the face. */
const LOWER = 8, TEXT = 16, LETTER = 6.4, FACE_AND_NAME = 62;
/** From that middle: how far the widest name of an agent goes to the side and down. It gets narrower before the ring is less than `RING`. */
const NAME = 52, NAME_LOW = 32, RING = 120;
export const AREA = 76;

const line = (points: Point[]) => points.map(({x, y}, index) => `${index ? 'L' : 'M'}${x.toFixed(1)} ${y.toFixed(1)}`).join('');

/** `scale` is how many pixels one unit of the map has. */
export function groupRing(groups: {name: string | null; ids: string[]}[], scale: number): GroupRing {
  const px = (pixels: number) => pixels / scale, count = groups.reduce((sum, group) => sum + group.ids.length, 0);
  const step = 2 * Math.PI / (count + groups.length * GAP), edge = px(AREA / 2 + TEXT), beside = count === 2;
  const half = Math.min(NAME, Math.max(AREA / 2, MAP.width * scale / 2 - TEXT - RING));
  const middle = {x: MAP.width / 2, y: MAP.height / 2 - 8}, across = Math.min(148, MAP.width / 2 - px(half + TEXT + 3));
  // Many faces need a higher ring, so that no name stands on the next face.
  const up = beside ? 0 : Math.min(190, Math.max(104, px(FACE_AND_NAME) / step));
  const along = (from: number, to: number, low: number, out = (_x: number, _y: number) => 0): Point[] => Array.from({length: 33}, (_, part) => {
    const turn = from + (to - from) * part / 32, x = Math.cos(turn), y = Math.sin(turn), far = px(out(x, y));
    return {x: middle.x + (across + far) * x, y: middle.y + low + (up + far) * y};
  });
  // The name of a group stands at the edge of its area, and beyond the names of its agents, which are wider at the sides.
  const outside = (x: number, y: number) => Math.max(AREA / 2, Math.abs(x) * half + Math.max(0, y) * NAME_LOW);
  const places = new Map<string, Point>(), areas: GroupArea[] = [];
  // The first group has its middle at the top. Two agents stand side by side.
  let turn = (beside ? -Math.PI : -Math.PI / 2) - ((groups[0]?.ids.length ?? 1) - 1) / 2 * step;
  for (const {name, ids} of groups) {
    const last = turn + (ids.length - 1) * step, half = Math.sin((turn + last) / 2);
    ids.forEach((id, index) => places.set(id, along(turn + index * step, turn, 0)[0]));
    if (name !== null) {
      // The words go from the left to the right on both halves.
      const below = half > .01, ends = [turn - REACH * step, last + REACH * step], [face] = along(turn, last, 0);
      // Around one of two faces a name would turn on its side, so it stands above.
      const words = beside ? [-edge, edge].map(aside => ({x: face.x + aside, y: face.y + px(LOWER - AREA / 2)}))
        : along(below ? ends[1] : ends[0], below ? ends[0] : ends[1], px(LOWER), outside);
      const length = words.reduce((sum, point, index) => index ? sum + Math.hypot(point.x - words[index - 1].x, point.y - words[index - 1].y) : 0, 0) * scale;
      areas.push({name, below, label: shorten(name, Math.floor(length / LETTER)), path: line(along(turn, last, px(LOWER))), words: line(words)});
    }
    turn = last + (1 + GAP) * step;
  }
  return {places, areas, part: {top: middle.y + px(LOWER) - up - edge, height: 2 * (up + edge) + px(LOWER)}, room: 2 * half};
}
/** The first letters of a name that is too long. */
export function shorten(text: string, room: number): string {
  const letters = [...text];
  return letters.length <= room ? text : `${letters.slice(0, Math.max(1, room - 1)).join('').trimEnd()}…`;
}
