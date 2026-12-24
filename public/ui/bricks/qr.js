// A QR code (ISO/IEC 18004), drawn in the page: what it holds is a secret, so no other server is asked for a picture.
//
//   qr(text, label) -> an <svg>. It holds 213 bytes at most: bytes mode, correction level M (15% of it can be unreadable), versions 5 to 10.
//
// Always black on white, in a light and in a dark theme: many cameras do not read the opposite.
import { esc } from '../kit.js';

/** version: [bytes in all, bytes of correction per block, blocks] */
const SIZES = { 5: [134, 24, 2], 6: [172, 16, 4], 7: [196, 18, 4], 8: [242, 22, 4], 9: [292, 22, 5], 10: [346, 26, 5] };
const MASKS = [
  (r, c) => (r + c) % 2, (r) => r % 2, (r, c) => c % 3, (r, c) => (r + c) % 3, (r, c) => ((r >> 1) + Math.floor(c / 3)) % 2,
  (r, c) => ((r * c) % 2) + ((r * c) % 3), (r, c) => (((r * c) % 2) + ((r * c) % 3)) % 2, (r, c) => (((r + c) % 2) + ((r * c) % 3)) % 2,
]; // a module is turned over where its mask gives 0

// Reed-Solomon, in the field of 256 values of the standard (0x11d).
const POWER = [], LOG = [];
for (let i = 0, x = 1; i < 255; i++, x = (x << 1) ^ (x > 127 ? 0x11d : 0)) [POWER[i], LOG[x]] = [x, i];
const times = (a, b) => (a && b ? POWER[(LOG[a] + LOG[b]) % 255] : 0);
function correction(data, count) {
  let divisor = [1];
  for (let i = 0; i < count; i++) divisor = [...divisor, 0].map((v, j) => v ^ times(divisor[j - 1] ?? 0, POWER[i]));
  const rest = [...data, ...Array(count).fill(0)];
  for (let i = 0; i < data.length; i++) {
    const first = rest[i];
    divisor.forEach((v, j) => (rest[i + j] ^= times(v, first)));
  }
  return rest.slice(data.length);
}

/** The text and its correction, as the bytes to place. */
function bytesOf(text) {
  const bytes = [...new TextEncoder().encode(text)];
  const version = Number(Object.keys(SIZES).find((v) => bytes.length + (v < 10 ? 2 : 3) <= SIZES[v][0] - SIZES[v][1] * SIZES[v][2]));
  if (!version) throw new Error('too long for a QR code');
  const [all, extra, blocks] = SIZES[version], room = all - extra * blocks;
  // Mode 4 (bytes), the length on 8 or 16 bits, the bytes, 4 zeros: everything is shifted by half a byte.
  const halves = [4, ...(version < 10 ? [] : [bytes.length >> 12, (bytes.length >> 8) & 15]), (bytes.length >> 4) & 15, bytes.length & 15, ...bytes.flatMap((b) => [b >> 4, b & 15]), 0];
  const data = Array.from({ length: room }, (_, i) => (i * 2 < halves.length ? halves[i * 2] * 16 + halves[i * 2 + 1] : (i - halves.length / 2) % 2 ? 0x11 : 0xec));
  // Cut in blocks, the longer ones last, then sent one byte of each in turn.
  const short = Math.floor(room / blocks), longer = blocks - (room % blocks);
  const parts = Array.from({ length: blocks }, (_, b) => data.slice(b * short + Math.max(0, b - longer), (b + 1) * short + Math.max(0, b + 1 - longer)));
  const inTurn = (lists, length) => Array.from({ length }, (_, i) => lists.flatMap((l) => (i < l.length ? [l[i]] : []))).flat();
  return { version, bytes: [...inTurn(parts, short + 1), ...inTurn(parts.map((p) => correction(p, extra)), extra)] };
}

/** `bits` followed by the rest of its division: the errors in the format and the version can be found too. */
const guarded = (value, bits, divisor) => {
  let rest = value << bits;
  for (let i = 31 - Math.clz32(rest); i >= bits; i--) if ((rest >> i) & 1) rest ^= divisor << (i - bits);
  return (value << bits) | rest;
};

/** How hard a camera finds it: long lines of one color, squares, false corners, too much of one color. The lowest is the best. */
function penalty(rows) {
  const lines = [...rows, ...rows.map((_, c) => rows.map((r) => r[c]))].map((l) => l.join(''));
  let sum = 0;
  for (const l of lines) {
    for (const [run] of l.matchAll(/0{5,}|1{5,}/g)) sum += run.length - 2;
    sum += 40 * [...l.matchAll(/(?=10111010000|00001011101)/g)].length;
  }
  for (let r = 1; r < rows.length; r++) for (let c = 1; c < rows.length; c++) if (rows[r][c] === rows[r - 1][c] && rows[r][c] === rows[r][c - 1] && rows[r][c] === rows[r - 1][c - 1]) sum += 3;
  const dark = rows.flat().filter(Boolean).length / rows.length ** 2;
  return sum + 10 * Math.floor(Math.abs(dark - 0.5) * 20);
}

/** The rows of the picture, 1 is black. `forced`: one mask, for the tests. */
export function qrRows(text, forced) {
  const { version, bytes } = bytesOf(text), size = 17 + 4 * version;
  const rows = Array.from({ length: size }, () => Array(size).fill(null)); // null: free for the data
  const square = (row, col, reach, black) => {
    for (let r = -reach; r <= reach; r++) for (let c = -reach; c <= reach; c++) if (rows[row + r]?.[col + c] !== undefined) rows[row + r][col + c] = black(Math.max(Math.abs(r), Math.abs(c))) ? 1 : 0;
  };
  // Drawn in this order: the dotted lines, the small squares where they do not touch a corner, the three corners.
  for (let i = 0; i < size; i++) rows[6][i] = rows[i][6] = 1 - (i % 2);
  const at = version < 7 ? [6, size - 7] : [6, (size - 1) / 2, size - 7];
  for (const r of at) for (const c of at) if (!((r === 6 && (c === 6 || c === size - 7)) || (c === 6 && r === size - 7))) square(r, c, 2, (d) => d !== 1);
  for (const [r, c] of [[3, 3], [3, size - 4], [size - 4, 3]]) square(r, c, 4, (d) => d !== 2 && d !== 4);

  // The correction level (M is 0) and the mask, twice, then the version, twice.
  const format = (target, mask) => {
    const bits = guarded(mask, 10, 0x537) ^ 0x5412, bit = (i) => (bits >> i) & 1;
    for (let i = 0; i < 15; i++) {
      target[i < 6 ? i : i < 8 ? i + 1 : size - 15 + i][8] = bit(i);
      target[8][i < 8 ? size - 1 - i : i === 8 ? 7 : 14 - i] = bit(i);
    }
    target[size - 8][8] = 1;
  };
  format(rows, 0); // their place is taken
  if (version > 6) {
    const bits = guarded(version, 12, 0x1f25);
    for (let i = 0; i < 18; i++) rows[Math.floor(i / 3)][size - 11 + (i % 3)] = rows[size - 11 + (i % 3)][Math.floor(i / 3)] = (bits >> i) & 1;
  }

  // The data: two columns at a time from the right, up then down, around what is drawn already.
  const free = [];
  for (let right = size - 1, up = true; right > 0; right -= right === 8 ? 3 : 2, up = !up) {
    for (let i = 0; i < size; i++) for (const c of [right, right - 1]) if (rows[up ? size - 1 - i : i][c] === null) free.push([up ? size - 1 - i : i, c]);
  }
  const masked = (mask) => {
    const out = rows.map((r) => [...r]);
    free.forEach(([r, c], i) => (out[r][c] = (((bytes[i >> 3] ?? 0) >> (7 - (i & 7))) & 1) ^ (MASKS[mask](r, c) ? 0 : 1)));
    format(out, mask);
    return out;
  };
  if (forced !== undefined) return masked(forced);
  return MASKS.map((_, mask) => masked(mask)).map((r) => [penalty(r), r]).reduce((best, x) => (x[0] < best[0] ? x : best))[1];
}

export function qr(text, label) {
  const rows = qrRows(text), side = rows.length + 8; // with the white edge of 4 modules that readers need
  const black = rows.map((row, r) => [...row.join('').matchAll(/1+/g)].map((m) => `M${m.index} ${r}h${m[0].length}v1h-${m[0].length}z`).join('')).join('');
  return `<svg class="qr" role="img" aria-label="${esc(label)}" viewBox="-4 -4 ${side} ${side}" shape-rendering="crispEdges"><path fill="#fff" d="M-4-4h${side}v${side}h-${side}z"/><path fill="#000" d="${black}"/></svg>`;
}
