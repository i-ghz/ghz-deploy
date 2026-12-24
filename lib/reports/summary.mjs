// Every site at once, for another program (GET /api/summary).
import { readConfig, pageName } from '../config.mjs';
import { historyBy, historyTotals, trackedSince } from '../history.mjs';
import { channelOf } from '../sources.mjs';
import { DAY, midnight } from '../time.mjs';
import { pagesIn } from './pages.mjs';

export default function summary(db, days = 7) {
  const now = Date.now();
  return db.all('SELECT * FROM sites ORDER BY created_at').map((site) => {
    const id = site.id, from = now - days * DAY, to = now + 1;
    const cfg = readConfig(site), since = trackedSince(db, id) ?? Infinity;
    /** The visitors of a period, with the days imported from another tool, or null when nobody was counting. */
    const visitors = (a, b) => {
      const here = db.get('SELECT COUNT(DISTINCT visitor) AS n FROM visits WHERE site = ? AND started_at >= ? AND started_at < ?', id, a, b).n;
      const before = historyTotals(db, id, a, b).visitors;
      return since < b || before ? here + before : null;
    };
    // The channel that most visits of a source came by is asked for the ones that are shown.
    const sources = new Map(db.all('SELECT source, COUNT(DISTINCT visitor) AS visitors FROM visits WHERE site = ? AND started_at >= ? GROUP BY source ORDER BY visitors DESC LIMIT 1000', id, from)
      .map((s) => [s.source, s.visitors]));
    for (const h of historyBy(db, id, from, to, 'source')) sources.set(h.key || 'direct', (sources.get(h.key || 'direct') ?? 0) + h.visitors);
    const channel = (source) => db.get('SELECT channel FROM visits WHERE site = ? AND started_at >= ? AND source = ? GROUP BY channel ORDER BY COUNT(*) DESC LIMIT 1', id, from, source)?.channel ?? channelOf(source);
    return {
      id,
      name: site.name,
      domain: site.domain,
      online: db.get('SELECT COUNT(DISTINCT visitor) AS n FROM visits WHERE site = ? AND last_at > ?', id, now - 5 * 60_000).n,
      today: { visitors: visitors(midnight(now, site.timezone), to) },
      period: { days, visitors: visitors(from, to), previousVisitors: visitors(from - days * DAY, from) },
      sources: [...sources].sort((a, b) => b[1] - a[1]).slice(0, 8).map(([source, n]) => ({ source, channel: channel(source), visitors: n })),
      pages: pagesIn(db, site, { from, to }, 200).map((p) => ({ ...p, label: pageName(cfg, p.path) })),
    };
  });
}
