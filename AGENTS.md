# Working on this project with a coding agent

For coding agents (Claude Code, Codex, Cursor and others) and for the people who drive them. This is the only file of instructions for agents: read it, then the files you are about to change. The deployment engine is a separate program in `engine/`, with its own rules in [engine/AGENTS.md](engine/AGENTS.md).

## The project in one minute

A dashboard for the sites you run on your own server: their deployments, read from a folder that the engine writes, and their web analytics, collected by a small script. It can also leave a request for the engine: a new project, a redeploy, a rollback. One Node process (22.13 or later), one SQLite file. No dependency, no framework, no build step: the file you edit is the file that runs.

## Where to change what

Take the first line that covers the request.

| Request | Where |
| --- | --- |
| Name, logo, accent color, default theme, dark or light, which sections and in what order | `customize.json` (copy `customize.example.json`). No code |
| Colors, corners, font, spacing | a new file in `public/themes/` |
| Which cards a page has, their order and width | `blocks` in `public/ui/tabs/<section>.js` |
| One card | `public/ui/blocks/` |
| Every card, table, chart or picker | `public/ui/bricks/` and `public/styles/` |
| A word | `public/ui/words.js` (dashboard) or `lib/words.mjs` (server) |
| A number | `lib/reports/<report>.mjs` |
| What the tracker sends, and what is kept of it | `public/t.js` and `lib/collect/kinds.mjs` |
| Where visits come from | `lib/sources.mjs` |
| What is read of the deployments | `lib/deploys.mjs`, with the format in `docs/deploys.md` |
| What can be asked of the engine | `lib/requests.mjs` (checks and writes), `public/ui/blocks/actions.js` and `import.js` (buttons and pages) |
| What an app writes, live | `lib/requests.mjs` (asks), `lib/deploys.mjs` (reads), `public/ui/blocks/app-log.js` (the page). The engine cleans it, and its file is there only while a page asks |
| An address of the API | `routes/<area>.mjs` |
| What another program reads of every site | `lib/reports/summary.mjs`, described in `docs/measure.md` |

`customize.json` belongs to the person: git ignores it, so it never conflicts with a new version of the project. It is read when the server starts. Everything in it reaches the browser before the login, so it holds no secret.

## See and check a change

```sh
npm run demo        # made-up data on http://127.0.0.1:8787, password "demo"
npm run check       # everything below at the same time, then what failed and where
```

`npm run check` runs the syntax of every file, the fields of `customize.json`, the search for private details (`npm run check:public`), the tests (`npm test`), the ones of the engine (`npm run test:engine`) and the browser tests (`npm run test:browser`). The browser tests need Playwright, which is not installed with the project: run `npm install --no-save playwright && npx playwright install chromium`, or set `PLAYWRIGHT=/path/to/playwright/index.mjs`. Without it they are skipped, and you have to look at the pages yourself.

One file at a time: `node --test tests/server.test.mjs`, `PLAYWRIGHT=… node --test tests/dashboard.browser.mjs`. To look at a page with Playwright, copy what `open()` does in that last file: it logs in, opens an address such as `#a1b2c3d4e5f6/analytics/30d` at the width you give, and keeps what the browser complains about.

A change is finished when `npm run check` ends with "Good." and you have seen the page in dark and light, on a wide screen and at 390 px.

The demo builds its data again each time, and the server lists its files when it starts: stop it and start it again after adding a file or changing `customize.json`. `PORT=8790 npm run demo` uses another port. With `NODE_ENV=development npm run demo`, a change in an existing dashboard file shows after a reload of the page.

## What must stay true

1. No dependency, no bundler, no framework. Node's own modules on the server, ES modules in the browser.
2. A number that was not measured is `null` and shows as "not measured", or as a dash in a table (`n()`, `pct()` and `dur()` do it). It is never 0: `Number(null)` is 0, so read what arrives with `number()` from `lib/collect/shared.mjs`, which gives `NaN` for an empty text or an object.
3. The IP address of a visitor is never stored with a visit. With `data-consent="required"`, the tracker writes nothing on the device before consent. Nothing joins the visitors of two sites.
4. The tracker (`public/t.js`) runs on other people's sites: keep it small, never let it throw, never block the page. It stays under 17,500 bytes, comments included, and `tests/server.test.mjs` checks it: there is room for a short event more. When it has to grow past that, change the number in the test and say why.
5. HTML is built from strings. In a table column use `text:`, which escapes for you. In `html:` and in a `view`, pass every value that comes from data through `esc()`. Commit titles, reasons and logs are written by other people. Their links go through `commitLink`, `prLink`, `domainLink` or `openButton` in `blocks/deploys.js`, which check the value first.
6. Every route the dashboard calls is wrapped in `admin()`: it asks for the session, and that the request comes from the dashboard's own page.
7. The dashboard never runs a command, never shows or receives the value of a variable, and has no access to Docker, Git or SSH. It reads the folder of deployments, and it can leave a request: one small file in `REQUESTS_DIR`, that the engine checks again and does or refuses. Without that folder, or for a kind that the engine does not allow, the buttons are absent and the route answers 404. Who asks comes from the session, never from the browser. A question before an action is asked in the page (`bricks/dialog.js`), never with `confirm()`.
8. `openDb` applies the steps of `STEPS` in `lib/db.mjs` in order. Add a step at the end, and its number to the list in `tests/compat.test.mjs`; never edit one that was released.
9. The fields of `GET /api/summary` are read by other programs, and the ones of the reports by cards that people wrote: add fields, do not rename or remove any. `tests/compat.test.mjs` holds what must keep working.
10. The look is in the variables of a theme: no color in `public/styles/` or in a block. Words are in the two word files.
11. Everything shown or written in the project is in English and in plain words. Examples use `example.com`, never a real site, person or server.

## Map

```
server.mjs                  reads the settings, mounts the route files in order
engine/                     the engine, with its own AGENTS.md. engine/install-dashboard puts this dashboard online next to it
customize.example.json      every field a person can change without code
.claude/skills/             two short guides for Claude Code: customize (the dashboard) and extend-engine. They lead to the recipes
routes/                     one file per area, each exports (app) => [route, ...]
  tracker.mjs               GET /t.js and POST /e, called by visitors
  summary.mjs               GET /api/summary: every site for another program, with SUMMARY_TOKEN
  session.mjs               login (GitHub, password), the second factor of the password, logout, me
  projects.mjs              GET /api/projects: the first page, and the icons of the sites
  sites.mjs                 add, change and delete an analytics site
  deploys.mjs               one project's deployments, build logs and what its app writes, by its site or by its name
  requests.mjs              the repos to import, POST /api/requests, and how a request goes
  reports.mjs               GET /api/sites/:id/<report>
  dashboard.mjs             index.html, the .js and .css files, the themes
lib/
  customize.mjs             reads and checks customize.json
  projects.mjs              joins analytics sites and server projects by domain; `has` says which sections have data
  deploys.mjs               reads DEPLOYS_DIR, keeps only the fields of docs/deploys.md
  requests.mjs              writes the requests in REQUESTS_DIR: every field checked, a few waiting at most
  http.mjs  auth.mjs  proxy.mjs    routes; the session; the visitor's address (TRUST_PROXY)
  second-factor.mjs         the code asked after the password: TOTP, recovery codes, what is stored of them
  github.mjs                "Continue with GitHub": the trip to GitHub, and who may come in (GITHUB_USERS)
  db.mjs                    the SQLite tables, as numbered steps
  keep.mjs                  erases the visits older than what their site keeps
  config.mjs                the settings of a site: page names, excluded pages
  sources.mjs               search engines, social apps, AI assistants, and their channels
  time.mjs                  periods and chart steps in the timezone of the site
  history.mjs  import/      days imported from another tool
  past-deploys.mjs          the deployments another host made before this server
  words.mjs                 the words the server writes
  icons.mjs                 the icon of each site, asked to the site once a day, never inside the server's network
  collect/                  index.mjs finds the visitor and the visit, kinds.mjs has one function per kind of hit,
                            left-out.mjs counts what was refused, and why
  reports/                  one file per report, listed in index.mjs. runner.mjs computes them in a thread (thread.mjs) that can
                            only read the database: a report never writes. summary.mjs is every site at once
public/
  t.js                      the tracker, one file
  themes/                   ghz.css (default), mono.css, ocean.css: variables only
  styles/                   one CSS file per component
  ui/
    app.js                  the shell: login, address, loading, refresh
    frame.js                sidebar and top bar
    context.js              the bar of a page: search, site link, people online, period
    address.js              the address of every view
    words.js                every word of the dashboard
    kit.js                  formatting, the API call, the state
    custom.js  theme.js  logo.js    what customize.json says, the theme of this browser, the wordmark
    lists.js  period.js     the time zones, the periods to choose from
    tabs/                   one file per section, listed in index.js; home.js is the first page, import.js is "New project", login.js is "Login"
    blocks/                 the cards, built from bricks
    bricks/                 card, table, kpi, chart, ranking, drawer, dialog, picker, chips, copy, rows, log, icon, qr, layout,
                            site-icon (the icon of a site, or its letter)
docs/                       for the person who runs it: dashboard.md (pages, settings, proxy), login.md, measure.md (the script, goals, the summary),
                            privacy.md, dashboard-security.md, troubleshooting.md, versions.md
  deploys.md                the format of the deployments folder, shared with engine/
scripts/                    demo, check, check-public, import of analytics history. demo-engine.mjs plays the engine in the demo,
                            second-factor.mjs turns the second factor off, on the server. release.mjs says whether a version is ready
tests/                      *.test.mjs (Node) and *.browser.mjs (Playwright)
```

## How a page is built

A brick knows nothing about the project: `card({ title, hint, actions, body })`, `table({ columns, rows })`, `kpi({ label, value, below })`.

A block is a card with data: `{ id, view(data, site) => HTML, bind?(data, site, ui), resize?(data, site) }`. `bind` connects buttons once the HTML is on the page. `ui.rerender()` draws the page again, `ui.refresh()` reads its data again at once, `ui.go({ tab, period, project })` opens another view. When `view` returns an empty text, the block takes no room.

A section is a list of blocks: `{ key, label, needs, data, blocks, period?, refresh?, update? }`.

- `data(site, query, project)` returns the address to fetch or, for several, `{ name: address }`. Then `part('name', block)` gives a block its own answer, and leaves the block out when that name is missing. `query` is the chosen period.
- `needs` is a key of `has` in `lib/projects.mjs`, or `'server'`. A project without it does not have the section.
- `period: false` hides the period picker. `refresh(data)` returns the milliseconds before the page is fetched again.
  With `live(site)`, only the paths it returns are fetched then, and the whole page once a minute. Nothing is fetched while the browser tab is hidden.
- `update(data, before, site)` is called after such a fetch. When it returns true, it has changed the page by itself and the blocks are not drawn again: a build log grows this way, and a field keeps what is being typed.
- Blocks take the full width. `half(block)` and `third(block)`, from `bricks/layout.js`, share a row.

Lists of choices use the `picker` brick, never a bare `<select>`. A list ranked by one number, among others on the page, uses `ranking`, with its "Show all". One with several columns uses `table`.

## Which page reads what

| Section | Data | Computed in |
| --- | --- | --- |
| Overview | `deploys` from the engine, `week` from the overview report over 7 days | `lib/deploys.mjs`, `lib/reports/overview.mjs` |
| Analytics, Reading | the overview report. It already holds pages, entries, exits, sources, campaigns, places, devices, links that leave the site, and goals: read its return value before you write another report | `lib/reports/overview.mjs`, and `pagesIn()` in `pages.mjs` for the pages |
| Speed | the report `speed` | `lib/reports/speed.mjs` |
| Deployments, Build logs, Runtime logs, Environment variables, Server usage | the folder that the engine writes | `lib/deploys.mjs`, `lib/projects.mjs` |
| Settings, Login | `/api/sites/:id`, `/api/me` | `routes/sites.mjs`, `routes/session.mjs` |

A report that takes more than 50 ms is kept for ten times as long, a minute at most (`keptReports` in `lib/reports/index.mjs`). In a test, a database in memory keeps nothing.

## Recipes

Each one starts with a prompt to give as it is, followed by the steps for the agent. End every recipe with `npm run check` and a look at the page.

### Change the name, the logo and the color

> Call it [name], with the initials [AB] and the color [#1f63d6].

1. `cp customize.example.json customize.json` if there is none yet.
2. Change `name`, `logo` and `accent`. With `"logo": null`, the GHZ Deploy wordmark (`public/ui/logo.js`) shows, or the initials of your name once you change it. A color that reads well on white is often too dark on black: give one per mode, `{ "light": "#…", "dark": "#…" }`.
3. Start the demo again. A wrong value is said in one line at the start, and by `npm run check`.

### Hide or reorder sections

> In the sidebar, put Analytics first and hide Reading.

Change `sections` in `customize.json`. A section that is not listed is hidden, including one that a later version of the project adds.

### Add a theme

> Make a theme: [describe the look, or paste your colors and font].

1. Copy `public/themes/ghz.css` to `public/themes/<name>.css`. Keep every variable, in both parts: the light one, then `html[data-theme='dark']`.
2. Set `"theme": "<name>"` in `customize.json`. Each browser can also pick a theme in Settings, Appearance; its choice wins.

### Move, resize or remove cards

> On the Analytics page, put the countries before the sources.

Change `blocks` in `public/ui/tabs/<section>.js`, and nothing else.

### Add a card to the overview

> Add a card to the overview of a project that shows [what].

1. Find the data. `public/ui/tabs/overview.js` fetches `deploys` (the project, in the format of `docs/deploys.md`) and `week` (the report of `lib/reports/overview.mjs` over 7 days, only when the site has visits). For anything else, add a name and its address to `data()`.
2. Put the words in `public/ui/words.js`, for example `topPages: { title: 'Most viewed pages this week' }`.
3. Write the card in a new file of `public/ui/blocks/`:

   ```js
   // The three most viewed pages of the last 7 days (overview report).
   import { T } from '../words.js';
   import { esc, n } from '../kit.js';
   import { card } from '../bricks/card.js';
   import { kpi, kpiGrid } from '../bricks/kpi.js';

   export const topPages = {
     id: 'top-pages',
     view: (d) => (!d.pages.length ? '' : card({
       title: T.topPages.title,
       body: kpiGrid(d.pages.slice(0, 3).map((p) => kpi({ label: esc(p.label), value: n(p.views) }))),
     })),
   };
   ```

4. In `public/ui/tabs/overview.js`, import it and add `part('week', topPages)` to `blocks`, where it should show.

### Add a section to the sidebar

> Add a section "[name]" that shows [what].

1. Choose its key, one lowercase word, for example `links`. The same key names everything below.
2. Get the numbers. If no report has them (the overview has the links that leave the site, this example has them all), write `lib/reports/links.mjs` and list it in `lib/reports/index.mjs`. It is then served at `/api/sites/:id/links` for the dashboard. The tables are in `lib/db.mjs`: `events` has one row per page view, click and goal, told apart by `kind`.

   ```js
   // Report "links": what visitors click, most clicked first.
   import { period } from '../time.mjs';

   export default function links(db, site, query) {
     const { from, to } = period(query, site);
     return db.all(
       `SELECT ref AS target, MAX(text) AS label, COUNT(*) AS clicks FROM events
        WHERE site = ? AND kind = 'click' AND ts >= ? AND ts < ? GROUP BY ref ORDER BY clicks DESC LIMIT 200`,
       site.id, from, to,
     );
   }
   ```

3. Write its cards in `public/ui/blocks/links.js`, and their words in `public/ui/words.js`, for example `links: { title: 'Clicked links', link: 'Link', target: 'Goes to', clicks: 'Clicks' }`.

   ```js
   // What visitors click (links report).
   import { T } from '../words.js';
   import { n } from '../kit.js';
   import { card } from '../bricks/card.js';
   import { table, shareOf } from '../bricks/table.js';

   export const clickedLinks = {
     id: 'clicked-links',
     view: (rows) => card({
       title: T.links.title,
       body: table({ rows, empty: T.none, columns: [
         { label: T.links.link, bar: shareOf(rows, 'clicks'), text: (r) => r.label || r.target },
         { label: T.links.target, text: (r) => r.target },
         { label: T.links.clicks, right: true, text: (r) => n(r.clicks) },
       ] }),
     }),
   };
   ```

4. Write `public/ui/tabs/links.js`:

   ```js
   // "Links": what visitors click.
   import { T } from '../words.js';
   import { clickedLinks } from '../blocks/links.js';

   export default {
     key: 'links',
     label: T.tabs.links,
     needs: 'visits',
     data: (site, query) => `/api/sites/${site.id}/links?${query}`,
     blocks: [clickedLinks],
   };
   ```

5. Import it in `public/ui/tabs/index.js` and put it in one of the `groups`.
6. Add its label under `tabs` in `public/ui/words.js`, and its icon under the same key in `public/ui/bricks/icon.js` (the path of a 24 by 24 line drawing).
7. When it needs data that some sites do not have, add a line to `sections()` in `lib/projects.mjs` and name it in `needs`. Otherwise use `visits`, `deploys` or `site`.
8. Add the key to `sections` in `customize.example.json`, and in `customize.json` when it has that field.
9. If the demo has no such data, add some in `scripts/demo.mjs`: `tests/ui.test.mjs` draws every section with the demo data.
10. Test the report in `tests/server.test.mjs`: send hits to `/e`, then read it. Add the key to `SECTIONS` in `tests/dashboard.browser.mjs`, which opens every section at every width.
11. Add a line to the table "Which page reads what" above, and one to `docs/dashboard.md`.

### Add a key figure

> Add "[figure]" to the figures of the Analytics page.

1. Compute it in `kpis()` in `lib/reports/overview.mjs`. It takes what `visitsIn()` counted for the period, and what `totalsIn()` counted for the one before: both read the table `visits`. For a figure of that table, add your count to both. For one that comes from `events`, ask for it inside `kpis()`, which runs for each of the two periods.
2. Add its label under `kpi` in `public/ui/words.js`.
3. To give it a place in the large panel with its line in the chart, compute it for each step of `series` too, then add it to `FIGURES` in `public/ui/blocks/traffic-chart.js`. For the row of figures of the overview or of Reading, add its format to `FORMAT` in `public/ui/blocks/kpis.js` (`true` in second place when lower is better), and its key to one of the lists at the end of that file.

### Track a new kind of event

> Track [event].

1. Try without code first: `ghza('goal', 'name', { … })` in the page, or `data-ghza-goal="name"` on a button, records a goal. Goals show in Analytics.
2. For an event the tracker must see by itself, send it from `public/t.js` with a new kind: `send('mykind', { … })`.
3. Add a function with that name to `kinds` in `lib/collect/kinds.mjs`. Clean every value with `text()` or `number()`, and record it with `insertEvent`, all from `shared.mjs`. Store what is counted, never what a visitor typed or copied.
4. Read it in a report of `lib/reports/`, then show it with one of the recipes above.
5. Add a test in `tests/server.test.mjs` that sends the hit to `/e` and reads the report, and one in `tests/tracker.browser.mjs` that does the thing in a page, with and without consent.
6. When a visitor could mind it, add a line to `docs/privacy.md`.

### Add a column to a table

> In the list of pages, add a column that shows [what].

1. Find the block in `public/ui/blocks/` and the report it reads: "Which page reads what" says which one.
2. Add the field to the rows of that report, `null` where it is not known. The days imported from another tool do not have it.
3. Add a line to `columns` in the block, and its label in `public/ui/words.js`.
4. Look at the page with the demo: a column that shows a dash on every line reads a field that the report does not send. Then test the field in `tests/server.test.mjs`.

### Store something new

> Keep [what] for each [visit, order, site].

1. See if `data` of the table `events` is enough: `insertEvent` keeps up to 800 characters of JSON there, without a change to the database.
2. Otherwise add a step at the end of `STEPS` in `lib/db.mjs`: `ALTER TABLE ... ADD COLUMN ...` without `NOT NULL`, so that what was stored before reads as "not known". Add its number to the list in `tests/compat.test.mjs`.
3. A new table has a column `site`. It goes away with its site (`TABLES` in `routes/sites.mjs`), and its old rows with the old visits (`OLD` in `lib/keep.mjs`): `tests/data.test.mjs` fails until both are done, or until you write there that its rows say nothing about a visitor.
4. Say in `docs/privacy.md` what is kept and for how long.

### Import the history of another tool

> Import my history from [Plausible, Umami, Google Analytics].

Start from `lib/import/vercel.mjs`, which turns the answer of a service into rows, and `scripts/vercel.mjs`, which asks for it and gives the rows to `importHistory()`. The table `history` has one row per day and value, and the head of `lib/history.mjs` says which days count. A day that the other tool did not measure has no row. Read its export file rather than its API when it has one: the script then needs no key.

### Translate the dashboard

> Translate the dashboard into [language].

Change the values, never the keys, in `public/ui/words.js` and `lib/words.mjs`, and `LOCALE` in the first one for the numbers, dates and countries. Keep the names in `${...}`. Some tests look for English words: change what they expect in the same commit. The messages of the engine stay in English. In a copy of your own this is all: the project itself has one language.

### Send a summary somewhere

> Every Monday, send me the visitors of each site by [Telegram, email].

Do not add it to the server. Write a small program next to it, run by a timer, that reads `GET /api/summary` with `SUMMARY_TOKEN`: [docs/measure.md](docs/measure.md#read-the-figures-from-another-program). It goes on working when the dashboard is updated. To try it: `SUMMARY_TOKEN=only-for-the-demo-on-this-machine npm run demo`. On the server, a line of `cron` or a systemd timer runs it. If it stays in this repository, put its test in `tests/`, where `npm run check` finds it.

### Show something new from the server in the Deployments tab

> Show [what] in the Deployments tab.

1. Describe the field in `docs/deploys.md`, in the example and in the table. Unknown is `null`.
2. Let it through in the matching `clean…` function of `lib/deploys.mjs`. A field that is not listed there never reaches the browser.
3. Add it to `scripts/demo-deploys.mjs`, with a project where it is `null`.
4. Show it in `public/ui/blocks/deploys.js`. For a column, add a line to `columns` in `versions` and a word under `deploys.col`.
5. The engine must write the field: `dashboard.py` in `engine/sites/`.

### Recognise a new source

> Count visits from [site or app] as [channel].

1. Add its host to `HOSTS` in `lib/sources.mjs` and in `public/t.js`, which have the same list: the tracker finds the source, the server cleans it. An app whose browser gives no address goes in `APPS`, in both too.
2. Put its name in `SEARCH`, `SOCIAL` or `EMAIL` in `lib/sources.mjs`, or its visits count as "referral", and its readable name in `NAMES`.
3. Add a line to the test "sources" of `tests/server.test.mjs`.

### Add an address to the API

> Add an endpoint that [what].

1. Put it in the file of its area in `routes/`, with `route()` from `lib/http.mjs`. A new file is mounted in `server.mjs`.
2. Wrap it in `admin()` when the dashboard calls it, and test it with and without the session. Read the body with the `json()` it receives: the session is looked at again once the body is there.
3. When another program calls it (a payment service, the server of a site), it needs a secret of its own: a setting read in `server.mjs`, compared with `same()` from `lib/auth.mjs`, as in `routes/summary.mjs`. Refuse everything while the setting is empty. Add its name to the short ones in `server.mjs`, so that a secret that can be guessed opens nothing, and a line to the table of settings in `docs/dashboard.md`. What it stores follows "Store something new". The other program can name the visitor when your page gives it the id of the tracker, `localStorage.getItem('ghza-v')`: it is `null` before consent.
4. `tests/lessons.test.mjs` fails for a route that answers without a session until you write it in its list `OPEN`, with what protects it. From then on that test no longer looks at it, so write yours: the setting empty, a wrong secret, the secret of another address, and a session of the dashboard in place of the secret.

## Before a pull request

`npm run check` ends with "Good.", the README or the page in `docs/` says what changed for the person who runs it, `CHANGELOG.md` has a line under `## Unreleased` (add that heading at the top when it is not there), and the diff holds no name, address or key of yours: `npm run check:public` also looks for the words you list in `.private-words`, one per line, in a file git ignores.
