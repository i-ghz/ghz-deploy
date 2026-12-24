// Leave Vercel without losing the history: the visits of Web Analytics, and the list of deployments.
//
//   node scripts/vercel.mjs list                                  your projects, and which have Web Analytics
//   node scripts/vercel.mjs export <project> [folder]             save its history as JSON (folder: vercel-export/<project>)
//   node scripts/vercel.mjs import <folder> <site id> [database]   put it in a site of this server (database: $DATABASE or data/analytics.db)
//
// The token comes from VERCEL_TOKEN, else from the Vercel CLI login (`vercel login`). It is never printed or saved.
// The team comes from VERCEL_TEAM (id or slug), else the first team of the token.
// The API answers for 366 days at most, and gives at most 100 values per question: what is past them is "Others".
import { readFileSync, writeFileSync, mkdirSync, existsSync } from 'node:fs';
import { join } from 'node:path';
import { homedir } from 'node:os';
import { openDb } from '../lib/db.mjs';
import { importHistory } from '../lib/history.mjs';
import { importDeploys } from '../lib/past-deploys.mjs';
import { vercelRows, vercelDeploys, FILES } from '../lib/import/vercel.mjs';
import { readConfig } from '../lib/config.mjs';

const API = 'https://api.vercel.com';
const DAY = 86_400_000;

function token() {
  if (process.env.VERCEL_TOKEN) return process.env.VERCEL_TOKEN;
  const places = [
    join(homedir(), 'Library/Application Support/com.vercel.cli/auth.json'),
    join(process.env.XDG_DATA_HOME || join(homedir(), '.local/share'), 'com.vercel.cli/auth.json'),
    join(process.env.APPDATA || '', 'com.vercel.cli/Data/auth.json'),
  ];
  for (const p of places) if (existsSync(p)) return JSON.parse(readFileSync(p, 'utf8')).token;
  throw new Error('No Vercel token: set VERCEL_TOKEN or run `vercel login`.');
}

async function get(path, query = {}) {
  const url = new URL(path, API);
  for (const [k, v] of Object.entries(query)) for (const x of [v].flat()) url.searchParams.append(k, x);
  for (let attempt = 0; ; attempt++) {
    const res = await fetch(url, { headers: { Authorization: `Bearer ${token()}` }, signal: AbortSignal.timeout(60_000) }).catch((e) => ({ ok: false, status: 0, text: async () => e.message }));
    if (res.ok) return res.json();
    if ((res.status === 429 || res.status >= 500 || res.status === 0) && attempt < 6) {
      await new Promise((r) => setTimeout(r, 2000 * 2 ** attempt));
      continue;
    }
    throw new Error(`${res.status} ${(await res.text()).slice(0, 200)}`);
  }
}

async function team() {
  const want = process.env.VERCEL_TEAM;
  const { teams } = await get('/v2/teams', { limit: '100' });
  const t = want ? teams.find((x) => x.id === want || x.slug === want) : teams[0];
  return t?.id; // none: the personal account
}

async function projects(teamId) {
  const list = [];
  let from;
  do {
    const body = await get('/v10/projects', { ...(teamId ? { teamId } : {}), limit: '100', ...(from ? { from } : {}) });
    list.push(...body.projects);
    from = body.pagination?.next;
  } while (from);
  return list;
}

const iso = (t) => new Date(t).toISOString();

async function exportProject(name, folder) {
  const teamId = await team();
  const p = (await projects(teamId)).find((x) => x.name === name || x.id === name);
  if (!p) throw new Error(`No project "${name}".`);
  mkdirSync(folder, { recursive: true });
  const base = { ...(teamId ? { teamId } : {}), projectId: p.id };
  const deployments = await deploymentsOf(base);
  writeFileSync(join(folder, 'deployments.json'), JSON.stringify(deployments));
  console.log(`deployments: ${deployments.length}`);
  const today = Math.floor(Date.now() / DAY) * DAY;
  // Go back as far as the plan allows: try 365 days, then less.
  let start;
  for (const days of [364, 89, 29]) {
    try {
      await get('/v1/query/web-analytics/visits/count', { ...base, since: iso(today - days * DAY), until: iso(today) });
      start = today - days * DAY;
      break;
    } catch (e) {
      if (!/400|402|403/.test(e.message)) throw e;
    }
  }
  if (start == null) return console.log(`No visits: Vercel refused every period. Is Web Analytics on for this project? The deployments are in ${folder}`);
  const end = today + DAY;
  // Per day and per value, in chunks short enough for 100 values to cover almost everything.
  const chunk = { days: 31, requestPath: 7, referrerHostname: 7, country: 31, deviceType: 31, browserName: 31, osName: 31 };
  const meta = { project: p.name, projectId: p.id, from: iso(start), to: iso(end), exportedAt: iso(Date.now()), files: {} };
  for (const file of Object.keys(FILES)) {
    const rows = [];
    for (let a = start; a < end; a += chunk[file] * DAY) {
      const b = Math.min(a + chunk[file] * DAY, end);
      const by = file === 'days' ? ['day'] : ['day', file];
      rows.push(...(await get('/v1/query/web-analytics/visits/aggregate', { ...base, since: iso(a), until: iso(b - 1000), by, limit: '100' })).data);
    }
    writeFileSync(join(folder, `${file}.json`), JSON.stringify(rows));
    meta.files[file] = { rows: rows.length, pageviews: rows.reduce((n, r) => n + (r.pageviews || 0), 0) };
    console.log(`${file}: ${rows.length} rows`);
  }
  const bounces = await bouncesOf(base, start, end);
  if (bounces) (writeFileSync(join(folder, 'bounces.json'), JSON.stringify(bounces)), (meta.files.bounces = { rows: bounces.length }));
  console.log(bounces ? `bounces: ${bounces.length} rows` : 'bounces: Vercel did not give them, the bounce rate of these days stays unknown');
  writeFileSync(join(folder, 'meta.json'), JSON.stringify(meta, null, 1));
  console.log(`Saved in ${folder}`);
}

/** All its deployments, newest first, without the settings and the variables Vercel sends with them. */
async function deploymentsOf(base) {
  const list = [];
  let until;
  do {
    const body = await get('/v6/deployments', { ...base, limit: '100', ...(until ? { until } : {}) });
    for (const { uid, state, target, created, buildingAt, ready, creator, meta = {} } of body.deployments) {
      const git = Object.entries(meta).filter(([k]) => /^(github|gitlab|bitbucket)(Commit(Ref|Sha|Message|AuthorLogin|AuthorName)|PrId)$/.test(k));
      list.push({ uid, state, target, created, buildingAt, ready, creator: { username: creator?.username }, meta: Object.fromEntries(git) });
    }
    until = body.pagination?.next;
  } while (until);
  return list;
}

/**
 * How many visitors of each day left after one page: [{ timestamp, visitors, bounces }]. The API that Vercel documents does not say
 * it. This is the address its own dashboard reads, which can change any day: null when it does, and the rest is saved all the same.
 */
async function bouncesOf(base, start, end) {
  const days = new Map();
  try {
    for (let a = start; a < end; a += 28 * DAY) {
      const b = Math.min(a + 28 * DAY, end);
      const { data } = await get('/web-analytics/v2/timeseries', { ...base, environment: 'production', filter: '{}', from: iso(a), to: iso(b - 1000), tz: 'UTC', withBounceRate: 'true' });
      for (const r of data.groups.all ?? []) { // by day, or by hour for a short period
        const day = days.get(r.key.slice(0, 10)) ?? { visitors: 0, bounces: 0 };
        (day.visitors += r.devices), (day.bounces += Math.round((r.bounceRate * r.devices) / 100));
        days.set(r.key.slice(0, 10), day);
      }
    }
  } catch {
    return null;
  }
  const rows = [...days].filter(([, d]) => d.visitors).map(([day, d]) => ({ timestamp: `${day}T00:00:00.000Z`, ...d }));
  return rows.every((r) => Number.isFinite(r.bounces)) ? rows : null;
}

function importFolder(folder, siteId, database) {
  const db = openDb(database);
  const site = db.get('SELECT id, domain, config FROM sites WHERE id = ?', siteId);
  if (!site) throw new Error(`No site "${siteId}" in ${database}.`);
  const files = {};
  for (const f of [...Object.keys(FILES), 'bounces', 'deployments']) if (existsSync(join(folder, `${f}.json`))) files[f] = JSON.parse(readFileSync(join(folder, `${f}.json`), 'utf8'));
  if (!files.days && !files.deployments) throw new Error(`No days.json and no deployments.json in ${folder}.`);
  if (files.deployments) console.log(`${importDeploys(db, site.id, 'vercel', vercelDeploys(files.deployments))} deployments imported for ${site.domain}.`);
  if (!files.days) return db.close();
  // Pages the site never tracks (config "exclude") stay out of the history too.
  const exclude = readConfig(site).exclude;
  const rows = vercelRows(files, site.domain).filter((r) => r.dim !== 'page' || !exclude.some((p) => r.key.startsWith(p)));
  const n = importHistory(db, site.id, 'vercel', rows);
  const t = db.get("SELECT MIN(ts) AS a, MAX(ts) AS b, SUM(pageviews) AS pv FROM history WHERE site = ? AND origin = 'vercel' AND dim = 'total'", site.id);
  console.log(`${n} rows imported for ${site.domain}: ${t.pv ?? 0} page views from ${t.a ? iso(t.a).slice(0, 10) : '-'} to ${t.b ? iso(t.b).slice(0, 10) : '-'}.`);
  console.log('They count only for days before this server started tracking the site.');
  db.close();
}

const [cmd, a, b, c] = process.argv.slice(2);
try {
  if (cmd === 'list') {
    for (const p of await projects(await team())) console.log(`${p.webAnalytics?.enabledAt ? 'analytics' : '         '}  ${p.name}`);
  } else if (cmd === 'export' && a) await exportProject(a, b || join('vercel-export', a));
  else if (cmd === 'import' && a && b) importFolder(a, b, c || process.env.DATABASE || 'data/analytics.db');
  else {
    console.log(readFileSync(new URL(import.meta.url), 'utf8').split('\n').slice(0, 9).join('\n'));
    process.exitCode = 1;
  }
} catch (e) {
  console.error(e.message);
  process.exitCode = 1;
}
