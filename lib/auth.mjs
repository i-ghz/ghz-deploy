// Who may see what: the dashboard session (GitHub or one admin password). The code asked after the password is in
// second-factor.mjs.
import { createHmac, randomBytes, timingSafeEqual } from 'node:crypto';

/** Compare two secrets in constant time. */
export function same(a, b) {
  const x = Buffer.from(String(a)), y = Buffer.from(String(b));
  return x.length === y.length && timingSafeEqual(x, y);
}

/** Did the browser come over HTTPS? Told by the proxy in front; a false answer only concerns the browser that sent it. */
const overHttps = (req) =>
  !!req.socket.encrypted || String(req.headers['x-forwarded-proto'] || '').split(',')[0].trim() === 'https' || /"scheme":\s*"https"/.test(req.headers['cf-visitor'] || '');

export const secure = (req) => (overHttps(req) ? '; Secure' : '');

/**
 * Is a page of another host asking? The cookie is SameSite=Lax, which stops other sites, but not another host of the same domain
 * (shop.example.com against deploy.example.com). Each host the dashboard is served on accepts its own pages. Reading counts too:
 * a page cannot see the answer, but it can tell a 200 from a 404, so whether something exists.
 */
export function fromOtherHost(req) {
  const site = req.headers['sec-fetch-site']; // written by the browser, a page cannot change it
  if (site) return site !== 'same-origin' && site !== 'none';
  if (req.method === 'GET' || req.method === 'HEAD') return false;
  if (!req.headers.origin) return false; // not a browser
  try {
    return ![req.headers.host, req.headers['x-forwarded-host']].includes(new URL(req.headers.origin).host);
  } catch {
    return true;
  }
}

/** Every cookie of that name. Another host of the same domain can set one for the whole domain, and the browser may send it first. */
export const cookiesOf = (req, name) => String(req.headers.cookie || '').split(';').map((c) => c.trim()).filter((c) => c.startsWith(`${name}=`)).map((c) => c.slice(name.length + 1));

/**
 * The signed `ghza_session` cookie: who.expiry.signature. It has no Domain: each host has its own login.
 * `who` is "admin:<mark of the password>" or "github:<id>:<login>". It is checked again at each request: taking an account out
 * of GITHUB_USERS, or changing the password, ends the sessions it opened. Logging out ends that session on the server too: a
 * copy of its cookie is worth nothing. So does a week without use: a browser someone forgot does not stay open for a month.
 */
const DAY = 86_400_000;
const EVERYONE = 'everyone'; // the line of ended_sessions whose number changes each time every session is ended

export function sessions({ db, password, secret, github, days = 30, idleDays = 7 }) {
  const mac = (value) => createHmac('sha256', secret).update(value).digest('base64url');
  // The number is part of what is signed: a session of before it changed is not ours any more, whatever the clock said when it opened.
  const sign = (value) => `${value}.${mac(`${db.get('SELECT until FROM ended_sessions WHERE id = ?', EVERYONE)?.until ?? ''}${value}`)}`;
  const admin = password && secret ? `admin:${mac(`password ${password}`).slice(0, 16)}` : null;
  /** What a cookie says, if it is ours: { who, expiry, id }. */
  const read = (cookie) => {
    let token;
    try {
      token = decodeURIComponent(cookie);
    } catch {
      return null; // not one of ours
    }
    const value = token.slice(0, token.lastIndexOf('.'));
    if (!same(sign(value), token)) return null;
    const [who, expiry] = value.split('.');
    return { who, expiry: Number(expiry), id: mac(`ended ${value}`) };
  };
  const ours = (req) => (secret ? cookiesOf(req, 'ghza_session').map(read).filter(Boolean) : []);
  /** Does it still open the dashboard? Notes that it was used. */
  const opens = (s) => {
    const now = Date.now();
    if (!(s.expiry > now) || db.get('SELECT 1 FROM ended_sessions WHERE id = ?', s.id)) return false;
    const [kind, id, login] = s.who.split(':');
    if (!(kind === 'github' ? github?.allows({ id, login }) : admin && same(s.who, admin))) return false;
    const seen = db.get('SELECT at FROM seen_sessions WHERE id = ?', s.id)?.at ?? s.expiry - days * DAY; // never written: when it was opened
    if (now - seen > idleDays * DAY) return false;
    if (now - seen > 3_600_000) {
      db.run('DELETE FROM seen_sessions WHERE until < ?', now);
      db.run('INSERT INTO seen_sessions (id, at, until) VALUES (?, ?, ?) ON CONFLICT (id) DO UPDATE SET at = excluded.at', s.id, now, s.expiry);
    }
    return true;
  };
  const endAll = () => db.run('INSERT INTO ended_sessions (id, until) VALUES (?, ?) ON CONFLICT (id) DO UPDATE SET until = MAX(until + 1, excluded.until)', EVERYONE, Date.now());
  const cookie = (req, account, expiry = Date.now() + days * DAY) => {
    const who = account ? `github:${account.id}:${account.login}` : admin;
    // Two logins in the same millisecond are two sessions: one can end without the other.
    const token = sign(`${who}.${expiry}.${randomBytes(6).toString('base64url')}`);
    return `ghza_session=${encodeURIComponent(token)}; Path=/; HttpOnly; SameSite=Lax; Max-Age=${Math.ceil((expiry - Date.now()) / 1000)}${secure(req)}`;
  };
  return {
    password: !!(password && secret),
    github: !!(github?.enabled && secret),
    checkPassword: (given) => typeof given === 'string' && !!given && same(given, password),
    loggedIn: (req) => ours(req).some(opens),
    /** Whose session this is, to write down who asked for something: a GitHub login, or "admin" with the password. */
    who(req) {
      const [kind, , login] = ours(req).find(opens)?.who.split(':') ?? [];
      return kind === 'github' ? login : 'admin';
    },
    /** Log out: the cookie of this request no longer opens anything, wherever a copy of it is. */
    end(req) {
      db.run('DELETE FROM ended_sessions WHERE until < ? AND id <> ?', Date.now(), EVERYONE);
      for (const s of ours(req)) if (s.expiry > Date.now()) db.run('INSERT OR IGNORE INTO ended_sessions (id, until) VALUES (?, ?)', s.id, s.expiry);
    },
    /** Log out everywhere: every session opened until now ends, in every browser and for every account. */
    endAll,
    /** The same, then a new session for the browser that asks, as the same person and until the same day. A copy of its cookie of before is worth nothing. */
    renew(req) {
      const { who, expiry } = ours(req).find(opens), [kind, id, login] = who.split(':');
      endAll();
      return cookie(req, kind === 'github' ? { id, login } : undefined, expiry);
    },
    /** `account`: { id, login } of a GitHub account, or nothing for the password. */
    cookie,
    clearCookie: 'ghza_session=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0',
  };
}
