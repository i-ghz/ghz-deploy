// Dashboard (logged in): list, add, change and delete the sites whose visits are measured.
import { randomBytes } from 'node:crypto';
import { route } from '../lib/http.mjs';
import { text } from '../lib/collect/index.mjs';
import { cleanConfig, readConfig } from '../lib/config.mjs';
import { KEEP } from '../lib/keep.mjs';
import { W } from '../lib/words.mjs';

/** What the dashboard sees of a site. */
const publicSite = (s) => ({ id: s.id, name: s.name, domain: s.domain, timezone: s.timezone, config: readConfig(s), created_at: s.created_at });
const byId = (db, id) => db.get('SELECT * FROM sites WHERE id = ?', id);
// Everything stored for a site, deleted with it.
const TABLES = ['events', 'visits', 'vitals', 'history', 'past_deploys', 'left_out'];

export function validTz(tz) {
  try {
    return typeof tz === 'string' && !!new Intl.DateTimeFormat('en', { timeZone: tz });
  } catch {
    return false;
  }
}

export default ({ db, admin, withSite, left }) => {
  /** The same for its Settings: how many days its visits are kept, and the hits of the last 7 days that were not counted. */
  const whole = (id) => {
    const s = byId(db, id);
    return { ...publicSite(s), keepDays: s.keep_days, leftOut: left.of(id) };
  };
  return [
    route('GET', '/api/sites', admin(({ send }) => {
      const now = Date.now();
      return send(200, db.all('SELECT * FROM sites ORDER BY created_at').map((s) => ({
        ...publicSite(s),
        online: db.get('SELECT COUNT(DISTINCT visitor) AS n FROM visits WHERE site = ? AND last_at > ?', s.id, now - 5 * 60_000).n,
      })));
    })),

    route('POST', '/api/sites', admin(async ({ send, json }) => {
      const b = (await json()) ?? {};
      const domain = text(b.domain, 200).toLowerCase().replace(/^https?:\/\//, '').replace(/^www\./, '').replace(/[/?#].*$/, '');
      if (!/^[a-z0-9.-]+\.[a-z]{2,}$/.test(domain)) return send(400, { error: W.badDomain });
      const id = randomBytes(6).toString('hex');
      db.run('INSERT INTO sites (id, name, domain, timezone, config, created_at) VALUES (?, ?, ?, ?, ?, ?)',
        id, text(b.name, 80) || domain, domain, validTz(b.timezone) ? b.timezone : 'UTC', JSON.stringify(cleanConfig(b.config ?? {})), Date.now());
      return send(200, whole(id));
    })),

    route('GET', '/api/sites/:id', admin(withSite(({ site, send }) => send(200, whole(site.id))))),

    route('PATCH', '/api/sites/:id', admin(withSite(async ({ site, send, json }) => {
      const b = (await json()) ?? {};
      const keep = b.keepDays ?? site.keep_days;
      if (!KEEP.includes(keep)) return send(400, { error: `keepDays: ${KEEP.join(', ')}` });
      db.run('UPDATE sites SET name = ?, timezone = ?, config = ?, keep_days = ? WHERE id = ?',
        text(b.name, 80) || site.name,
        validTz(b.timezone) ? b.timezone : site.timezone,
        b.config ? JSON.stringify(cleanConfig(b.config)) : site.config,
        keep,
        site.id);
      return send(200, whole(site.id));
    }))),

    route('DELETE', '/api/sites/:id', admin(withSite(({ site, send }) => {
      db.tx(() => {
        for (const t of TABLES) db.run(`DELETE FROM ${t} WHERE site = ?`, site.id);
        db.run('DELETE FROM sites WHERE id = ?', site.id);
      });
      return send(200, { ok: true });
    }))),
  ];
};
