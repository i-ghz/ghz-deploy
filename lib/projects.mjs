// The list of projects, the first page of the dashboard: what analytics knows (its sites) and what the server knows
// (lib/deploys.mjs), joined by domain. A project known to one side only is listed too. What is not known is null, never 0.
import { period } from './time.mjs';
import { historyTotals, trackedSince } from './history.mjs';
import { hasLog, ofSite } from './deploys.mjs';

/** Visitors of the last 7 days (the same number as the "7 days" of its report) and people online now, or nulls when nothing was measured. */
function audience(db, site) {
  const { from, to } = period({ period: '7d' }, site);
  const imported = historyTotals(db, site.id, from, to).visitors;
  if (trackedSince(db, site.id) == null) return { visitors: imported || null, online: null };
  return {
    visitors: db.get('SELECT COUNT(DISTINCT visitor) AS n FROM visits WHERE site = ? AND started_at >= ? AND started_at < ?', site.id, from, to).n + imported,
    online: db.get('SELECT COUNT(DISTINCT visitor) AS n FROM visits WHERE site = ? AND last_at > ?', site.id, Date.now() - 5 * 60_000).n,
  };
}

// An old state.json says nothing about now: the state is unknown. What happened before stays true.
const deployment = (p, stale) => ({
  project: p?.name ?? null,
  repo: p?.repo ?? null,
  status: stale ? null : p?.status ?? null,
  building: stale ? null : p?.building ?? null,
  serving: !!p?.current,
  last: p?.releases[0] ?? null,
  alert: p?.alert ?? null,
});

/** Which sections of the dashboard have something to show (public/ui/tabs/index.js). A section without data is left out. */
function sections(db, site, p, unread, { on, logs }) {
  const any = (table) => !!site && !!db.get(`SELECT 1 FROM ${table} WHERE site = ? LIMIT 1`, site.id);
  return {
    site: !!site,
    deploys: !!p || unread, // when the state cannot be read, nobody knows which projects are on the server: the section says so
    versions: !!p || unread || (on && any('past_deploys')),
    logs: hasLog(p),
    runtime: !!p && logs,
    variables: !!p && p.env.runtime.length + p.env.build.length > 0,
    visits: any('visits') || any('history'),
    speed: any('vitals'),
  };
}

// What needs someone comes first, then what moved last.
const urgency = (p) => (p.alert || p.paused || p.status === 'down' || p.last?.status === 'failed' ? 0 : p.building ? 1 : 2);
const order = (a, b) => urgency(a) - urgency(b) || (b.last?.at ?? 0) - (a.last?.at ?? 0);

/**
 * { deploys, at, stale, server, projects: [{ key, site, name, domain, has, visitors, online, paused, project, repo, status, building, serving, last, alert }] }
 * paused: why visits of the last hour were not counted (lib/collect/left-out.mjs), or null.
 * key: the project in the address of the dashboard (public/ui/address.js). site: its id in analytics, or null.
 * logs: may what the apps write be shown (lib/requests.mjs)?
 */
export function listProjects(db, deploys, left, logs = false) {
  const on = deploys.enabled();
  const { at, stale, server, projects } = on ? deploys.read() : { at: null, stale: false, server: null, projects: [] };
  const unread = on && at == null;
  const joined = new Set();
  const sites = db.all('SELECT * FROM sites ORDER BY created_at').map((site) => {
    const p = projects.find(ofSite(site));
    joined.add(p);
    // A site nobody named has its domain for a name: the project's name says more.
    const name = site.name === site.domain && p ? p.name : site.name;
    return { key: site.id, site: site.id, name, domain: p?.domain ?? site.domain, has: sections(db, site, p, unread, { on, logs }), ...audience(db, site), paused: left?.paused(site.id) ?? null, ...deployment(p, stale) };
  });
  const others = projects.filter((p) => !joined.has(p)).map((p) => ({ key: `@${p.name}`, site: null, name: p.name, domain: p.domain, has: sections(db, null, p, unread, { on, logs }), visitors: null, online: null, paused: null, ...deployment(p, stale) }));
  return { deploys: on, at, stale, server, projects: [...sites, ...others].sort(order) };
}
