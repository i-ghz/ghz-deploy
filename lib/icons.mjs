// The icon of each site, the one a browser shows on its tab: asked to the site once a day and kept in the database, so the pages of
// the dashboard load nothing from elsewhere. A site without one has its first letter (public/ui/bricks/site-icon.js).
//
// What a site answers is not trusted. It is only asked over https, at a public address: a name that leads inside the server or its
// network gets no request. What comes back is kept if it is an image, and small, and it is served in a way that runs nothing.
import { get } from 'node:https';
import { lookup } from 'node:dns';
import { createHash } from 'node:crypto';
import { BlockList, isIP } from 'node:net';

const DAY = 86_400_000;
const PAGE = 1_000_000; // bytes read of a page, to find its icon
const LARGEST = 200_000; // bytes of an icon
const PATIENCE = 10_000; // for one site, everything included
const TOGETHER = 4; // sites asked at the same time
const NAMED = 100; // icons looked at in a page. A page of 1 MB can name 45,000 of them

/* Addresses that are not on the internet. */
const inside = new BlockList();
for (const [net, bits] of [['0.0.0.0', 8], ['10.0.0.0', 8], ['100.64.0.0', 10], ['127.0.0.0', 8], ['169.254.0.0', 16], ['172.16.0.0', 12], ['192.0.0.0', 24], ['192.0.2.0', 24], ['192.168.0.0', 16], ['198.18.0.0', 15], ['198.51.100.0', 24], ['203.0.113.0', 24], ['224.0.0.0', 3]]) inside.addSubnet(net, bits, 'ipv4');
for (const [net, bits] of [['2001::', 23], ['2001:db8::', 32], ['2002::', 16]]) inside.addSubnet(net, bits, 'ipv6'); // the last one can hold an IPv4 address
const outside = new BlockList();
outside.addSubnet('2000::', 3, 'ipv6');
export const isPublic = (address) => (isIP(address) === 4 ? !inside.check(address, 'ipv4') : isIP(address) === 6 && outside.check(address, 'ipv6') && !inside.check(address, 'ipv6'));

/** For https.get: the public addresses of a name, or an error. The connection goes to the very address that was looked at. */
export function publicLookup(host, options, done, find = lookup) {
  find(host, { ...options, all: true }, (e, all) => {
    const good = e ? [] : all.filter((x) => isPublic(x.address));
    if (!good.length) return done(e ?? new Error(`${host} is not a public address`));
    return options.all ? done(null, good) : done(null, good[0].address, good[0].family);
  });
}

/** May this address be asked? https, its usual port, a name with a dot. */
const askable = (url) => url.protocol === 'https:' && !url.port && !url.username && !url.password && url.hostname.includes('.') && !isIP(url.hostname) && !url.hostname.startsWith('[');

/**
 * One request, without following anything: { status, location, body }. More than `most` bytes: cut there, or refused with `whole`.
 * It always ends with the signal: a server that switches to another protocol (101) causes no event here, neither an answer nor an error.
 */
export function ask(url, { most, whole = false, signal, request = get, find = publicLookup }) {
  return new Promise((resolve, reject) => {
    signal?.addEventListener('abort', () => reject(signal.reason), { once: true });
    const req = request(url, { signal, lookup: find, agent: false, headers: { 'User-Agent': 'Mozilla/5.0 (compatible; GHZ-Deploy; icon of the site)', Accept: '*/*' } }, (res) => {
      const body = Buffer.alloc(most); // written as it comes: a list of parts of one byte takes 500 times their size
      let size = 0;
      const end = () => resolve({ status: res.statusCode, location: res.headers.location, body: body.subarray(0, Math.min(size, most)) });
      res.on('error', reject).on('end', end).on('data', (part) => {
        if (size < most) part.copy(body, size);
        size += part.length;
        if (size <= most) return;
        whole ? reject(new Error('too large')) : end();
        res.destroy();
      });
    });
    req.on('error', reject);
  });
}

const bare = (host) => host.toLowerCase().replace(/^www\./, '');
/** Is this host the site, or a part of it? An old domain that sends everyone to another site has no icon of its own. */
const sameSite = (host, domain) => bare(host) === bare(domain) || host.endsWith(`.${bare(domain)}`);

const unescaped = (s) => s.replace(/&(?:amp|#38|#x26);/gi, '&');
/** The icons that a page names, the best first: a drawing, then an image a little larger than what is shown, then the one for phones. */
export function iconsOf(html, page) {
  const found = [];
  for (const [tag] of html.matchAll(/<link\s[^<>]{1,50000}>/gi)) {
    const of = {};
    for (const [, name, a, b, c] of tag.matchAll(/([a-z-]{1,20})=(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))/gi)) of[name.toLowerCase()] ??= a ?? b ?? c;
    const rel = (of.rel ?? '').toLowerCase().split(/\s+/), phone = rel.includes('apple-touch-icon');
    if (!of.href || !(phone || rel.includes('icon'))) continue;
    const size = Number(/^(\d+)x/i.exec(of.sizes ?? '')?.[1] ?? 0);
    const drawing = of.type === 'image/svg+xml' || /\.svg(?:$|[?#])/i.test(of.href);
    const rank = drawing ? 0 : phone ? 3 : size >= 48 ? 1 + size / 10_000 : 2;
    if (found.push({ href: of.href, rank: rank + (of.media ? 10 : 0) }) === NAMED) break;
  }
  return found.sort((a, b) => a.rank - b.rank).flatMap((x) => URL.parse(unescaped(x.href.trim()), page) ?? []); // null: not an address
}

/** The type of an image, read in its first bytes: what the site says of it is not believed. null: not an image that browsers show. */
export function imageType(body) {
  const starts = (...bytes) => bytes.every((b, i) => body[i] === b);
  if (starts(0x89, 0x50, 0x4e, 0x47)) return 'image/png';
  if (starts(0, 0, 1, 0)) return 'image/x-icon';
  if (starts(0xff, 0xd8, 0xff)) return 'image/jpeg';
  if (starts(0x47, 0x49, 0x46, 0x38)) return 'image/gif';
  if (starts(0x52, 0x49, 0x46, 0x46) && body.subarray(8, 12).toString('latin1') === 'WEBP') return 'image/webp';
  let text = body.toString('utf8').replace(/^\uFEFF/, '').trimStart();
  for (let i = 0; i < 20 && /^<[?!]/.test(text); i += 1) { // what can come before the drawing: <?xml ?>, comments, <!DOCTYPE>
    const close = text.startsWith('<!--') ? '-->' : '>', at = text.indexOf(close);
    if (at < 0) return null;
    text = text.slice(at + close.length).trimStart();
  }
  return /^<svg[\s>]/i.test(text) ? 'image/svg+xml' : null;
}

/** An icon written in the page itself: data:image/svg+xml,... */
function written(url) {
  const [, base64, data] = /^data:[^,]{0,200}?(;base64)?,(.*)$/is.exec(url.href.slice(0, LARGEST * 2)) ?? [];
  if (data == null) return null;
  try {
    return base64 ? Buffer.from(decodeURIComponent(data), 'base64') : Buffer.from(decodeURIComponent(data));
  } catch {
    return null;
  }
}

/** The icon of a site: { type, body }, or null when it has none. An error: the site could not be asked. `request` makes one request: ask(). */
export async function findIcon(domain, request = ask) {
  const signal = AbortSignal.timeout(PATIENCE);
  /** Follows the redirections. null when they leave for an address that may not be asked. */
  const follow = async (url, options) => {
    for (let i = 0; i < 5; i += 1) {
      if (!askable(url)) return null;
      const answer = await request(url, { ...options, signal });
      if (!(answer.status >= 300 && answer.status < 400 && answer.location)) return { ...answer, url };
      url = new URL(answer.location, url);
    }
    return null;
  };
  const page = await follow(new URL(`https://${domain}/`), { most: PAGE });
  if (page?.status >= 500) throw new Error(`the site answers ${page.status}`);
  if (!page || !sameSite(page.url.hostname, domain)) return null;
  const named = page.status === 200 ? iconsOf(page.body.toString('utf8'), page.url).slice(0, 4) : [];
  for (const url of [...named, new URL('/favicon.ico', page.url)]) {
    const body = url.protocol === 'data:' ? written(url) : await follow(url, { most: LARGEST, whole: true }).then((a) => (a?.status === 200 ? a.body : null), (e) => {
      if (signal.aborted) throw e;
      return null; // this one does not come: the next one
    });
    const type = body?.length && body.length <= LARGEST ? imageType(body) : null;
    if (type) return { type, body };
  }
  return null;
}

/** Writes down what a site has: { type, body }, or null for none. The same icon always has the same mark. */
export function keepIcon(db, domain, icon, at = Date.now()) {
  const mark = icon && createHash('sha256').update(icon.type).update(icon.body).digest('hex').slice(0, 24);
  db.run('INSERT INTO icons (domain, at, mark, type, body) VALUES (?, ?, ?, ?, ?) ON CONFLICT (domain) DO UPDATE SET at = excluded.at, mark = excluded.mark, type = excluded.type, body = excluded.body',
    domain, at, mark, icon?.type ?? null, icon?.body ?? null);
}

/**
 * The icons that are kept, by domain. `find` asks a site for its own, and without it nothing is ever asked (the tests).
 * mark(domain) answers at once: the name of the icon, or null. When it was not looked at for a day, it is asked again behind.
 */
export function siteIcons(db, find = null) {
  const waiting = new Set(), asked = new Map(); // domain -> when it was last asked, in this process: a site that does not answer waits too
  let busy = 0, stopped = false;
  const look = async (domain) => {
    const icon = await find(domain);
    if (stopped) return;
    keepIcon(db, domain, icon);
    db.run('DELETE FROM icons WHERE at < ?', Date.now() - 30 * DAY); // of the sites that are gone
  };
  const next = () => {
    while (busy < TOGETHER && waiting.size && !stopped) {
      const [domain] = waiting;
      waiting.delete(domain), (busy += 1);
      look(domain).catch(() => {}).finally(() => ((busy -= 1), next())); // what was known stays
    }
  };
  return {
    mark(domain) {
      if (!domain) return null;
      const known = db.get('SELECT at, mark FROM icons WHERE domain = ?', domain), now = Date.now();
      if (find && !(known && now - known.at < DAY) && !(now - asked.get(domain) < DAY / 24)) {
        if (asked.size >= 10_000) asked.clear();
        asked.set(domain, now), waiting.add(domain), next();
      }
      return known?.mark ?? null;
    },
    read: (mark) => db.get('SELECT type, body FROM icons WHERE mark = ? LIMIT 1', mark) ?? null,
    stop: () => (stopped = true),
  };
}
