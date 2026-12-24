# GHZ Deploy

GHZ Deploy puts your websites online on one server that you rent. Merge a pull request on GitHub: the server builds it, checks the pages, and goes back to the previous version if something is wrong. One dashboard shows the deployments, the logs and the visits of all your sites.

It is what Vercel does for a site, on a machine of yours. The code is small enough to read, and laid out so that [a coding agent can change it](#build-on-it-with-a-coding-agent): take it as it is, or as a base for your own. No npm package, no pip package, no build step.

It was published once, and nobody maintains it: no fix will come, and nobody answers questions here. Fork it, and carry on from your copy. Before you put it on a server, read [what stays yours to update](SECURITY.md#what-stays-yours-to-update).

![The first page: every project, its last deployment and its visitors](docs/screenshots/projects.png)

- [Try it](#try-it) in a minute, on your computer
- [What it does](#what-it-does)
- [Is it for you](#is-it-for-you)
- [How it fits together](#how-it-fits-together)
- [Install it on a server](#install-it-on-a-server)
- [Build on it with a coding agent](#build-on-it-with-a-coding-agent)
- [Not tried yet, and known limits](#not-tried-yet-and-known-limits)
- [Documentation](#documentation)

## Try it

You need Node 22.13 or later, and nothing else.

```sh
git clone https://github.com/i-ghz/ghz-deploy.git ghz-deploy
cd ghz-deploy
npm run demo
```

Open http://127.0.0.1:8787 and log in with the password `demo`. The sites, visits and deployments are made up, and so are the answers of the buttons.

## What it does

- Deployments: each merged pull request goes online by itself. The new version is built and checked aside, then takes the place of the one in service. If it fails, visitors keep the previous version and the dashboard says why.
- Roll back or redeploy with a command, or with a button once you allow it.
- Previews: each open pull request at its own address, behind a password, with nothing of production in it.
- Logs: the build line by line while it runs, and what your apps write, with the values of your variables hidden.
- Alerts on Telegram, Discord, Slack, by email or to a program of yours, when a deployment fails and when it works again.
- Backups: one encrypted file each night, that the server itself cannot open.
- Analytics that set no cookie, and can wait for a yes before they keep anything in the browser: visitors, page views, sources, campaigns, pages, countries, devices, goals, speed and reading time.

A number that was not measured shows as "not measured", never as 0. [docs/dashboard.md](docs/dashboard.md#what-it-shows) describes each page.

| The deployments and previews of a project | Its visits |
| --- | --- |
| ![The deployments of a project](docs/screenshots/deployments.png) | ![The Analytics page of a project](docs/screenshots/analytics.png) |
| How its pages are read, light theme | On a phone |
| ![The Reading page in the light theme](docs/screenshots/reading-light.png) | <img src="docs/screenshots/phone.png" alt="The Analytics page on a phone" width="260"> |

## Is it for you

| | GHZ Deploy | Coolify, Dokploy | Vercel |
| --- | --- | --- | --- |
| Where your sites run | one Ubuntu server of yours | one or several servers of yours | their network, in many regions |
| What it runs | websites: Next.js, Node, static, or a Dockerfile | that, databases, and hundreds of ready-made apps | websites and functions |
| How you deploy | you merge a pull request on GitHub | a push, on several Git hosts | a push, on several Git hosts |
| Previews of pull requests | yes, behind a password | yes | yes |
| Visits and speed of the sites | included | with another app | visits and speed, billed by use |
| People | everybody who logs in can do everything | teams | teams |
| What you look after | the server and its updates | the server and its updates | nothing |

Take something else if you need several servers, a database made with a click, roles for a team, or GitLab. Take this one if you have a few websites on GitHub, one server, and want to know what the machine does.

## How it fits together

```
 GitHub                 your server
                       +-----------------------------------------------------------+
 a merged    --------> | engine            builds, checks, switches, goes back     |
 pull request          |   |  ^                     |                              |
                       |   |  | requests            v                              |
                       |   |  | (buttons)      your sites  <---  Traefik  <--------+---  visitors
                       |   v  |                (Docker)                            |        |
                       | dashboard  <----------------------------------------------+--------+
 you         --------> |   |                 visits, from a small script (t.js)    |
                       |   v                                                       |
 a program   --------> | /api/summary        one SQLite file                       |
 of yours              +-----------------------------------------------------------+
```

- The engine, in [engine/](engine/README.md), is a command named `sites`. It is written in Python with the standard library, and run by root and by timers. Only the engine talks to Docker and GitHub.
- The dashboard, at the root of this repository, is one Node process with one SQLite file. It reads a folder that the engine writes. It cannot run a command, and it never sees the value of a variable.

Each one works without the other: the analytics with another way to deploy, or the engine from the terminal alone.

## Install it on a server

You need a server with Ubuntu 24.04, a domain, and a site on GitHub. Your sites are built on that server: count 3 GB of memory and 20 GB of disk for a few small ones. On the server:

```sh
git clone https://github.com/i-ghz/ghz-deploy.git ghz-deploy
sudo ./ghz-deploy/engine/install.sh direct
sudo ./ghz-deploy/engine/install-dashboard deploy.example.com
```

1. The first script says what it will do and asks before the first change. `direct` opens ports 80 and 443. With `tunnel`, visitors come through a Cloudflare tunnel and no port is open. On a server that already runs something, it stops and says how to go on. To see what it would do without changing anything, add `--dry-run`.
2. The second one puts the dashboard online at `deploy.example.com`, which must point to the server, and says how to read its password.
3. Add your first site with `sudo sites new shop me/shop www.example.com`, then put it online with `sudo sites start shop`. A private repo needs a key first: [connect GitHub once](engine/README.md#connect-github-once) for all of them.

`direct` has not been tried with a real certificate yet. If none comes, `sudo sites doctor` says what it sees and what to type.

Everything that opens something is off until you turn it on: the buttons of the dashboard, the previews, the alerts, the backups. [engine/README.md](engine/README.md) has each of them, and the commands of every day. [docs/versions.md](docs/versions.md) says how to update, go back, or remove everything.

## Build on it with a coding agent

Open the folder in Claude Code, Codex, Cursor or another agent, and ask:

> Add a card to the overview that shows the three most viewed pages of the week.

The agent finds the recipe in [AGENTS.md](AGENTS.md): one new file of 13 lines, one line in the page, one line for the words. `npm run demo` shows the result, and `npm run check` says whether something broke, and where.

What the agent has to work with:

- [AGENTS.md](AGENTS.md) for the dashboard and the tracker: a map of the files, the rules that must stay true, and a recipe for each common change
- [engine/AGENTS.md](engine/AGENTS.md) for the engine, in the same form
- [two skills](.claude/skills) that lead Claude Code to the right recipe: change the dashboard, extend the engine
- `npm run check`: every test, the syntax, and a search for keys and private details, in one command that ends with "Good." or with what to correct
- `npm run demo`: every page with made-up data, so nothing touches a real server

| Ask for | What changes |
| --- | --- |
| "Call it Harbor, with the initials HB and a green accent." | `customize.json`, no code |
| "Make a theme in dark blue and white with sharp corners." | one CSS file of variables |
| "Add a section Links that shows what visitors click." | one report, one card, one page, their tests |
| "Count the sales that my payment page reports, and show them by source." | one table, one address with its own secret, one card, their tests |
| "Count when someone copies text, without keeping the text." | the tracker, and one function that stores it |
| "Send the alerts to Mattermost." | one function and its settings, in the engine |
| "Before a version goes live, check that /login answers in less than a second." | one setting and one check, in the engine |
| "Import my history from Plausible." | one importer, that reads the file Plausible exports |

We gave these documents to two agents that knew nothing else of the project, and asked them for the rows about links, sales, copied text, Mattermost and /login, and for a small program that writes a weekly message with the visitors of each site. All six worked, with their tests, and what the documents did not say was then added to them. Mattermost was tried against a made-up server only, and /login with the tests only, not on a server.

You can also build next to it, without changing its code:

- [`GET /api/summary`](docs/measure.md#read-the-figures-from-another-program): the figures of every site in one answer, for a control panel or a weekly message.
- [docs/deploys.md](docs/deploys.md): the folder that the engine writes. Another tool can read it, or write it in place of the engine.
- [A webhook](engine/README.md#what-a-webhook-gets) for each failed deployment, and a script of yours [before each switch](engine/README.md#how-a-deployment-works).

[docs/versions.md](docs/versions.md#what-you-can-build-on) says what stays the same from one version to the next.

## Not tried yet, and known limits

The tests run on a computer, with made-up data. The engine was also used in a machine with Ubuntu 24.04 made for that: installing it, putting Node and Next.js sites online, previews, a rollback, a restart in the middle of its work, alerts, the logs of the apps, the second factor and its emergency command, the restore of a site and of a dashboard that were lost, and an update to a dashboard that does not start.

These parts have tests, and were not tried yet:

- `direct` mode with a certificate from Let's Encrypt. When one does not come, `sudo sites doctor` says what it sees.
- A GitHub App on a server that was just installed.
- Alerts with real Telegram, Discord, Slack and email accounts. `sudo sites alerts test` sends one: do it before you count on them.
- Restoring everything on a new server, and sending the backups elsewhere with `after-backup`. Try both before the day you need them: [Backups](engine/README.md#backups).
- The check on the machines of GitHub (`.github/workflows/check.yml`). The tests were run on a Mac.
- The dashboard and the script of the visits in Safari and Firefox: the tests use Chromium.
- The previews of a site whose build reads a folder of the server.

Limits to know before you choose this project:

- About 2,000 page views a minute for one site: the dashboard takes 6,000 hits, and a page read to the end sends about three. The ones above are not counted, and the first page says so.
- About a million visitors in the period of the overview. Past that it gives an error: choose a shorter period.
- One server, and one process with one SQLite file for the visits. There are no roles: everyone who logs in can change everything.
- Other apps on this server reach every site through the proxy, without passing Cloudflare's Access, firewall or limits. A site that must stay closed to them needs a login of its own.
- With more than about 110 sites, the engine takes over a minute to look for merged pull requests, and they wait a little longer.

The others are in [what the dashboard does not protect](docs/dashboard-security.md) and [the limits of the engine](engine/README.md#limits).

## Documentation

| | |
| --- | --- |
| [engine/README.md](engine/README.md) | install, add a site, previews, alerts, backups, security, limits |
| [docs/dashboard.md](docs/dashboard.md) | what each page shows, its settings, a proxy in front, running it alone |
| [docs/login.md](docs/login.md) | log in with GitHub or a password, and a second factor |
| [docs/measure.md](docs/measure.md) | the script of your pages, goals, consent, history from Vercel, the figures for another program |
| [docs/privacy.md](docs/privacy.md) | what is kept about a visitor, and for how long |
| [docs/dashboard-security.md](docs/dashboard-security.md) | what the dashboard protects, and what it does not |
| [docs/troubleshooting.md](docs/troubleshooting.md) | when something does not work |
| [docs/versions.md](docs/versions.md) | update, go back, what you can rely on |

What must stay safe in your copy, and what you have to update yourself: [SECURITY.md](SECURITY.md). How to change it: [CONTRIBUTING.md](CONTRIBUTING.md).

[MIT](LICENSE) license.
