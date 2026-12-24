// Report "speed": Core Web Vitals from real visits at the 75th percentile, overall, by device and by page.
import { readConfig, pageName } from '../config.mjs';
import { period } from '../time.mjs';
import { nameOf } from '../words.mjs';

const VITALS = { lcp: [2500, 4000], inp: [200, 500], cls: [0.1, 0.25], fcp: [1800, 3000], ttfb: [800, 1800] };
const NAMES = Object.keys(VITALS);
const PAGES = 1000; // the most measured pages are looked at: anyone can send measures of pages that do not exist

/** How many times each value came: every measure of the period counts, and a million of them take little memory. */
const tally = () => ({ samples: 0, seen: NAMES.map(() => new Map()) });
function add(t, row) {
  t.samples += 1;
  for (let i = 0; i < NAMES.length; i += 1) {
    const v = row[NAMES[i]];
    if (v === null) continue;
    const value = NAMES[i] === 'cls' ? Math.round(v * 1000) / 1000 : Math.round(v);
    t.seen[i].set(value, (t.seen[i].get(value) ?? 0) + 1);
  }
}
function p75(seen) {
  let left = 0;
  for (const n of seen.values()) left += n;
  left = Math.ceil(left * 0.75);
  for (const value of [...seen.keys()].sort((a, b) => a - b)) if ((left -= seen.get(value)) <= 0) return value;
  return null;
}
const score = (t) => Object.fromEntries(NAMES.map((m, i) => {
  const v = p75(t.seen[i]), [good, poor] = VITALS[m];
  return [m, { p75: v, rating: v === null ? null : v <= good ? 'good' : v <= poor ? 'fair' : 'poor' }];
}));

export default function speed(db, site, q) {
  const r = period(q, site);
  const cfg = readConfig(site);
  const all = tally(), devices = new Map();
  const pages = new Map(db.all('SELECT path FROM vitals WHERE site = ? AND ts >= ? AND ts < ? GROUP BY path HAVING COUNT(*) >= 3 ORDER BY COUNT(*) DESC LIMIT ?', site.id, r.from, r.to, PAGES)
    .map(({ path }) => [path, tally()]));
  for (const row of db.each('SELECT path, device, lcp, inp, cls, fcp, ttfb FROM vitals WHERE site = ? AND ts >= ? AND ts < ?', site.id, r.from, r.to)) {
    if (!devices.has(row.device)) devices.set(row.device, tally());
    add(all, row), add(devices.get(row.device), row);
    if (pages.has(row.path)) add(pages.get(row.path), row);
  }
  return {
    samples: all.samples,
    overall: score(all),
    devices: [...devices].map(([device, t]) => ({ device: nameOf(device), samples: t.samples, ...score(t) })),
    pages: [...pages]
      .map(([path, t]) => ({ path, label: pageName(cfg, path), samples: t.samples, ...score(t) }))
      .sort((a, b) => (b.lcp.p75 ?? 0) - (a.lcp.p75 ?? 0))
      .slice(0, 20),
    thresholds: VITALS,
  };
}
