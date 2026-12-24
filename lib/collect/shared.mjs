// Pieces every kind of hit uses: cleaning input, visitor and visit ids, events.
import { createHash, randomBytes } from 'node:crypto';
import { sourceFromUserAgent, sourceKey } from '../sources.mjs';

export const VISIT_GAP = 30 * 60_000;
export const MAX_READ_MS = 15 * 60_000;
const ID = /^[a-zA-Z0-9_-]{8,64}$/;

// What arrives is JSON written by anyone: a list or an object where text or a number should be counts as nothing.
export const idOf = (v) => (typeof v === 'string' && ID.test(v) ? v : '');
export const number = (v) => (typeof v === 'number' || (typeof v === 'string' && v.trim()) ? Number(v) : NaN); // Number('') is 0
export const text = (v, n = 200) => (typeof v === 'string' ? v.replace(/[\u0000-\u001f]/g, ' ').trim().slice(0, n) : '');
// Emails go first: once the "@" is out nobody can tell one, and jane@example.com would be kept as janeexample.com. "spring@2026" is not
// one. Also written as in an address (%40, %2540). Word by word: the cost of a long text is the one of reading it.
const EMAIL = /[^](?:[@\uff20\ufe6b]|%(?:25)*40)[^]*\.[a-z]{2}/i;
/** A short word of a campaign: lowercase, without an email. */
export const tag = (v, n = 80) => text(v, 400).replace(/[^\s/?&=:;,<>()"]+/g, (word) => (EMAIL.test(word) ? 'email' : word)).toLowerCase().replace(/[^a-z0-9._ /-]/g, '').slice(0, n);

/** The host of an address, or "" when it has none. */
export function hostOf(address) {
  try {
    return new URL(address).hostname;
  } catch {
    return ''; // a path, or "null": a page without an address
  }
}

export function cleanPath(p) {
  let path = text(p, 400).split(/[?#]/)[0] || '/';
  try {
    path = decodeURI(path);
  } catch {}
  if (path.length > 1) path = path.replace(/\/+$/, '');
  return path.slice(0, 300) || '/';
}

const KEPT = /^(utm_(source|medium|campaign|content|term)|ref|via|v)$/;
/** Where a link goes, without what its address can say about a person (a token, an email, a login). What tells campaigns and
 * videos apart stays. "" when it is not a link. The tracker does it too, but an old one can stay in a browser cache. */
export function cleanHref(h) {
  const [address, ...query] = text(h, 2000).split('#')[0].split('?');
  if (!/^(\/|https?:\/\/|mailto:|tel:)/i.test(address)) return '';
  const kept = [...new URLSearchParams(query.join('?'))].filter(([k]) => KEPT.test(k)).map(([k, v]) => `${k}=${encodeURIComponent(v)}`);
  return (address.replace(/^(https?:\/\/)[^/]*@/i, '$1') + (kept.length ? '?' + kept.join('&') : '')).slice(0, 300);
}

/** The salt of the day (UTC). Yesterday's salt is deleted, so a visitor without consent cannot be followed across days. */
export function salt(db, now) {
  const day = new Date(now).toISOString().slice(0, 10);
  const row = db.get('SELECT value FROM salts WHERE day = ?', day);
  if (row) return row.value;
  const value = randomBytes(24).toString('hex');
  db.run('INSERT OR IGNORE INTO salts (day, value) VALUES (?, ?)', day, value);
  db.run('DELETE FROM salts WHERE day < ?', day);
  return db.get('SELECT value FROM salts WHERE day = ?', day).value;
}

export const hash = (s) => createHash('sha256').update(s).digest('hex').slice(0, 30);

/** Visit id: the visitor's visit if it was active in the last 30 minutes, else a new one. */
export function visitOf(db, site, visitor, now) {
  const last = db.get('SELECT id FROM visits WHERE site = ? AND visitor = ? AND last_at > ? ORDER BY last_at DESC LIMIT 1', site, visitor, now - VISIT_GAP);
  return last?.id ?? 'x' + hash(`${visitor}|${now}|${Math.random()}`);
}

/** Where a visit comes from. The tracker works it out; the server only checks and cleans it. */
export function attribution(a, ua) {
  const o = a && typeof a === 'object' ? a : {};
  const source = tag(o.source) || 'direct';
  return {
    source: sourceKey(source === 'direct' ? sourceFromUserAgent(ua) || source : source),
    medium: tag(o.medium) || null,
    campaign: tag(o.campaign, 120) || null,
    referrer: tag(o.referrer, 120) || null,
  };
}

export function insertEvent(db, site, ts, visitor, visit, kind, path, ref, txt = null, data = null) {
  const d = data && typeof data === 'object' ? JSON.stringify(data).slice(0, 800) : null;
  db.run('INSERT INTO events (site, ts, visitor, visit, kind, path, ref, text, data) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)', site, ts, visitor, visit, kind, path, ref, txt, d);
  db.run('UPDATE visits SET last_at = ? WHERE site = ? AND id = ?', ts, site, visit);
}
