// Report "overview": key figures against the period before, the chart, and the lists: pages, sources, places, devices, goals, links.
// Its lists stop after the first rows. With full=1 they do not: the "Show all" buttons ask for that.
import { sourceLabel, channelOf } from '../sources.mjs';
import { readConfig, pageName } from '../config.mjs';
import { period, bucketer, buckets } from '../time.mjs';
import { ratio, numberSet } from './common.mjs';
import { pagesIn } from './pages.mjs';
import { historyTotals, historyBy, historyDays, historySpan, trackedSince } from '../history.mjs';
import { nameOf } from '../words.mjs';

// The lists that come from the visits, and what a visit counts for in each. null: not known. A city is told apart by its region and
// its country: US~Illinois~Springfield.
const DIMS = {
  source: (v) => v.source, channel: (v) => v.channel, medium: (v) => v.medium, campaign: (v) => v.campaign, country: (v) => v.country,
  region: (v) => (v.region === null ? null : `${v.country ?? ''}~${v.region}`), city: (v) => (v.city === null ? null : `${v.country ?? ''}~${v.region ?? ''}~${v.city}`),
  device: (v) => v.device, browser: (v) => v.browser, system: (v) => v.os, entry: (v) => v.entry, exit: (v) => v.exit,
};
const NAMES = Object.keys(DIMS), READ = Object.values(DIMS);
const MANY = 10_000; // values of a list. No site has that many: past it someone makes them up, and they count together as "other"

/**
 * The visits of a period, read once: the totals, and the visitors of each value of DIMS. One query per figure would read the same
 * rows ten times. `see(row, visitor)` gets each visit, oldest first, for the chart.
 * A list of visitors per value would take most of the memory. Instead `firsts` has the values of the first visit of each visitor, by
 * their number, and `others` the few values that came with a later visit.
 */
function visitsIn(db, site, r, see) {
  const lists = NAMES.map(() => new Map()), wide = NAMES.length; // value -> { number, visitors, visits }
  const numbers = new Map(); // a number per visitor
  let firsts = new Uint16Array(wide * 1024);
  const others = numberSet();
  let visits = 0, pageviews = 0, duration = 0, bounces = 0;
  for (const row of db.each(
    `SELECT started_at, visitor, pages, duration, source, channel, medium, campaign, country, region, city, device, browser, os, entry, exit
     FROM visits WHERE site = ? AND started_at >= ? AND started_at < ? ORDER BY started_at`, site.id, r.from, r.to)) {
    visits += 1, (pageviews += row.pages), (duration += row.duration), (bounces += row.pages <= 1 ? 1 : 0);
    let visitor = numbers.get(row.visitor);
    const fresh = visitor === undefined;
    if (fresh) numbers.set(row.visitor, (visitor = numbers.size));
    if (numbers.size * wide > firsts.length) {
      const wider = new Uint16Array(firsts.length * 2);
      wider.set(firsts), (firsts = wider);
    }
    for (let i = 0; i < wide; i += 1) {
      const list = lists[i];
      let name = READ[i](row), value = list.get(name);
      if (!value && list.size >= MANY) value = list.get((name = 'other'));
      if (!value) list.set(name, (value = { number: list.size, visitors: 0, visits: 0 }));
      value.visits += 1;
      const place = visitor * wide + i;
      if (fresh) firsts[place] = value.number;
      else if (firsts[place] === value.number) continue;
      else if (!others.add(place * 65_536 + value.number)) continue;
      value.visitors += 1;
    }
    see(row, visitor);
  }
  return { visitors: numbers.size, visits, pageviews, duration: visits ? duration / visits : null, bounces, by: Object.fromEntries(NAMES.map((name, i) => [name, lists[i]])) };
}
/** The same totals alone, for the period before. */
const totalsIn = (db, site, r) => db.get(
  `SELECT COUNT(DISTINCT visitor) AS visitors, COUNT(*) AS visits, COALESCE(SUM(pages),0) AS pageviews, AVG(duration) AS duration, SUM(CASE WHEN pages <= 1 THEN 1 ELSE 0 END) AS bounces
   FROM visits WHERE site = ? AND started_at >= ? AND started_at < ?`, site.id, r.from, r.to);

/**
 * What visitors did, from one pass over the events: { goals, links }. The rows come sorted, so nobody is kept in memory to count each
 * one once.
 */
function done(db, site, r, most) {
  const own = site.domain.toLowerCase().replace(/^www\./, '');
  const isOwn = (href) => {
    const host = /^https?:\/\/([^/:?#]*)/i.exec(href)?.[1].toLowerCase().replace(/^www\./, '');
    return host === own || !!host?.endsWith('.' + own);
  };
  const lists = { goal: [], click: [] }; // only the best ones stay: anyone can make up names
  const order = (a, b) => b.visitors - a.visitors || b.count - a.count || (a.name < b.name ? -1 : 1);
  let now = null, person = null;
  for (const x of db.each(
    `SELECT e.kind, e.ref AS name, e.visitor AS person, COUNT(*) AS n, MAX(e.text) AS text,
       CASE e.kind WHEN 'goal' THEN (SELECT v.source FROM visits v WHERE v.site = e.site AND v.id = e.visit) END AS source
     FROM events e WHERE e.site = ? AND e.ts >= ? AND e.ts < ? AND (e.kind = 'goal' OR (e.kind = 'click' AND e.ref NOT LIKE '/%'))
     GROUP BY e.kind, name, person, source ORDER BY e.kind, name, person, source`,
    site.id, r.from, r.to,
  )) {
    if (now?.name !== x.name || now.kind !== x.kind) {
      if (x.kind === 'click' && isOwn(x.name)) continue;
      const list = lists[x.kind];
      if (list.length > most * 4) list.sort(order), (list.length = most);
      list.push((now = { kind: x.kind, name: x.name, visitors: 0, count: 0, text: '', sources: new Map() })), (person = null);
    }
    now.count += x.n;
    if (x.text > now.text) now.text = x.text;
    if (x.person !== person) now.visitors += 1, (person = x.person);
    if (x.source && (now.sources.has(x.source) || now.sources.size < 1000)) now.sources.set(x.source, (now.sources.get(x.source) ?? 0) + 1);
  }
  const [goals, links] = [lists.goal, lists.click].map((list) => list.sort(order).slice(0, most));
  return {
    goals: goals.map(({ name, visitors, count, sources }) => ({
      name, visitors, count, sources: [...sources].map(([source, n]) => ({ source, label: sourceLabel(source), visitors: n })).sort((a, b) => b.visitors - a.visitors || (a.label < b.label ? -1 : 1)).slice(0, 5),
    })),
    links: links.map(({ name, visitors, count, text }) => ({ href: name, label: name.replace(/^https?:\/\/(www\.)?/i, '').replace(/\/$/, ''), text: text || null, visitors, clicks: count })),
  };
}

/** Are regions and cities measured? Yes when the period has some, or the last visits: without them, nothing gives them now. */
function placesIn(db, site, by) {
  const now = db.get('SELECT COUNT(region) AS region, COUNT(city) AS city FROM (SELECT region, city FROM visits WHERE site = ? ORDER BY started_at DESC LIMIT 1000)', site);
  const has = (name) => now[name] > 0 || [...by[name].keys()].some((key) => key !== null);
  return { regions: has('region'), cities: has('city') };
}

/**
 * Imported visitors are counted per day: someone who comes on two days counts twice. Measured here, they count once. To compare two
 * periods when one of them has imported days, both are counted per day: { current, previous }. Null when there are none.
 */
function byDay(db, site, r) {
  const old = [r, r.previous].map(({ from, to }) => historyTotals(db, site.id, from, to).visitors);
  if (!old.some(Boolean)) return null;
  const day = bucketer('day', site.timezone);
  const [current, previous] = [r, r.previous].map(({ from, to }, i) => {
    const last = new Map(); // the last day of each visitor: the visits come oldest first
    let count = 0;
    for (const v of db.each('SELECT started_at, visitor FROM visits WHERE site = ? AND started_at >= ? AND started_at < ? ORDER BY started_at', site.id, from, to)) {
      const date = day(v.started_at);
      if (last.get(v.visitor) !== date) (count += 1), last.set(v.visitor, date);
    }
    return count + old[i];
  });
  return { current, previous };
}

export default function overview(db, site, q) {
  const s = site.id;
  const cfg = readConfig(site);
  const tracked = trackedSince(db, s), history = historySpan(db, s);
  const first = Math.min(tracked ?? Infinity, history?.first ?? Infinity);
  const r = period(q, site);
  const most = (rows) => (q.full ? 1000 : rows);

  // Chart: the figures of each step.
  const tz = site.timezone;
  const stepOf = bucketer(r.step, tz);
  const now = stepOf(Date.now()), start = tracked == null ? '9' : stepOf(tracked);
  const keys = buckets(r, tz).filter((k) => k <= now); // exact dates can go past now: those steps are not zero, they have not come
  const series = new Map(keys.map((k) => [k, { key: k, visitors: 0, pageviews: 0, visits: 0, bounces: 0, bouncesOf: 0, duration: 0 }]));
  const lastStep = []; // of each visitor
  const paths = new Map(); // source -> channel -> visits: a link of Google can also be an ad
  let landings = new Map(); // what pagesIn() asks about the first page of each visit, or null when there are too many: then it counts them
  const seen = visitsIn(db, site, r, (row, visitor) => {
    const b = series.get(stepOf(row.started_at));
    if (b && lastStep[visitor] !== b) (b.visitors += 1), (lastStep[visitor] = b);
    if (b) (b.pageviews += row.pages), (b.visits += 1), (b.duration += row.duration), (b.bounces += row.pages <= 1 ? 1 : 0);
    let ways = paths.get(row.source);
    if (!ways && paths.size < MANY) paths.set(row.source, (ways = new Map()));
    if (ways) ways.set(row.channel, (ways.get(row.channel) ?? 0) + 1);
    if (!landings || row.entry === null) return;
    let page = landings.get(row.entry);
    if (!page) landings.size < MANY ? landings.set(row.entry, (page = { n: 0, search: 0, ai: 0 })) : (landings = null);
    if (page) (page.n += 1), (page.search += row.channel === 'search' ? 1 : 0), (page.ai += row.channel === 'ai' ? 1 : 0);
  });
  const imported = new Map();
  for (const row of historyDays(db, s, r.from, r.to)) {
    const k = stepOf(row.ts);
    const b = series.get(k);
    if (!b) continue;
    (b.pageviews += row.pageviews), imported.set(k, (imported.get(k) ?? 0) + row.visitors);
    if (row.bounces != null) (b.bounces += row.bounces), (b.bouncesOf += row.visitors);
  }

  const kpis = ({ from, to }, v) => {
    const before = historyTotals(db, s, from, to); // imported days before tracking started
    const here = tracked != null && tracked < to, any = here || before.visitors + before.pageviews > 0;
    return { // null: nobody was counting then
      visitors: any ? v.visitors + before.visitors : null,
      visits: here ? v.visits : null,
      pageviews: any ? v.pageviews + before.pageviews : null,
      avgDuration: v.duration == null ? null : Math.round(v.duration),
      bounceRate: ratio(v.bounces + before.bounces, v.visits + before.bouncesOf),
    };
  };
  const current = kpis(r, seen), previous = kpis(r.previous, totalsIn(db, site, r.previous));

  /**
   * A list from the visits: [{ key, label, visitors, visits }]. `key` is null when it is not known. dim: its name in the imported days,
   * `keyOf` how they write a value. The rows are made once the list is cut: there can be thousands.
   */
  const listOf = (name, { rows = 12, label = nameOf, dim = null, keyOf = (key) => key || null, unknown = true } = {}) => {
    const here = seen.by[name], before = new Map();
    if (dim) for (const h of historyBy(db, s, r.from, r.to, dim)) before.set(keyOf(h.key), (before.get(keyOf(h.key)) ?? 0) + h.visitors);
    const visitors = (key) => (here.get(key)?.visitors ?? 0) + (before.get(key) ?? 0);
    return [...new Set([...here.keys(), ...before.keys()])]
      .filter((key) => unknown || key !== null)
      .sort((a, b) => visitors(b) - visitors(a)).slice(0, most(rows))
      .map((key) => ({ key, label: key === null ? null : label(key), visitors: visitors(key), visits: here.get(key)?.visits ?? 0 }));
  };
  /** The channel that most visits of a source came by. The other tool does not say it. */
  const mostly = (source) => [...(paths.get(source) ?? [])].sort((a, b) => b[1] - a[1])[0]?.[0] ?? channelOf(source);
  const sources = listOf('source', { rows: 40, label: sourceLabel, dim: 'source', keyOf: (key) => key || 'direct' })
    .map((row) => ({ source: row.key, channel: mostly(row.key), ...row }));
  const channels = listOf('channel', { rows: 1000, dim: 'source', keyOf: (key) => channelOf(key || 'direct') })
    .map(({ label, ...row }) => ({ channel: row.key, ...row }));
  // Links with utm_ parameters: the medium and the campaign of each visit.
  const utm = ['campaign', 'medium']
    .flatMap((name) => listOf(name, { unknown: false }).map(({ key, label, ...row }) => ({ name, value: key, ...row })))
    .sort((a, b) => b.visitors - a.visitors || (a.value < b.value ? -1 : 1)).slice(0, most(12)); // equal ones always in the same order
  const place = (key) => key.split('~').at(-1), path = (key) => pageName(cfg, key);

  return {
    site: { id: site.id, name: site.name, domain: site.domain, timezone: site.timezone },
    period: r,
    trackingSince: Number.isFinite(first) ? first : null,
    imported: history && (tracked == null || history.first < tracked) ? { from: history.first, to: Math.min(history.last, tracked ?? Infinity), origin: history.origin } : null,
    online: db.get('SELECT COUNT(DISTINCT visitor) AS n FROM visits WHERE site = ? AND last_at > ?', s, Date.now() - 5 * 60_000).n,
    measures: placesIn(db, s, seen.by), // what this site ever measured: the rest is hidden, not empty
    current,
    previous: first < r.previous.to ? previous : null, // no comparison with a period we did not measure
    previousPart: Math.min(1, Math.max(0, (r.previous.to - first) / (r.previous.to - r.previous.from || 1))), // how much of it was: 0 to 1
    byDay: byDay(db, site, r),
    // unfinished: the hour, day or month going on now. measured: were visits measured here by then?
    series: [...series.values()].map(({ bounces, bouncesOf, duration, ...b }) => ({
      ...b, visitors: b.visitors + (imported.get(b.key) ?? 0), bounceRate: ratio(bounces, b.visits + bouncesOf), unfinished: b.key === now,
      avgDuration: b.visits ? Math.round(duration / b.visits) : null, measured: b.key >= start,
    })),
    sources,
    channels,
    utm,
    countries: listOf('country', { dim: 'country' }),
    regions: listOf('region', { label: place, unknown: false }),
    cities: listOf('city', { label: place, unknown: false }),
    devices: listOf('device', { dim: 'device' }),
    browsers: listOf('browser', { dim: 'browser' }),
    systems: listOf('system', { dim: 'os' }),
    entries: listOf('entry', { label: path, unknown: false }),
    exits: listOf('exit', { label: path, unknown: false }),
    ...done(db, site, r, most(12)),
    pages: pagesIn(db, site, r, most(q.pages === '200' ? 200 : 30), landings),
  };
}
