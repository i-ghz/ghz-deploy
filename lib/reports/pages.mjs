// Report "pages": every page, its views, time on screen, how far it is read, and how people entered it.
import { readConfig, pageName } from '../config.mjs';
import { period } from '../time.mjs';
import { historyBy } from '../history.mjs';

export default function pages(db, site, q) {
  return pagesIn(db, site, period(q, site), 200);
}

const MANY = 10_000; // pages looked at, the most viewed: anyone can send views of pages that do not exist

/** Pages seen between r.from and r.to, most viewed first. `landings`: the visits that began on each page, when they were counted
 * already: path -> { n, search, ai }. */
export function pagesIn(db, site, r, limit = 100, landings = null) {
  const cfg = readConfig(site);
  const rows = db.all(
    `SELECT path, COUNT(*) AS views, COUNT(DISTINCT visitor) AS visitors, AVG(ms) AS ms, AVG(depth) AS depth,
            SUM(CASE WHEN depth >= 75 THEN 1 ELSE 0 END) AS deep, COUNT(depth) AS measured
     FROM events WHERE site = ? AND kind = 'view' AND ts >= ? AND ts < ? GROUP BY path ORDER BY views DESC, path LIMIT ${MANY}`,
    site.id, r.from, r.to,
  );
  // Imported days (before tracking started) add views and visitors; time and reading were not measured then. The list is cut
  // after that: a page few people read now can be the most read of the old tool.
  const old = new Map(historyBy(db, site.id, r.from, r.to, 'page').map((h) => [h.key, h]));
  for (const p of rows) {
    const h = old.get(p.path);
    if (h) (p.views += h.pageviews), (p.visitors += h.visitors), old.delete(p.path);
  }
  for (const h of old.values()) rows.push({ path: h.key, views: h.pageviews, visitors: h.visitors, ms: null, depth: null, deep: 0, measured: 0, old: true });
  rows.sort((a, b) => b.views - a.views || (a.path < b.path ? -1 : 1));
  rows.length = Math.min(rows.length, limit);
  const entries = landings ?? new Map(
    db.all(
      `SELECT entry AS path, COUNT(*) AS n, SUM(CASE WHEN channel = 'search' THEN 1 ELSE 0 END) AS search, SUM(CASE WHEN channel = 'ai' THEN 1 ELSE 0 END) AS ai
       FROM visits WHERE site = ? AND started_at >= ? AND started_at < ? AND entry IN (SELECT value FROM json_each(?)) GROUP BY entry`,
      site.id, r.from, r.to, JSON.stringify(rows.map((p) => p.path)),
    ).map((e) => [e.path, e]),
  );
  const landed = (p, key) => (p.old ? null : entries.get(p.path)?.[key] ?? 0); // the other tool does not say on which page a visit began
  return rows.map((p) => ({
    path: p.path,
    label: pageName(cfg, p.path),
    views: p.views,
    visitors: p.visitors,
    avgTime: p.ms == null ? null : Math.round(p.ms),
    avgDepth: p.depth == null ? null : Math.round(p.depth),
    readThrough: p.measured ? p.deep / p.measured : null,
    entries: landed(p, 'n'),
    fromSearch: landed(p, 'search'),
    fromAi: landed(p, 'ai'),
  }));
}
