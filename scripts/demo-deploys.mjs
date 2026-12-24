// Made-up deployments for `npm run demo`, in the format of docs/deploys.md: state.json, repos.json and logs/ in a folder.
// The demo shop has a failed version, one put back, and three previews; the demo journal is being built. What happens next is in
// demo-engine.mjs.
import { mkdirSync, rmSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

const MINUTE = 60_000, HOUR = 60 * MINUTE, DAY = 24 * HOUR;

/** The project whose builds fail, and why. */
export const FAILS = { project: 'garden-shop', reason: "Type error: Property 'installments' does not exist on type 'Checkout'." };

/** A release id is its date: 20261222T104702. */
export const releaseId = (at) => new Date(at).toISOString().replace(/[-:]|\.\d+Z/g, '');

const PAGES = ['/', '/about', '/contact', '/search', '/archive', '/tags', '/tags/garden', '/tags/kitchen', '/articles', '/articles/first-frost', '/articles/seed-swap', '/articles/winter-beds', '/articles/compost', '/feed.xml', '/sitemap.xml', '/robots.txt'];
const okLog = (name, title, branch = 'main') => `$ git checkout ${branch}
HEAD is now at ${title}
$ npm ci
added 412 packages in 14s
found 0 errors, 0 vulnerabilities
$ npm run build
  Creating an optimized production build ...
  Compiled successfully in 21.4s
  Checking types ...
  Collecting page data ...
  Generating static pages (0/38)
  Generating static pages (9/38)
  Generating static pages (19/38)
  Generating static pages (28/38)
  Generating static pages (38/38)
  Finalizing page optimization ...

Route                                 Size
${PAGES.map((page, i) => `  ${page.padEnd(34)}${(1.2 + ((i * 7) % 11) / 3).toFixed(1).padStart(4)} kB`).join('\n')}

$ docker compose up -d --wait trial-${name}
Container trial-${name}  Started
Container trial-${name}  Healthy
Checking 38 pages aside
  12 of 38
  25 of 38
  38 of 38
$ docker compose up -d --wait site-${name}
Container site-${name}  Healthy
Checking 38 pages through the proxy
Switched traffic to the new version`;

const failedLog = `$ git checkout main
HEAD is now at Pay in three parts (#58)
$ npm ci
added 412 packages in 13s
$ npm run build
  Creating an optimized production build ...
  Checking types ...
Failed to compile.

./app/cart/payment.tsx:42:18
Type error: Property 'installments' does not exist on type 'Checkout'.

  40 |   const checkout = useCheckout();
  41 |
> 42 |   if (checkout.installments > 1) {
     |                ^
  43 |     return <ThreeParts total={checkout.total} />;
  44 |   }

npm error Lifecycle script \`build\` failed with error:
npm error code 1
Build stopped. The previous version keeps running.`;

const failedPreviewLog = (title, branch) => `$ git checkout ${branch}
HEAD is now at ${title}
$ npm ci
added 412 packages in 14s
$ npm run build
  Creating an optimized production build ...
  Compiled successfully in 20.9s
  Collecting page data ...
Error: SMTP_URL is not set
    at mailer (./lib/mail.ts:6:11)
    at sendGiftCard (./app/gift-cards/send.ts:12:9)

npm error Lifecycle script \`build\` failed with error:
npm error code 1
Build stopped. This preview is not online.`;

/** The lines of a whole build of this project, or of one of its previews. */
export const buildLog = (name, title, { preview, branch } = {}) => (preview ? okLog(`${name}-${preview}`, title, branch) : name === FAILS.project ? failedLog : okLog(name, title)).split('\n');
/** Where the logs are, in logs/. */
export const logFolder = (name, preview) => (preview ? `${name}__${preview}` : name);

export function demoDeploys(dir) {
  const now = Date.now();
  // An old release can have neither the branch nor the author: null.
  const release = (age, status, seconds, commit, title, pr = null, log = true, known = age < 8 * DAY) =>
    ({ id: releaseId(now - age), at: now - age, status, seconds, environment: 'production', commit, title, pr, branch: known ? 'main' : null, author: known ? 'Ann' : null, log });
  const project = (name, domain, more) => ({ name, domain, status: 'online', repo: `example/${name}`, branch: 'main', auto: true, current: more.releases[0]?.id ?? null, building: null, alert: null, env: { runtime: [], build: [] }, previews: null, ...more });
  const tried = (age, status, seconds, commit, title, branch, pr = null, author = 'Ben', log = true) =>
    ({ id: releaseId(now - age), at: now - age, status, seconds, environment: 'preview', commit, title, pr, branch, author, log });
  const preview = (name, branch, pr, more) => ({ name, domain: `${name}-garden-shop.example.com`, branch, pr, status: 'online', current: more.releases[0].id, building: null, alert: null, ...more });

  const shop = [
    release(25 * MINUTE, 'failed', 48, '9c41d07', 'Pay in three parts (#58)', 58),
    release(3 * HOUR, 'restored', 6, 'e2b7a90', 'Lighter photos on product pages (#55)', 55, false),
    release(4 * HOUR, 'ready', 81, '4f0c3de', 'New cart (#57)', 57),
    release(26 * HOUR, 'ready', 77, 'b81e6a2', 'Delivery cost shown in the cart (#56)', 56),
    release(2 * DAY, 'ready', 79, 'e2b7a90', 'Lighter photos on product pages (#55)', 55),
    ...['Contact page', 'Customer reviews', 'Filter by season', 'Phone menu', 'Promo code', 'Order tracking', 'Delivery page', 'First version'].map((title, i) =>
      release((3 + i * 2) * DAY, i === 4 ? 'failed' : 'ready', 70 + i * 3, `a${i}c${i}e${i}f`, `${title} (#${54 - i})`, 54 - i)),
  ];

  // One being built, one online, one whose first build failed. Then the ones of pull requests that were merged.
  const shopPreviews = {
    missing: ['SMTP_URL', 'STRIPE_WEBHOOK_SECRET'],
    problem: null,
    list: [
      preview('dev', 'dev', null, {
        building: { id: releaseId(now - 20_000), since: now - 20_000, commit: 'f02c9d8', title: 'Winter opening hours', pr: null, branch: 'dev', author: 'Ann' },
        releases: [tried(5 * HOUR, 'ready', 74, '7d20b4e', 'Seeds sorted by climate', 'dev', null, 'Ann'), tried(29 * HOUR, 'ready', 78, '3b9f6a1', 'Shorter checkout', 'dev')],
      }),
      preview('pr-61', 'one-click-order', 61, {
        releases: [tried(50 * MINUTE, 'ready', 69, 'c81d3f5', 'Order again in one click', 'one-click-order', 61), tried(75 * MINUTE, 'failed', 31, '20e7bb4', 'Order again, first try', 'one-click-order', 61)],
      }),
      preview('pr-60', 'gift-cards', 60, {
        status: 'stopped',
        current: null,
        alert: { kind: 'failed', commit: '5ac4e19', reason: 'SMTP_URL is not set.', broken: false },
        releases: [tried(2 * HOUR, 'failed', 38, '5ac4e19', 'Gift cards', 'gift-cards', 60, 'Ann')],
      }),
    ],
    past: [
      { name: 'pr-57', ...tried(4.5 * HOUR, 'ready', 72, '91f3da0', 'Cart on a single page', 'cart', 57, 'Ann', false) },
      { name: 'pr-57', ...tried(6 * HOUR, 'failed', 44, 'a60b7c2', 'Cart on a single page, draft', 'cart', 57, 'Ann', false) },
      { name: 'pr-56', ...tried(27 * HOUR, 'ready', 70, 'd37e518', 'Delivery cost by region', 'delivery-cost', 56, 'Ben', false) },
    ],
  };
  const noPreview = (problem = null) => ({ missing: [], problem, list: [], past: [] });

  const state = {
    version: 2,
    at: now + 365 * DAY, // written once: a date ahead keeps the demo from being shown as out of date
    server: { name: 'demo-server', disk: 0.34, memory: 0.41, load: 1.2, cpus: 8 },
    projects: [
      project('garden-shop', 'garden.example.com', {
        releases: shop,
        current: shop[1].id,
        alert: { kind: 'failed', commit: '9c41d07', reason: FAILS.reason },
        previews: shopPreviews,
        env: { runtime: ['DATABASE_URL', 'STRIPE_SECRET_KEY', 'STRIPE_WEBHOOK_SECRET', 'SMTP_URL'], build: ['NEXT_PUBLIC_SITE_URL', 'NEXT_PUBLIC_STRIPE_PUBLISHABLE_KEY'] },
      }),
      project('journal', 'www.journal.example.com', {
        releases: [release(2 * DAY, 'ready', 39, '70ab1c4', 'Article: what to sow in March (#12)', 12), release(9 * DAY, 'ready', 41, '15d9e03', 'RSS feed (#11)', 11)],
        building: { id: releaseId(now - 8000), since: now - 8000, commit: 'c3f8812', title: 'Article images in WebP (#13)', pr: 13, branch: 'main', author: 'Ben' },
        env: { runtime: ['CMS_TOKEN'], build: [] },
        previews: noPreview(),
      }),
      project('docs', 'docs.example.com', {
        releases: [release(12 * DAY, 'ready', 22, '08be4f7', 'How to return an order (#4)', 4)],
        alert: { kind: 'refused', commit: '5d2e9ab', reason: 'Commit pushed directly to main.' },
      }),
      project('api', 'api.example.com', { status: 'down', auto: false, previews: noPreview('Its config lists several containers, and a preview runs only one.'), releases: [release(5 * DAY, 'ready', 55, 'd4c0b1a', 'Request limit (#31)', 31)] }),
      project('sandbox', null, { status: 'stopped', repo: null, releases: [], previews: undefined }), // as an older engine writes it
    ],
    requests: { allowed: ['new', 'redeploy', 'rollback', 'logs'], last: [] },
  };
  const repo = (name, more) => ({ name: `example/${name}`, branch: 'main', private: true, project: null, ...more });
  const repos = {
    version: 1,
    at: now - 3 * MINUTE,
    install: 'https://github.com/apps/example-deploy/installations/new',
    repos: [
      ...['api', 'docs', 'garden-shop', 'journal'].map((name) => repo(name, { project: name })),
      repo('greenhouse'), repo('Landing_Page', { private: false }), repo('newsletter', { branch: 'master' }), repo('recipes.example.com'),
      repo('seed-catalog', { private: false }), repo('status-page', { private: false }), repo('workshop-booking'),
    ],
  };

  for (const old of ['logs', 'app-logs']) rmSync(join(dir, old), { recursive: true, force: true }); // the ones of the demo before
  for (const p of state.projects) {
    for (const x of [p, ...(p.previews?.list ?? [])]) {
      const isPreview = x !== p, folder = join(dir, 'logs', logFolder(p.name, isPreview && x.name));
      mkdirSync(folder, { recursive: true });
      const ready = (title) => (isPreview ? okLog(`${p.name}-${x.name}`, title, x.branch) : okLog(p.name, title));
      for (const r of x.releases) if (r.log) writeFileSync(join(folder, `${r.id}.log`), r.status === 'failed' ? (isPreview ? failedPreviewLog(r.title, x.branch) : failedLog) : ready(r.title));
      if (x.building) writeFileSync(join(folder, `${x.building.id}.log`), ready(x.building.title).split('\n').slice(0, 7).join('\n'));
    }
  }
  writeFileSync(join(dir, 'repos.json'), JSON.stringify(repos, null, 2));
  writeFileSync(join(dir, 'state.json'), JSON.stringify(state, null, 2));
  console.log(`demo: ${dir} · ${state.projects.length} projects`);
}
