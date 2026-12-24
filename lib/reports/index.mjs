// The reports the dashboard can ask for, at GET /api/sites/:id/<name>?period=...
// To add one: write lib/reports/<name>.mjs exporting `default (db, site, query) => data` (null for "not found"), then list it here.
import { historySpan } from '../history.mjs';
import overview from './overview.mjs';
import pages from './pages.mjs';
import speed from './speed.mjs';
import summary from './summary.mjs';

export const reports = { overview, pages, speed };

/** Run a report for a site. "Since the beginning" starts at the first imported day when there is history. */
export function runReport(db, site, name, query) {
  if (!Object.hasOwn(reports, name)) return undefined;
  const first = historySpan(db, site.id)?.first;
  return reports[name](db, first < site.created_at ? { ...site, created_at: first } : site, query);
}

/** What a route asked, as JSON: a report of a site or, without a site, the summary of all of them. null: no such report, or nothing found. */
export function answer(db, { site, name, query }) {
  const data = site ? runReport(db, site, name, query) : summary(db, query.days);
  return data == null ? null : JSON.stringify(data);
}

/**
 * For the routes: (site, name, query) => the report as JSON. `run` computes one (./runner.mjs). The same question asked by two
 * tabs is computed once, and an answer that took time is kept for ten times as long, a minute at most: a small site is always
 * fresh, and a big one is not computed again for each tab that is open. `slow`: from how many milliseconds on.
 */
export function keptReports(run, now = () => performance.now(), slow = 50) {
  const kept = new Map();
  return (site, name, query) => {
    const key = JSON.stringify([site, name, query]); // the whole site: a setting that changes shows at once
    const known = kept.get(key);
    if (known?.until > now()) return known.text;
    kept.delete(key);
    if (kept.size >= 50) kept.delete(kept.keys().next().value);
    const entry = { until: Infinity };
    const forget = () => kept.get(key) === entry && kept.delete(key);
    entry.text = run({ site, name, query }).then(({ text, ms }) => {
      if (ms < slow) forget();
      else entry.until = now() + Math.min(60_000, ms * 10);
      return text;
    }, (e) => {
      forget();
      throw e;
    });
    kept.set(key, entry);
    return entry.text;
  };
}
