// HTTP plumbing shared by every route: answers, request bodies, a tiny router, a rate limiter.
import { createHash } from 'node:crypto';

/** For an answer that is JSON already: send(200, text, JSON_TYPE). */
export const JSON_TYPE = { 'Content-Type': 'application/json; charset=utf-8' };

/** Send JSON, text, a buffer, or nothing. */
export function send(res, status, payload, headers = {}) {
  headers = { 'X-Content-Type-Options': 'nosniff', ...headers };
  if (payload === undefined || payload === null) {
    res.writeHead(status, headers);
    return res.end();
  }
  const raw = Buffer.isBuffer(payload) || typeof payload === 'string';
  res.writeHead(status, { 'Content-Type': raw ? 'text/plain; charset=utf-8' : 'application/json; charset=utf-8', 'Cache-Control': 'no-store', ...headers });
  res.end(raw ? payload : JSON.stringify(payload));
}

/** A short name for this exact text, for an ETag. */
export const tagOf = (text) => `"${createHash('sha256').update(text).digest('hex').slice(0, 16)}"`;

/** Send `body`, or only a 304 when the browser already has the one with this tag. A proxy that compresses changes the tag: W/"a", or "a-gzip" with Caddy. */
export function unlessSame({ req, send }, body, tag, headers = {}) {
  const same = req.headers['if-none-match']?.replace(/^W\//, '').replace(/-(gzip|zstd|br)"$/, '"') === tag;
  return send(same ? 304 : 200, same ? null : body, { ETag: tag, ...headers });
}

/** The request body as JSON (null when it is not JSON). Throws a 413 past `max` bytes. */
export async function readJson(req, max = 64_000) {
  let size = 0;
  const chunks = [];
  for await (const c of req) {
    size += c.length;
    if (size > max) throw Object.assign(new Error('too large'), { status: 413 });
    chunks.push(c);
  }
  try {
    return JSON.parse(Buffer.concat(chunks).toString('utf8') || '{}');
  } catch {
    return null;
  }
}

/** The token of an `Authorization: Bearer <token>` header. */
export const bearer = (req) => String(req.headers.authorization || '').replace(/^Bearer\s+/i, '');

/**
 * A route: `method` ('GET', 'POST'..., or '*'), a path where `:name` matches one segment (or '*' for any path), and `handle(ctx)`.
 * The router gives each handler ctx = { req, res, url, path, method, params, query, send(status, payload, headers), json(max) }.
 */
export function route(method, pattern, handle) {
  if (pattern === '*') return { method, match: () => ({}), handle }; // any path: put it last
  const names = [];
  const re = new RegExp('^' + pattern.replace(/[.+?^${}()|[\]\\]/g, '\\$&').replace(/\/:(\w+)/g, (_, n) => (names.push(n), '/([^/]+)')) + '$');
  const decode = (v) => {
    try {
      return decodeURIComponent(v);
    } catch {
      return v;
    }
  };
  return { method, match: (path) => re.exec(path)?.slice(1).reduce((p, v, i) => ({ ...p, [names[i]]: decode(v) }), {}) ?? null, handle };
}

/** Pick the first route that matches the method and path. Returns false when none does. */
export function router(routes) {
  return async (req, res) => {
    const url = URL.parse(req.url, 'http://x');
    if (!url) return send(res, 400, null), true; // "//": not an address
    for (const r of routes) {
      // HEAD is a GET without the body (Node leaves it out by itself): what uptime monitors send.
      if (r.method !== '*' && r.method !== (req.method === 'HEAD' ? 'GET' : req.method)) continue;
      const params = r.match(url.pathname);
      if (!params) continue;
      await r.handle({
        req, res, url, params,
        path: url.pathname,
        method: req.method,
        query: Object.fromEntries(url.searchParams),
        send: (status, payload, headers) => send(res, status, payload, headers),
        json: (max) => readJson(req, max),
      });
      return true;
    }
    return false;
  };
}

/**
 * Allow `max` hits per key in a window; old keys are dropped every minute, and the oldest one when there are too many. Measured
 * with performance.now(), that never goes back: with a clock put right by an hour, everything would be refused for an hour.
 */
export function rateLimiter(most = 50_000) {
  const hits = new Map();
  setInterval(() => {
    const now = performance.now();
    for (const [k, h] of hits) if (now - h.at > 600_000) hits.delete(k);
  }, 60_000).unref();
  return (key, max, windowMs) => {
    const now = performance.now();
    const h = hits.get(key);
    if (!h || now - h.at > windowMs) {
      hits.delete(key); // set again below, as the newest
      if (hits.size >= most) hits.delete(hits.keys().next().value);
      hits.set(key, { at: now, n: 1 });
      return false;
    }
    return ++h.n > max;
  };
}
