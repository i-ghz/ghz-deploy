// A demo database with 60 days of made-up traffic, to look at the dashboard: node scripts/demo.mjs data/demo.db
// With a folder as second argument, also made-up deployments (./demo-deploys.mjs), to use as DEPLOYS_DIR. With a third one, an
// empty folder to use as REQUESTS_DIR (./demo-engine.mjs).
import { openDb } from '../lib/db.mjs';
import { channelOf } from '../lib/sources.mjs';
import { importHistory } from '../lib/history.mjs';
import { importDeploys } from '../lib/past-deploys.mjs';
import { mkdirSync, rmSync } from 'node:fs';
import { demoDeploys } from './demo-deploys.mjs';
import { demoIcons } from './demo-icons.mjs';

const file = process.argv[2] ?? 'data/demo.db';
for (const f of [file, file + '-wal', file + '-shm']) rmSync(f, { force: true });
const db = openDb(file);
const DAY = 86_400_000;
const now = Date.now();
let seed = 7;
const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
/** One of a list of [value, weight]: twice the weight comes twice as often. */
const pick = (list) => {
  const total = list.reduce((t, [, w]) => t + w, 0);
  let r = rnd() * total;
  for (const [v, w] of list) if ((r -= w) <= 0) return v;
  return list[0][0];
};
const id = () => Math.floor(rnd() * 1e16).toString(16).padStart(14, '0') + Math.floor(rnd() * 1e8).toString(16);
const insert = (table, row) => db.run(`INSERT INTO ${table} (${Object.keys(row).join(', ')}) VALUES (${Object.keys(row).map(() => '?').join(', ')})`, ...Object.values(row));

// An invented garden shop. Nothing here is a real one.
const GARDEN = 'a1b2c3d4e5f6';
const config = {
  pages: { '/': 'Home', '/seed-box': 'Seed box', '/workshop': 'Workshop', '/journal/*': 'Article', '/plants': 'Plants' },
  exclude: ['/admin'],
};
const addSite = (site, name, domain, timezone, config, at) => insert('sites', { id: site, name, domain, timezone, config: JSON.stringify(config), created_at: at });
addSite(GARDEN, 'Demo garden shop', 'garden.example.com', 'America/New_York', config, now - 61 * DAY);
// A second site without visits, whose project is being built in the made-up deployments.
addSite('b1b2c3d4e5f6', 'Demo journal', 'journal.example.com', 'America/New_York', {}, now);
// A third one that is measured but not deployed from this server.
const RECIPES = 'c1b2c3d4e5f6';
addSite(RECIPES, 'Demo recipes', 'recipes.example.com', 'Europe/London', {}, now - 20 * DAY);

const SOURCES = [['google', 30], ['youtube', 16], ['direct', 18], ['instagram', 12], ['pinterest', 8], ['chatgpt', 5], ['reddit', 4], ['newsletter', 3], ['perplexity', 1], ['link', 3]];
const ARTICLES = ['sowing-dates', 'tomatoes-on-a-balcony', 'first-compost', 'watering-in-summer', 'herbs-indoors', 'raised-beds', 'saving-seeds', 'garden-in-the-shade'];
const PLANTS = ['basil', 'chives', 'lavender', 'mint', 'nasturtium', 'rosemary', 'strawberry', 'thyme'];
const DEVICES = [['mobile', 61], ['desktop', 34], ['tablet', 5]];
const COUNTRIES = [['US', 41], ['GB', 15], ['CA', 11], ['DE', 8], ['FR', 7], ['AU', 6], ['NL', 4], ['IN', 4], ['SE', 2], ['ES', 2]];
// Regions and cities, for some countries: elsewhere they are not known.
const PLACES = {
  US: [['Oregon', 'Portland'], ['Oregon', 'Salem'], ['Maine', 'Portland'], ['Illinois', 'Springfield'], ['Missouri', 'Springfield'], ['California', 'Oakland'], ['Vermont', 'Burlington']],
  GB: [['England', 'Bristol'], ['England', 'Leeds'], ['Scotland', 'Glasgow'], ['Wales', 'Cardiff']],
  FR: [['Bretagne', 'Rennes'], ['Occitanie', 'Toulouse'], ['Pays de la Loire', 'Nantes']],
  CA: [['Ontario', 'Ottawa'], ['Quebec', 'Montreal'], ['British Columbia', 'Victoria']],
  DE: [['Bavaria', 'Munich'], ['Saxony', 'Leipzig']],
  AU: [['Victoria', 'Melbourne'], ['Tasmania', 'Hobart']],
};
const LINKS = [
  ['https://weather.example.org/frost-dates', 'Frost dates near you'], ['https://seeds.example.net/', 'Our seed supplier'], ['https://www.example.org/soil-test?from=garden', 'Test your soil'],
  ['mailto:hello@garden.example.com', 'Write to us'], ['tel:+15550100', 'Call us'],
];
const GOALS = [['newsletter', 6], ['signup', 4], ['brochure', 2], ['contact', 1]];
// What a tracked link carries: its medium and its campaigns.
const UTM = {
  youtube: ['video', [['video-balcony', 2], ['video-compost', 1]]],
  newsletter: ['email', [['spring-letter', 3], ['seed-swap', 1]]],
  link: ['flyer', [['garden-fair', 1]]],
};
const system = (device, browser) => (browser === 'Samsung' || (device !== 'desktop' && browser === 'Chrome') ? 'Android' : device !== 'desktop' ? 'iOS' : browser === 'Safari' ? 'macOS' : pick([['Windows', 60], ['macOS', 30], ['Linux', 10]]));

let visits = 0;
/** One visit with its pages. What would be later than now has not happened yet: it is left out. */
function visit(site, who, { at, pages, source, medium = null, campaign = null }) {
  const visit = id();
  let t = at, entry = null, exit = null, count = 0, duration = 0;
  for (const path of pages) {
    if (t > now) break;
    const ms = Math.min(now - t, Math.round(5000 + rnd() * (path.startsWith('/journal') ? 240_000 : 60_000)));
    insert('events', { site, ts: t, visitor: who.visitor, visit, kind: 'view', path, ms, depth: Math.round(Math.min(100, 20 + rnd() * 90)) });
    if (rnd() < 0.15) insert('events', { site, ts: t + ms / 2, visitor: who.visitor, visit, kind: 'click', path, ref: '/seed-box', text: 'See the seed box' });
    (entry ??= path), (exit = path), (count += 1), (duration += ms), (t += ms);
  }
  const { country, region, city, device, browser, os } = who;
  insert('visits', {
    site, id: visit, visitor: who.visitor, started_at: at, last_at: t, pages: count, duration, entry, exit, source, channel: channelOf(source), medium, campaign, country, region, city, device, browser, os,
  });
  visits += 1;
  const event = (kind, ref, text = null) => insert('events', { site, ts: t, visitor: who.visitor, visit, kind, path: exit, ref, text });
  return { end: t, exit, event };
}

db.tx(() => {
  for (let d = 60; d >= 0; d--) {
    const growth = 1 + (60 - d) / 60;
    const visitors = Math.round((90 + rnd() * 50) * growth * (new Date(now - d * DAY).getDay() % 6 === 0 ? 0.75 : 1));
    for (let v = 0; v < visitors; v++) {
      const source = pick(SOURCES), device = pick(DEVICES), country = pick(COUNTRIES);
      const browser = device !== 'desktop' ? pick([['Safari', 50], ['Chrome', 30], ['Instagram', source === 'instagram' ? 40 : 2], ['Samsung', 6]]) : pick([['Chrome', 60], ['Safari', 25], ['Firefox', 8], ['Edge', 7]]);
      const places = PLACES[country], [region, city] = places && rnd() < 0.92 ? places[Math.floor(rnd() * rnd() * places.length)] : [null, null];
      const who = { visitor: id(), country, region, city, device, browser, os: system(device, browser) };
      const [medium, campaigns] = UTM[source] ?? [];
      const at = d === 0 && v < 6 ? now - (v + 1) * 20_000 : now - d * DAY - Math.floor(rnd() * DAY); // some are online when the demo opens
      const pages = [['google', 'chatgpt', 'perplexity', 'pinterest'].includes(source) ? `/journal/${pick(ARTICLES.map((a, i) => [a, 8 - i]))}` : pick([['/', 6], ['/plants', 2], ['/workshop', 1], [`/journal/${ARTICLES[0]}`, 1]])];
      const deep = rnd();
      if (deep > 0.45) pages.push(pick([['/', 2], ['/seed-box', 2], [`/journal/${pick(ARTICLES.map((a) => [a, 1]))}`, 3], [`/plants/${pick(PLANTS.map((a, i) => [a, 8 - i]))}`, 2], ['/plants', 1]]));
      if (deep > 0.8) pages.push(pick([['/seed-box', 3], ['/workshop', 1]]));
      const first = visit(GARDEN, who, { at, pages, source, medium: medium ?? null, campaign: campaigns ? pick(campaigns) : null });
      if (rnd() < 0.09) first.event('click', ...LINKS[Math.floor(rnd() * rnd() * LINKS.length)]);
      if (rnd() < ({ youtube: 0.14, newsletter: 0.2, instagram: 0.1, chatgpt: 0.12 }[source] ?? 0.05)) first.event('goal', pick(GOALS));
      if (rnd() < 0.12) {
        const lcp = Math.round((device === 'mobile' ? 1900 : 1200) + rnd() * 2200);
        insert('vitals', { site: GARDEN, ts: at, path: pages[0], device, lcp, inp: Math.round(60 + rnd() * 300), cls: Math.round(rnd() * 0.2 * 1000) / 1000, fcp: Math.round(lcp * 0.6), ttfb: Math.round(150 + rnd() * 500) });
      }
      // Some come back, for a short second visit.
      const back = first.end + Math.floor((1 + rnd() * 90) * 3_600_000);
      if (rnd() < 0.14 && back < now) visit(GARDEN, who, { at: back, pages: [first.exit], source: 'direct' });
    }
  }
  for (let v = 0; v < 640; v++) {
    const who = { visitor: id(), country: pick(COUNTRIES), region: null, city: null, device: 'mobile', browser: 'Safari', os: 'iOS' };
    visit(RECIPES, who, { at: now - Math.floor(rnd() * 20 * DAY), pages: [pick([['/soups/leek', 4], ['/', 2], ['/bread/first-loaf', 3]])], source: pick([['google', 5], ['direct', 2], ['pinterest', 2]]) });
  }
});
// Before that, a year imported from another tool, as scripts/vercel.mjs would bring it.
const old = [];
for (let d = 425; d > 61; d--) {
  const day = new Date(now - d * DAY).toISOString(), visitors = Math.round((25 + rnd() * 20) * (1 + (425 - d) / 180)), pageviews = Math.round(visitors * (1.5 + rnd() * 0.4));
  old.push({ day, dim: 'total', visitors, pageviews, bounces: Math.round(visitors * (0.5 + rnd() * 0.15)) });
  const share = (dim, list) => list.forEach(([key, w]) => old.push({ day, dim, key, visitors: Math.round((visitors * w) / 100), pageviews: Math.round((pageviews * w) / 100) }));
  share('source', SOURCES), share('device', DEVICES), share('country', COUNTRIES);
  share('page', [['/', 40], ['/plants', 22], ['/seed-box', 14], [`/journal/${ARTICLES[0]}`, 24]]);
  share('browser', [['Safari', 46], ['Chrome', 41], ['Firefox', 6], ['Samsung', 7]]), share('os', [['iOS', 42], ['Android', 21], ['Windows', 22], ['macOS', 15]]);
}
importHistory(db, GARDEN, 'vercel', old);
// And the deployments of that time: each change is seen on its branch, then on dev, then goes live.
const CHANGES = ['Seed calendar', 'Bigger photos', 'Frost warnings', 'Faster search', 'New footer', 'Size guide', 'Print a page', 'Plant finder', 'Spanish pages', 'Wish list', 'Cookie notice', 'Winter page'];
importDeploys(db, GARDEN, 'vercel', CHANGES.flatMap((title, i) => {
  const slug = `feature/${title.toLowerCase().replaceAll(' ', '-')}`, at = now - (62 + i * 6) * DAY;
  return [['main', 'production', 0], ['dev', 'preview', 2], ['dev', 'preview', 5], [slug, 'preview', 20], [slug, 'preview', 26]].map(([branch, environment, hours], n) => ({
    id: `dpl_${i}_${n}`, at: at - hours * 3_600_000, status: (i * 5 + n) % 11 === 7 ? 'failed' : n === 2 ? 'canceled' : 'ready', seconds: n === 2 ? null : 38 + ((i * 7 + n * 13) % 50),
    environment, branch, commit: (0x1a2b3c4 + i * 7919 + n * 104729).toString(16).padStart(7, '0').slice(0, 7), title: n === 0 ? `${title} (#${40 - i})` : title, pr: n === 0 || n > 2 ? 40 - i : null, author: i % 3 ? 'ann' : 'ben',
  }));
}));
demoIcons(db, now);
console.log(`demo: ${file} · ${visits} visits`);
db.close();
if (process.argv[3]) demoDeploys(process.argv[3]);
if (process.argv[4]) {
  rmSync(process.argv[4], { recursive: true, force: true });
  mkdirSync(process.argv[4], { recursive: true });
}
