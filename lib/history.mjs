// Numbers imported from another tool (scripts/vercel.mjs), kept per day in the "history" table.
// They only count for days before this server started tracking the site, so a day is never counted twice.
// Visitors are unique per day: over several days they add up (a person seen on two days counts twice).
import { DAY, tzOffset } from './time.mjs';

export const DIMS = ['total', 'page', 'source', 'country', 'device', 'browser', 'os'];

/** How a day is stored: noon UTC of its date ("YYYY-MM-DD"), wherever the site is. */
const noon = (day) => Date.parse(`${String(day).slice(0, 10)}T00:00:00Z`) + DAY / 2;
/** To compare a moment with those days: what the clocks of the site show then, written as if it were UTC. */
const zoneOf = (db, site) => db.get('SELECT timezone FROM sites WHERE id = ?', site)?.timezone ?? 'UTC';
const clock = (tz, at) => at + tzOffset(tz, at);

/** When tracking started on this server (the first visit), or null. */
export const trackedSince = (db, site) => db.get('SELECT MIN(started_at) AS t FROM visits WHERE site = ?', site).t ?? null;

/** Imported days count when they are over before tracking started: their noon is before this. */
const border = (tz, since) => (since == null ? Infinity : clock(tz, since) - DAY / 2 + 1);

/** Imported days that count between from and to: whole days before tracking started. */
const counted = (db, site, from, to) => {
  const tz = zoneOf(db, site);
  return [clock(tz, from), Math.min(clock(tz, to), border(tz, trackedSince(db, site)))];
};

/** Erase the imported days that never counted, as this server measured them too. Done before the oldest visits are erased
 * (keep.mjs): the first visit is then a later one, and those days would come back in the reports. */
export function forgetMeasuredDays(db, site) {
  const since = trackedSince(db, site);
  if (since != null) db.run('DELETE FROM history WHERE site = ? AND ts >= ?', site, border(zoneOf(db, site), since));
}

/**
 * Totals imported for the period, zeros when there is nothing: { visitors, pageviews, bounces, bouncesOf }. `bounces` left after
 * one page, among `bouncesOf` visitors: those of the days for which the other tool said it.
 */
export function historyTotals(db, site, from, to) {
  const [a, b] = counted(db, site, from, to);
  if (a >= b) return { visitors: 0, pageviews: 0, bounces: 0, bouncesOf: 0 };
  return { ...db.get(`SELECT COALESCE(SUM(visitors),0) AS visitors, COALESCE(SUM(pageviews),0) AS pageviews, COALESCE(SUM(bounces),0) AS bounces,
    COALESCE(SUM(CASE WHEN bounces IS NULL THEN 0 ELSE visitors END),0) AS bouncesOf FROM history WHERE site = ? AND dim = 'total' AND ts >= ? AND ts < ?`, site, a, b) };
}

/** Imported rows of one dimension for the period, summed per value: [{ key, visitors, pageviews }]. */
export function historyBy(db, site, from, to, dim) {
  const [a, b] = counted(db, site, from, to);
  if (a >= b) return [];
  return db.all('SELECT key, SUM(visitors) AS visitors, SUM(pageviews) AS pageviews FROM history WHERE site = ? AND dim = ? AND ts >= ? AND ts < ? GROUP BY key', site, dim, a, b);
}

/** Imported days of the period: [{ ts, visitors, pageviews, bounces }]. `ts` is noon where the site is. */
export function historyDays(db, site, from, to) {
  const [a, b] = counted(db, site, from, to);
  if (a >= b) return [];
  const tz = zoneOf(db, site);
  return db.all("SELECT ts, visitors, pageviews, bounces FROM history WHERE site = ? AND dim = 'total' AND ts >= ? AND ts < ? ORDER BY ts", site, a, b)
    .map((day) => ({ ...day, ts: day.ts - tzOffset(tz, day.ts) }));
}

/** The beginning of the first imported day and the end of the last one, and where they came from, or null. */
export function historySpan(db, site) {
  const r = db.get("SELECT MIN(ts) AS first, MAX(ts) AS last, MAX(origin) AS origin FROM history WHERE site = ? AND dim = 'total'", site);
  if (r?.first == null) return null;
  const tz = zoneOf(db, site), at = (ts) => ts - tzOffset(tz, ts);
  return { first: at(r.first - DAY / 2), last: at(r.last + DAY / 2), origin: r.origin };
}

/** Replace what was imported from one origin for a site. rows: [{ day: 'YYYY-MM-DD', dim, key, visitors, pageviews, bounces? }]. */
export function importHistory(db, site, origin, rows) {
  return db.tx(() => {
    db.run('DELETE FROM history WHERE site = ? AND origin = ?', site, origin);
    const sum = new Map();
    for (const r of rows) {
      if (!DIMS.includes(r.dim)) continue;
      const ts = noon(r.day);
      const key = r.dim === 'total' ? '' : String(r.key ?? '');
      const id = `${r.dim}\u0000${ts}\u0000${key}`;
      const s = sum.get(id) ?? { ts, dim: r.dim, key, visitors: 0, pageviews: 0, bounces: null };
      s.visitors += Math.max(0, Math.round(r.visitors || 0));
      s.pageviews += Math.max(0, Math.round(r.pageviews || 0));
      if (r.bounces != null) s.bounces = Math.min(s.visitors, (s.bounces ?? 0) + Math.max(0, Math.round(r.bounces)));
      sum.set(id, s);
    }
    let n = 0;
    for (const s of sum.values()) {
      if (!s.visitors && !s.pageviews) continue;
      db.run('INSERT OR REPLACE INTO history (site, ts, dim, key, visitors, pageviews, bounces, origin) VALUES (?, ?, ?, ?, ?, ?, ?, ?)', site, s.ts, s.dim, s.key, s.visitors, s.pageviews, s.bounces, origin);
      n++;
    }
    return n;
  });
}
