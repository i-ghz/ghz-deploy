// Receiving what browsers send to POST /e: checks the site and the page, finds the visitor and the visit,
// then hands the hit to its kind (./kinds.mjs).
import { readConfig } from '../config.mjs';
import { text, cleanPath, hostOf, idOf, hash, salt, visitOf } from './shared.mjs';
import { kinds } from './kinds.mjs';

export { isBot } from './request.mjs';
export { text } from './shared.mjs';

// A page opened on the computer of the person who writes the site. The tracker sends its hits only when its tag has data-local.
const LOCAL = /^(localhost|127(\.\d+){3}|0\.0\.0\.0|\[::1\]|[a-z0-9.-]+\.local)$/;
const isOf = (site, hostname) => {
  const [host, domain] = [hostname, site.domain].map((h) => h.toLowerCase().replace(/^www\./, ''));
  return host === domain || host.endsWith('.' + domain) || LOCAL.test(host);
};

/**
 * One hit from the tracker. `why` says why it was not counted (./left-out.mjs). Returns the ids when the server had to derive them (no consent), so the page can keep
 * them in memory for the rest of its life.
 */
export function collect(db, body, req) {
  const now = Date.now();
  const site = db.get('SELECT * FROM sites WHERE id = ?', text(body.s, 64));
  if (!site) return { status: 404 };
  let url;
  try {
    url = new URL(text(body.u, 1000));
  } catch {
    return { status: 400 };
  }
  // `u` is written by the page, Origin by the browser: a page of another site cannot make its visitors send hits for this one.
  if (!isOf(site, url.hostname) || (req.headers.origin && !isOf(site, hostOf(req.headers.origin)))) return { status: 403, why: 'origin' };
  const path = cleanPath(url.pathname);
  const config = readConfig(site);
  if (config.exclude.some((p) => path.startsWith(p.replace(/\*$/, '')))) return { status: 204, why: 'excluded' };

  const ua = String(req.headers['user-agent'] || '');
  const kind = text(body.k, 20);
  const daily = () => 'h' + hash(`${salt(db, now)}|${site.id}|${req.ip}|${ua}`);
  let visitor = idOf(body.v);
  let derived = false;
  if (!visitor) {
    visitor = daily();
    derived = true;
  }
  let visit = idOf(body.x);
  if (!visit) visit = visitOf(db, site.id, visitor, now);

  const handle = Object.hasOwn(kinds, kind) ? kinds[kind] : null;
  if (handle) db.tx(() => handle({ db, site, visitor, visit, path, body, req, ua, now, daily }));
  return derived ? { status: 200, json: { v: visitor, x: visit } } : { status: 204 };
}
