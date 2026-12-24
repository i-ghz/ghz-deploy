// What each kind of hit from the tracker does. The tracker sends { k: '<kind>', ... }; collect() calls kinds[k].
// To track something new: send a new `k` from public/t.js and add a function here. Each one gets
// c = { db, site, visitor, visit, path, body, req, ua, now, daily } and runs inside a transaction. daily() is the id of the
// day, the one a browser without consent has.
import { channelOf } from '../sources.mjs';
import { text, number, cleanHref, MAX_READ_MS, attribution, insertEvent } from './shared.mjs';
import { device, geo } from './request.mjs';

export const kinds = {
  view,
  read,
  click(c) {
    const href = cleanHref(c.body.h);
    if (href) insertEvent(c.db, c.site.id, c.now, c.visitor, c.visit, 'click', c.path, href, text(c.body.t, 100));
  },
  goal(c) {
    const name = text(c.body.n, 64);
    if (name) insertEvent(c.db, c.site.id, c.now, c.visitor, c.visit, 'goal', c.path, name, null, c.body.d);
  },
  vitals,
  accept,
};

/** Consent given during a visit: the browser now has an id of its own, and its visit goes on under it, so it still counts as
 * one visitor. Only a visit that has the id of the day of this address and browser can change hands. The pages seen before keep
 * that id: someone else may have seen them. */
function accept(c) {
  if (c.visitor === c.daily()) return;
  c.db.run('UPDATE visits SET visitor = ? WHERE site = ? AND id = ? AND visitor = ?', c.visitor, c.site.id, c.visit, c.daily());
}

/** A page view: the visit, with where it came from and with what, then the view event. */
function view({ db, site, visitor, visit, path, body, req, ua, now }) {
  const open = db.get('SELECT 1 FROM visits WHERE site = ? AND id = ?', site.id, visit);
  if (!open) {
    const from = attribution(body.a, ua), where = geo(req.headers), what = device(ua, number(body.w) || 0);
    db.run(
      `INSERT INTO visits (site, id, visitor, started_at, last_at, pages, entry, exit, source, channel, medium, campaign, referrer, country, region, city, device, browser, os)
       VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
      site.id, visit, visitor, now, now, path, path, from.source, channelOf(from.source, from.medium ?? ''), from.medium, from.campaign, from.referrer,
      where.country, where.region, where.city, what.device, what.browser, what.os,
    );
  } else db.run('UPDATE visits SET pages = pages + 1, exit = ?, last_at = ? WHERE site = ? AND id = ?', path, now, site.id, visit);
  db.run('INSERT INTO events (site, ts, visitor, visit, kind, path, ref) VALUES (?, ?, ?, ?, ?, ?, ?)', site.id, now, visitor, visit, 'view', path, null);
}

/** Time visible on the page and the furthest point reached, credited to the last view of that page in the visit. */
function read({ db, site: { id: site }, visit, path, body, now }) {
  const ms = Math.max(0, Math.min(MAX_READ_MS, Math.round(number(body.ms) || 0)));
  const depth = Math.max(0, Math.min(100, Math.round(number(body.dp) || 0)));
  // The index is named: left alone, SQLite reads the whole site backwards when the visit has no such page. Among the last 500 events
  // of the visit: one that someone makes endless must not cost more at each hit.
  const ev = db.get("SELECT id FROM (SELECT id, kind, path FROM events INDEXED BY events_visit WHERE site = ? AND visit = ? ORDER BY id DESC LIMIT 500) WHERE kind = 'view' AND path = ? ORDER BY id DESC LIMIT 1", site, visit, path);
  if (!ev) return;
  db.run('UPDATE events SET ms = COALESCE(ms, 0) + ?, depth = MAX(COALESCE(depth, 0), ?) WHERE id = ?', ms, depth, ev.id);
  db.run('UPDATE visits SET duration = duration + ?, last_at = ? WHERE site = ? AND id = ?', ms, now, site, visit);
}

function vitals({ db, site: { id: site }, path, body, ua, now }) {
  const v = body.vt && typeof body.vt === 'object' ? body.vt : {};
  const num = (x, max) => (number(x) >= 0 && number(x) <= max ? number(x) : null);
  const row = [num(v.lcp, 120000), num(v.inp, 60000), num(v.cls, 50), num(v.fcp, 120000), num(v.ttfb, 120000)];
  if (row.every((x) => x === null)) return;
  db.run('INSERT INTO vitals (site, ts, path, device, lcp, inp, cls, fcp, ttfb) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)', site, now, path, device(ua, number(body.w) || 0).device, ...row);
}
