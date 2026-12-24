# The dashboard: what it shows, install it, set it up

Next to the engine, `sudo ./ghz-deploy/engine/install-dashboard deploy.example.com` does everything on this page. Its files are then in `/opt/dashboard`: the settings in `.env`, the database in `data`. After a change in `.env`, run `sudo ./ghz-deploy/engine/install-dashboard` again.

The rest is for the analytics without the engine, for another machine, or to look up a setting.

- [What it shows](#what-it-shows)
- [With Docker](#with-docker), or [without](#without-docker)
- [Settings](#settings)
- [Behind a proxy](#behind-a-proxy)
- [Update](#update)
- [Connect it to the engine](#connect-it-to-the-engine)

Other pages: [who can log in](login.md), [measure a site](measure.md), [privacy](privacy.md), [what it protects and what it does not](dashboard-security.md), [when something does not work](troubleshooting.md).

## What it shows

- Deployments: the version in production, a build while it runs, past versions with their build logs, the names of the environment variables, and the disk, memory and load of the server. When the last deployment failed, the page gives the reason and says whether the previous version still serves visitors.
- New project: pick one of your GitHub repos in a list, check its name, branch and domain, and the server prepares it. The page then gives the DNS record to add and the two commands left to type.
- Previews, when the engine makes some: each open pull request and each branch you chose, with its state, a link to open it behind a password, and the log of its build.
- What your apps write, live, in production and in each preview, if you let the server show it: with a filter, the copy each line comes from, and the values of your variables replaced by stars.
- Alerts, on Telegram, Discord, Slack, by email or to a program of yours, when a deployment fails and when it works again.
- Backups: one encrypted file each night, that the server itself cannot open, and a command that puts everything back.
- Redeploy, and roll back to an older version, with a button. A page says first what will happen to visitors. The log of a build shows line by line while it runs, then whether it is ready or why it failed.
- Visits: visitors, page views, visits, their length, bounce rate, pages, entry and exit pages, links followed, sources, channels, campaigns, countries, regions, cities, devices, browsers, systems and goals. The five figures at the top (visitors, page views, visits, length and bounce rate) are compared with the period before. AI assistants and the browsers inside social apps are recognised as sources.
- Reading: how long each page stays on screen, and how far down it is read.
- Speed: LCP, INP, CLS, FCP and TTFB measured in the browsers of visitors, at the 75th percentile, by page and by device.

A number that was not measured shows as "not measured", never as 0. A project shows only the sections it has data for.

## With Docker

These commands need Docker. The first one writes the settings in `.env`, which git ignores.

```sh
(umask 077; printf 'ADMIN_PASSWORD=%s\nSESSION_SECRET=%s\nTRUST_PROXY=%s\n' "$(openssl rand -base64 24)" "$(openssl rand -hex 32)" proxy > .env)
docker compose -f docker-compose.example.yml up -d --build
```

The password is made at random: it is on the first line of `.env`, which only you can read. The dashboard then answers on `127.0.0.1:8787` of that machine. Put a reverse proxy with HTTPS in front of it. With Caddy, this is the whole configuration (`encode` compresses, which makes the first page less than half as heavy):

```
deploy.example.com {
  encode zstd gzip
  reverse_proxy 127.0.0.1:8787
}
```

The dashboard and the script of the visits share that one address.

## Without Docker

```sh
export ADMIN_PASSWORD="$(openssl rand -base64 24)" SESSION_SECRET="$(openssl rand -hex 32)" TRUST_PROXY=proxy
echo "$ADMIN_PASSWORD"
node server.mjs
```

Keep the same `SESSION_SECRET` from one start to the next: a new one logs everybody out, and [the codes asked after the password](login.md#a-second-factor-for-the-password) can no longer be checked.

## Settings

| Variable | Default | |
| --- | --- | --- |
| `SESSION_SECRET` | none | signs the session cookie. Without it nobody can log in. Take the answer of `openssl rand -hex 32`: anyone who guesses it can log in, so with less than 32 characters nobody can log in either |
| `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`, `GITHUB_USERS` | none | log in with GitHub. See [Who can log in](login.md) |
| `ADMIN_PASSWORD` | none | log in with a password, and [a code](login.md#a-second-factor-for-the-password) if you want one |
| `TRUST_PROXY` | `none` | where the address of a visitor is read. See below |
| `HOST`, `PORT` | `127.0.0.1`, `8787` | |
| `DATABASE` | `data/analytics.db` | the SQLite file, made at the first start |
| `DATABASE_MAX_GB` | `10` | visits stop being counted when the database reaches this size, not counting what was erased |
| `DEPLOYS_DIR` | none | the folder of deployments. Without it, the dashboard shows analytics only |
| `REQUESTS_DIR` | none | the folder where the dashboard leaves requests for the engine. Without it, there is no button to import, redeploy or roll back |
| `SUMMARY_TOKEN` | none | opens `GET /api/summary`, [the figures for another program](measure.md#read-the-figures-from-another-program). With less than 32 characters it stays closed |

## Behind a proxy

`TRUST_PROXY` must match what is in front of the server:

| Value | When | Address of the visitor |
| --- | --- | --- |
| `none` | nothing in front | the one of the connection |
| `proxy` | one reverse proxy, such as Caddy, nginx or Traefik | the last entry of `X-Forwarded-For` |
| `cloudflare` | Cloudflare, by proxied DNS or a tunnel, when nothing else can reach this server | `CF-Connecting-IP` |
| `2` (or 3...) | that many proxies in a row. A Cloudflare tunnel, then Traefik: `2` | the second entry from the end of `X-Forwarded-For` |

Caddy and Traefik add the headers that the server reads. nginx has to be told, or everybody has the same address and the cookies are not kept to HTTPS:

```
location / {
  proxy_pass http://127.0.0.1:8787;
  proxy_set_header Host $host;
  proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
  proxy_set_header X-Forwarded-Proto $scheme;
  gzip on;
  gzip_types text/css text/javascript text/plain application/json;
}
```

With a tunnel, then a reverse proxy that other containers can reach too, take `2`: those containers can write any `CF-Connecting-IP`. The reverse proxy must believe only the tunnel (`forwardedHeaders.trustedIPs` in Traefik, as the engine sets it).

With a value that expects more than what is in front (`proxy` with nothing there, `2` with one proxy that adds to the header, `cloudflare` when someone can go around it), each request can say which address it comes from. The limits then stop nobody: neither the one on wrong passwords, nor the one on visits.

With a value that expects less, all visitors seem to come from one address. People without consent who use the same browser version count as one, visits above 600 hits a minute are dropped, and ten wrong passwords from anyone block the login for everybody for 15 minutes. The server writes a line in its log when it sees an address header that it was not told to read.

## Update

Next to the engine, `git -C ghz-deploy pull` then `sudo ./ghz-deploy/engine/install-dashboard`. It copies the database first, and puts the previous version back, with that copy, when the new one does not start.

Elsewhere: stop the server, copy the database file, take the new version, then start it again. The database is brought up to date at the start, and an older version may not read it afterwards. [versions.md](versions.md) has the commands, and how to go back.

## Connect it to the engine

`engine/install-dashboard` does all of this, except allowing the buttons. For a dashboard that you installed another way:

The engine writes what the dashboard shows in `/var/lib/sites/deploys`: set `DEPLOYS_DIR` to that folder. With Docker, uncomment the line in `docker-compose.example.yml` that mounts it, and set `DEPLOYS_DIR=/deploys`. The [backups](../engine/README.md#backups) of the engine can hold the database of the dashboard too: name its folder in `backups.also`.

To import a project, redeploy or roll back from the dashboard, also give it the folder where the engine takes requests, `/var/lib/sites-requests`: set `REQUESTS_DIR` to it. With Docker, uncomment its line in `docker-compose.example.yml` and set `REQUESTS_DIR=/requests`. The dashboard needs to write in that folder and nowhere else on the server. The engine takes no request until its own configuration allows each kind by name (`new`, `redeploy`, `rollback`, `logs`), and the dashboard only shows the buttons of the ones it allows.

With the same folder, the dashboard can show what your apps write: allow `logs` in the configuration of the engine, and each project gets the section "Runtime logs" (when your `customize.json` has `sections`, add `"runtime"` to it). What an app writes often holds personal data: read [what each one opens](../engine/README.md#what-the-buttons-open) first.

The list of repos comes from the GitHub App of the engine. A repo that you just gave to it shows within 10 minutes.

You can use another tool to deploy, if it writes a folder in the format of [deploys.md](deploys.md).
