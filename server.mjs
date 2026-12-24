#!/usr/bin/env node
// The server: Git deployments and web analytics in one dashboard. No dependencies: Node 22.13+ (node:http, node:sqlite).
//
//   ADMIN_PASSWORD=... SESSION_SECRET=... node server.mjs
//
// GITHUB_CLIENT_ID, GITHUB_CLIENT_SECRET and GITHUB_USERS replace the password by GitHub, or come next to it.
// Every setting is in docs/dashboard.md: PORT (8787), HOST (127.0.0.1), DATABASE (data/analytics.db), TRUST_PROXY (none),
// SUMMARY_TOKEN (GET /api/summary), DEPLOYS_DIR and REQUESTS_DIR (docs/deploys.md). The name, the colors and the sections are in
// customize.json (lib/customize.mjs).
//
// The routes live in routes/, one file per area. Each file exports (app) => [route, ...]; the order below is the
// order they are tried in.
import { createServer } from 'node:http';
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { bytesUsed, openDb, roomLeft } from './lib/db.mjs';
import { send, router, rateLimiter } from './lib/http.mjs';
import { sessions, fromOtherHost } from './lib/auth.mjs';
import { github as githubLogin } from './lib/github.mjs';
import { secondFactor } from './lib/second-factor.mjs';
import { deploys } from './lib/deploys.mjs';
import { requests } from './lib/requests.mjs';
import { addressReader, network } from './lib/proxy.mjs';
import { keptReports } from './lib/reports/index.mjs';
import { inline, inThread } from './lib/reports/runner.mjs';
import { leftOut } from './lib/collect/left-out.mjs';
import { keepClean } from './lib/keep.mjs';
import { findIcon, siteIcons } from './lib/icons.mjs';
import { CUSTOMIZE_FILE, readCustomize } from './lib/customize.mjs';
import tracker, { HITS } from './routes/tracker.mjs';
import summary from './routes/summary.mjs';
import session from './routes/session.mjs';
import projects from './routes/projects.mjs';
import sites from './routes/sites.mjs';
import deploysRoutes from './routes/deploys.mjs';
import requestsRoutes from './routes/requests.mjs';
import reports from './routes/reports.mjs';
import dashboard from './routes/dashboard.mjs';

const ROOT = dirname(fileURLToPath(import.meta.url));
const env = process.env;

export function createApp({
  database = env.DATABASE ?? join(ROOT, 'data/analytics.db'),
  password = env.ADMIN_PASSWORD ?? '',
  secret = env.SESSION_SECRET ?? '',
  github = { clientId: env.GITHUB_CLIENT_ID, clientSecret: env.GITHUB_CLIENT_SECRET, users: env.GITHUB_USERS },
  summaryToken = env.SUMMARY_TOKEN || '',
  trustProxy = env.TRUST_PROXY || 'none',
  theme = '', // wins over the one of customize.json
  customizeFile = CUSTOMIZE_FILE,
  deploysDir = env.DEPLOYS_DIR ?? '',
  requestsDir = env.REQUESTS_DIR ?? '',
  hits = HITS,
  icons: find = null, // how a site is asked for its icon. Without it no site is
} = {}) {
  const db = openDb(database);
  const run = database === ':memory:' ? inline(db) : inThread(database);
  const left = leftOut(db), stopCleaning = keepClean(db), icons = siteIcons(db, find);
  const { settings, problems } = readCustomize(customizeFile);
  for (const problem of problems) console.warn(`[customize] ${problem}`);
  const files = new Map();
  const file = (name) => {
    if (!files.has(name) || env.NODE_ENV === 'development') files.set(name, readFileSync(join(ROOT, 'public', name)));
    return files.get(name);
  };
  const accounts = githubLogin(github);
  if (accounts.missing.length) console.warn(`[auth] GitHub sign-in is off, still to set: ${accounts.missing.join(', ')}`);
  const auth = sessions({ db, password, secret, github: accounts });
  if (!auth.password && !auth.github) console.warn('[auth] nobody can log in: set SESSION_SECRET, and ADMIN_PASSWORD or the three GITHUB_ settings');
  const factor = secondFactor({ db, password, secret });
  if (auth.password && factor.state().readable === false) console.error('[auth] SESSION_SECRET is not the one the second factor was made with: no code can be checked, so nobody can log in with the password. Put it back, or run: node scripts/second-factor.mjs off');
  const addressOf = addressReader(trustProxy);
  const ownPages = (handle) => (c) => (fromOtherHost(c.req) ? c.send(403, { error: 'asked by a page of another host' }) : handle(c));

  const deployments = deploys(deploysDir);

  // What every route file receives.
  const app = {
    db, root: ROOT, file, theme, summaryToken,
    customize: { ...settings, folder: customizeFile && dirname(customizeFile) },
    session: auth,
    factor,
    github: accounts,
    deploys: deployments,
    requests: requests(requestsDir, deployments),
    limited: rateLimiter(),
    report: database === ':memory:' ? keptReports(run, undefined, Infinity) : keptReports(run), // in memory: a test, that reads what it has just written
    roomLeft: roomLeft(database, { most: (Number(env.DATABASE_MAX_GB) || 10) * 1024 ** 3, size: () => bytesUsed(db) }),
    left,
    hits,
    icons,
    // Only for the logged-in dashboard, asked by its own pages. Looked at again once the body is there: a request held open does
    // not outlive "log out everywhere".
    admin: (handle) => ownPages((c) => {
      const inside = () => {
        if (!auth.loggedIn(c.req)) throw Object.assign(new Error('unauthorized'), { status: 401 });
      };
      inside();
      return handle({ ...c, json: async (max) => {
        const body = await c.json(max);
        inside();
        return body;
      } });
    }),
    ownPages,
    // Loads the site named by :id, or answers 404.
    withSite: (handle) => (c) => {
      const site = /^[a-f0-9]{12}$/.test(c.params.id) ? db.get('SELECT * FROM sites WHERE id = ?', c.params.id) : null;
      return site ? handle({ ...c, site }) : c.send(404, { error: 'site not found' });
    },
  };
  const handle = router([tracker, summary, session, projects, sites, deploysRoutes, requestsRoutes, reports, dashboard].flatMap((area) => area(app)));

  const noted = rateLimiter();
  const server = createServer((req, res) => {
    req.ip = addressOf(req); // the visitor's address
    req.network = network(req.ip); // what the limits count
    handle(req, res)
      .then((found) => found || send(res, 404, { error: 'not found' }))
      .catch((e) => {
        if (e.status === 413) return send(res, 413, null);
        if (e.status === 401) return send(res, 401, { error: e.message });
        if (e.code === 'ECONNRESET' && !req.complete) return res.destroy(); // gone before the end of the body
        if (e.status === 503) return send(res, 503, { error: e.message }, { 'Retry-After': '5' });
        // What follows the "?" can hold a code or an email. Counted: an error anyone can cause again and again must not fill the disk.
        if (!noted('errors', 60, 60_000)) console.error('[http]', req.method, String(req.url).split('?')[0], e);
        if (!res.headersSent) send(res, 500, { error: 'server error' });
        else res.end();
      });
  });
  // A slow sender is let go. A quiet connection stays open longer than proxies keep theirs (Traefik: 90 s), or they would
  // send a request on a connection that is being closed, and a hit would be lost.
  Object.assign(server, { headersTimeout: 15_000, requestTimeout: 30_000, keepAliveTimeout: 95_000 });
  server.on('close', () => (run.stop(), left.stop(), icons.stop(), stopCleaning()));
  return { server, db, name: settings.name };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const short = ['SESSION_SECRET', 'SUMMARY_TOKEN'].filter((name) => env[name] && env[name].length < 32);
  for (const name of short) console.warn(`[auth] ${name} is short, and who guesses it is in: use the answer of "openssl rand -hex 32"`);
  // Whoever guesses the secret can write a session of their own, and a guess is checked at home, without a limit. Visits are still counted.
  // Nothing limits the wrong tries of the token either.
  if (short.includes('SESSION_SECRET')) console.error('[auth] nobody can log in until SESSION_SECRET has 32 characters or more');
  if (short.includes('SUMMARY_TOKEN')) console.error('[auth] /api/summary stays closed until SUMMARY_TOKEN has 32 characters or more');
  const { server, db, name } = createApp({ icons: findIcon, ...(short.includes('SESSION_SECRET') ? { secret: '' } : {}), ...(short.includes('SUMMARY_TOKEN') ? { summaryToken: '' } : {}) });
  const port = Number(env.PORT ?? 8787);
  const host = env.HOST ?? '127.0.0.1';
  server.listen(port, host, () => console.log(`[http] ${name} on http://${host}:${port}`));
  const stop = () => server.close(() => (db.close(), process.exit(0)));
  process.on('SIGTERM', stop);
  process.on('SIGINT', stop);
}
