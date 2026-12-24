// A line with a soft area under it. One value per row; a value that was not measured leaves a gap. A last row marked `unfinished` (the
// day going on) is joined by a dashed line: its value will still move.
import { T } from '../words.js';
import { esc, n } from '../kit.js';
import { empty } from './card.js';

export const chartBox = (id) => `<div class="chart-box" data-chart="${id}"></div>`;

const COUNT = 4; // intervals between the horizontal lines

/** The value of each horizontal line, at a readable interval. */
function scale(values, round) {
  const raw = Math.max(1, Math.max(...values) / COUNT), unit = 10 ** Math.floor(Math.log10(raw));
  const step = round?.(raw) ?? Math.ceil(+(raw / unit).toFixed(6)) * unit;
  return (i) => i * step;
}

const path = (points) => points.map(([x, y], i) => `${i ? 'L' : 'M'}${x} ${y}`).join('');

/** The measured points, cut where one is missing. */
function runs(points) {
  const out = [[]];
  for (const p of points) p ? out.at(-1).push(p) : out.at(-1).length && out.push([]);
  return out.filter((run) => run.length);
}

const indices = Array.from({ length: COUNT + 1 }, (_, i) => i);
const labelWidth = (labels, gap) => Math.max(...labels.map((s) => s.length)) * gap * .52;

/**
 * value: the field of a row to draw. format(v): how to write it. xLabel(row): under the axis. tip(row): HTML of the bubble.
 * top: the highest value possible (1 for a share), else the scale follows the values. round(interval): its intervals.
 */
export function drawChart(box, { rows, value, format = n, top: most, round, xLabel, tip, label }) {
  if (!box || !rows.length) return;
  const known = rows.map((row) => row[value]).filter((v) => v != null);
  if (!known.length) return void (box.innerHTML = empty(T.notMeasured));
  const ticks = most ? (i) => (i * most) / COUNT : scale(known, round), gap = parseFloat(getComputedStyle(box).fontSize);
  const W = box.clientWidth, H = box.clientHeight, left = labelWidth(indices.map((i) => format(ticks(i))), gap) + 1.2 * gap;
  const right = Math.max(gap, labelWidth([xLabel(rows.at(-1))], gap) / 2);
  const width = W - left - right, step = width / Math.max(1, rows.length - 1);
  const top = gap, bottom = H - 2 * gap, height = bottom - top;
  const x = (i) => (rows.length === 1 ? left + width / 2 : left + i * step);
  const y = (v) => bottom - (height * v) / ticks(COUNT);
  const intervals = Math.min(Math.max(1, Math.floor(width / (gap * 5))), rows.length - 1);
  const every = Math.ceil((rows.length - 1) / (intervals || 1)) || 1; // the last step always has its label, and the ones before it are evenly spaced
  const labels = rows.map((_, i) => i).filter((i) => (rows.length - 1 - i) % every === 0);
  const points = rows.map((row, i) => (row[value] == null ? null : [x(i), y(row[value])]));
  const dashed = rows.at(-1).unfinished && points.at(-1) && points.at(-2) ? points.slice(-2) : null;
  const solid = runs(dashed ? points.slice(0, -1) : points);
  box.innerHTML = `<svg class="chart" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true">
    ${indices.map((i) => `<g transform="translate(0 ${y(ticks(i))})"><line class="gridline" x1="${left}" x2="${W - right}"/><text x="${left - gap * .8}" y="4" text-anchor="end">${esc(format(ticks(i)))}</text></g>`).join('')}
    ${runs(points).map((run) => (run.length > 1 ? `<path class="area" d="${path(run)}L${run.at(-1)[0]} ${y(0)}L${run[0][0]} ${y(0)}Z"/>` : '')).join('')}
    ${solid.map((run) => (run.length > 1 ? `<path class="line" d="${path(run)}"/>` : `<circle class="point" cx="${run[0][0]}" cy="${run[0][1]}" r="3"/>`)).join('')}
    ${dashed ? `<path class="line dashed" d="${path(dashed)}"/>` : ''}
    ${labels.map((i) => `<text x="${x(i)}" y="${H - gap / 3}" text-anchor="middle">${esc(xLabel(rows[i]))}</text>`).join('')}
    <g class="cursor hidden"><line y1="${top}" y2="${bottom}"/><circle r="4"/></g>
  </svg><div class="tip hidden" aria-live="polite"></div>`;
  const bubble = box.querySelector('.tip'), cursor = box.querySelector('.cursor');
  let active = -1;
  function show(i) {
    if (i === active) return;
    active = i;
    cursor.classList.toggle('hidden', i < 0);
    bubble.classList.toggle('hidden', i < 0);
    if (i < 0) return;
    cursor.setAttribute('transform', `translate(${x(i)} 0)`);
    const dot = cursor.querySelector('circle');
    dot.classList.toggle('hidden', !points[i]);
    if (points[i]) dot.setAttribute('cy', points[i][1]);
    bubble.innerHTML = tip(rows[i]);
    bubble.style.left = Math.max(0, Math.min(x(i) - bubble.offsetWidth / 2, W - bubble.offsetWidth)) + 'px';
  }
  const point = (e) => {
    const at = e.clientX - box.getBoundingClientRect().left;
    show(at < left - gap || at > W - right + gap ? -1 : Math.max(0, Math.min(rows.length - 1, Math.round((at - x(0)) / step))));
  };
  box.onpointermove = box.onpointerdown = point;
  box.onpointerleave = (e) => {
    if (e.pointerType !== 'touch') show(-1);
  };
  box.onblur = () => show(-1);
  box.tabIndex = 0;
  if (label) box.setAttribute('role', 'group'), box.setAttribute('aria-label', label);
  box.onkeydown = (e) => {
    if (e.key === 'Escape') show(-1);
    if (e.key === 'ArrowRight') show(Math.min(rows.length - 1, active + 1));
    if (e.key === 'ArrowLeft') show(Math.max(0, active - 1));
  };
}
