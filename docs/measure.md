# Measure a site

- [Bring your history from Vercel Web Analytics](#bring-your-history-from-vercel-web-analytics)
- [Read the figures from another program](#read-the-figures-from-another-program)

Add the site in the dashboard, then copy the tag from its Settings into the `<head>` of its pages:

```html
<script defer data-site="SITE_ID" src="https://deploy.example.com/t.js"></script>
```

| Attribute | |
| --- | --- |
| `data-consent="required"` | write nothing on the device before consent. Visits are counted without an id that lasts |
| `data-consent="strict"` | the same, and send nothing before consent either |
| `data-consent-key="key"` | the localStorage key of your own banner (`"granted"` or `"denied"`, `true` or `false`, or `{ "choice": "granted" }`). It is read at each hit |
| `data-consent-event="name"` | the window event of your banner (`detail: "granted"` or `"denied"`). Without a key, the answer is kept under `ghza-consent` |
| `data-exclude="/admin,/account"` | paths that are not measured, with everything that starts the same way |
| `data-local` | also measure a page opened on `localhost`, `127.0.0.1` or a `.local` name, which are left out otherwise |

A key or an event is enough: without `data-consent`, it means `required`.

From your pages:

```js
ghza('goal', 'signup', { plan: 'pro' })     // the visitor did something you count
ghza('consent', true)                       // or false: the ids are forgotten
```

`ghza` exists once `t.js` is loaded, and never when an ad blocker stops it. This line, before the tag, keeps your own code from failing then. What it receives early is counted when the script arrives:

```html
<script>window.ghza = window.ghza || function () { (ghza.q = ghza.q || []).push(arguments); };</script>
```

An element with `data-ghza-goal="name"` records a goal when it is clicked. Goals show in Analytics, with the sources that brought the most people to each one. The details (`{ plan: 'pro' }`) are kept in the database, in `data` of the table `events`: no page shows them, they are there for a card of your own.

The source of a visit is read on its first page: `utm_source`, then the site the link was on, then the app whose browser it is. `utm_medium` and `utm_campaign` show under Campaigns. A link with `rel="noreferrer"` hides where it was, and the visit counts as direct.

Settings also holds the readable names of pages, the pages to leave out, and how long the visits are kept.

## Bring your history from Vercel Web Analytics

This needs an account there.

```sh
node scripts/vercel.mjs list
node scripts/vercel.mjs export my-project
node scripts/vercel.mjs import vercel-export/my-project SITE_ID
```

With the engine or with Docker, the database is in the container, and so is the script. Export on your computer, copy the folder `vercel-export` to the server, then:

```sh
tar -c -C vercel-export my-project | sudo docker exec -i ghz-dashboard tar -x -C /tmp
sudo docker exec ghz-dashboard node scripts/vercel.mjs import /tmp/my-project SITE_ID
```

`ghz-dashboard` is the container that `engine/install-dashboard` makes. `docker ps` gives the name of yours otherwise. Without Docker, `DATABASE` says which file, `data/analytics.db` if it is not set. The script uses `VERCEL_TOKEN`, or the login of the Vercel command line. It imports visitors, page views and, when Vercel gives them, bounces, by day, and the list of deployments with their branch: they stay readable under Deployments, after the ones of this server. Vercel answers for the last 366 days at most, so export before you close your account. Days after this server started measuring the site are left out, so none counts twice.

## Read the figures from another program

`GET /api/summary` gives every site in one answer, for a control panel or a message you send yourself. Put a random text of 32 characters or more in the setting `SUMMARY_TOKEN` (`openssl rand -hex 32` makes one), then:

```sh
curl -H "Authorization: Bearer $SUMMARY_TOKEN" "https://deploy.example.com/api/summary?days=7"
```

```json
{
  "generatedAt": 1798106400000,
  "sites": [
    {
      "id": "a1b2c3d4e5f6", "name": "Shop", "domain": "www.example.com",
      "online": 6,
      "today": { "visitors": 80 },
      "period": { "days": 7, "visitors": 1600, "previousVisitors": 1401 },
      "sources": [{ "source": "google", "channel": "search", "visitors": 449 }],
      "pages": [{ "path": "/", "label": "Home", "views": 752, "visitors": 642, "avgTime": 34566, "avgDepth": 63, "readThrough": 0.38, "entries": 573, "fromSearch": 160, "fromAi": 24 }]
    }
  ]
}
```

`days` goes from 1 to 90. The period is that many times 24 hours, up to now, while the dashboard counts whole dates in the time zone of the site: the two are close, not equal. The days you imported are part of it. `online` is the last 5 minutes. `avgTime` is in milliseconds, `avgDepth` in percent of the page, and `readThrough` is the share of the views that went past three quarters of it. A value that was not measured is `null`: the visitors of a period that ended before the first visit, for instance. There are at most 8 sources and 200 pages for each site.

With a shorter token, the address stays closed. The token only reads this address, and the answer names nobody.
