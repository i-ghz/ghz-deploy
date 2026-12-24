// Public: the script sites load (GET /t.js) and the collector it sends to (POST /e).
import { route, rateLimiter, tagOf, unlessSame } from '../lib/http.mjs';
import { collect, isBot, text } from '../lib/collect/index.mjs';

// Hits a minute. One address: far more than a visitor sends. One site, and all of them together: what a small server takes with
// ease. Someone who has many addresses can use up the share of one site, not that of the others.
export const HITS = { address: 600, site: 6000, server: 20_000 };

const CORS = { 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Methods': 'POST, OPTIONS', 'Access-Control-Allow-Headers': 'Content-Type', 'Access-Control-Max-Age': '86400' };

export default ({ db, file, limited, roomLeft, left, hits }) => {
  const over = (key, most) => limited(key, most, 60_000);
  const shared = rateLimiter(); // apart: a flood of new addresses pushes the oldest counts out of the other one
  /** Why this hit is not counted, or null. */
  const refused = (req, site) => {
    if (isBot(String(req.headers['user-agent'] || ''))) return 'bot';
    if (over(`e:${req.network}`, hits.address)) return 'address';
    if (!roomLeft()) return 'disk';
    if (shared(site, hits.site, 60_000)) return 'site';
    return shared('all', hits.server, 60_000) ? 'server' : null;
  };
  return [
    // Asked again after an hour: a visitor who has this version already gets a 304.
    route('GET', '/t.js', (c) => {
      const js = file('t.js');
      return unlessSame(c, js, tagOf(js), { 'Content-Type': 'text/javascript; charset=utf-8', 'Cache-Control': 'public, max-age=3600', 'Access-Control-Allow-Origin': '*' });
    }),

    route('*', '/e', async ({ req, method, send, json }) => {
      if (method === 'OPTIONS') return send(204, null, CORS);
      if (method !== 'POST') return send(405, null, CORS);
      const body = await json(8_000);
      if (!body || typeof body !== 'object') return send(400, null, CORS);
      const site = text(body.s, 64);
      if (!db.get('SELECT 1 FROM sites WHERE id = ?', site)) return send(404, null, CORS);
      const why = refused(req, site);
      const out = why ? { status: 204, why } : collect(db, body, req);
      if (out.why) left.add(site, out.why);
      return send(out.status, out.json, CORS);
    }),
  ];
};
