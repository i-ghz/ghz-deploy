# Working on the deployment engine with an AI agent

For coding agents and for the people who drive them. Read this, then the files you are about to change. What the engine does for its
user is in [README.md](README.md). The rest of the repository (analytics, dashboard) has its own `AGENTS.md` at the root.

## The engine in one minute

A command, `sites`, run by root on one server, by a person or by timers: production, previews, dashboard, backups. No service, no database, no dependency: Python 3 standard library
and bash. State is a few JSON files. Docker, git and Traefik do the heavy work.

One more timer and a folder that systemd watches start `sites requests`, for what is asked on the dashboard. It reads nothing until a person allows it in the config.

One module has one job, and only `sites/docker.py` calls Docker. Decisions (which commit, which release, what the dashboard shows) are functions
that take lists and return values, so they are tested without a server.

```
install-dashboard        puts the dashboard online next to the engine, or updates it, from the templates in dashboard/
install.sh               installs or updates. Detects a server that already runs something. --dry-run goes through the same code
bin/sites                the command: calls sites/cli.py
bin/sites-firewall       between containers, the Internet and the server (tunnel and direct modes)
sites/
  cli.py                 one function per subcommand, and the arguments
  config.py              DEFAULTS and SITE (every setting, with a comment), checks, names and paths of a site
  branch.py              from GitHub to a deployment: start, poll, redeploy, accept, what blocks
  merges.py              the rule: which commits may be deployed
  github.py              the GitHub App: its key, the token that reads the repos, the list of them
  source.py              git: fetch, signatures, copy the files of one commit, links that leave the repo
  deploy.py              one deployment: build, try aside, switch, check, go back. Rollback. Cleaning
  previews.py            the versions that are not in production: which ones exist, their variables, their password, their end
  outside.py             a folder of this server that previews may read: looks for a reason to say no. Reads only
  adopt.py               take charge of a container that another tool started
  releases.py            ids, the release to go back to, the ones to keep. Pure lists
  docker.py              every call to Docker
  proxy.py               route files of Traefik, and those of someone else. The route of a site is the record of which containers are in service
  check.py               asks for the pages like a visitor
  envfiles.py            runtime.env and build.env: names, values, edit with a way back
  logs.py                hides values in a build log, cuts it, shows it while it is written
  times.py               how long each step took, read in the build log
  dashboard.py           state.json, the contract of docs/deploys.md
                         and repos.json, the repos a person can import
  requests.py            what the dashboard asks for: reads its folder like a stranger's, refuses, or does it in a process of its own
  applogs.py             what an app writes, for the dashboard: which logs a page shows now, one process that follows them, what is hidden
  status.py              the same facts as text
  events.py              what the journal says when a deployment ends, a commit is refused or a backup fails
  alerts.py              what a person is told, once when it starts and once when it is over: from the state of the sites, never from the process that deploys
  notify.py              Telegram, Discord, Slack, email, webhook: their settings, how a message is written for each, and why it did not leave
  newsite.py             a new site from a template
                         detect(): what a repo is, from the names and content of its files. Pure
  move.py                sites export and import: the sites on another server, without their secrets
  backup.py              one encrypted file with what the server would lose: what goes in, how the files of a stranger are read, how many stay
                         sqlitecopy.py copies one SQLite database, in a process of its own that is not root
  removal.py             sites remove: what leaves and in which order, what stays. The config forgets the site last, so a cut can go on
  restore.py             puts it back: opens the file, checks every line, asks, takes out next to its place, renames. Undone if it fails
  doctor.py              what is wrong on this server and what to type. Reads only, and must answer when the rest does not work
  store.py               JSON written in one move, the lock of a site, its state and history
  shell.py  errors.py    run a command; the two errors raised on purpose
templates/               one folder per kind of app, and the route files (route-copies.yml: a site with several copies; route-preview.yml: a preview)
proxy/tunnel, direct     Traefik, its settings, the middlewares shared by the sites
tunnel/                  cloudflared
system/                  systemd units, Docker settings, the first config of each mode
github/                  GitHub's signing key and SSH host keys
tests/                   support.py holds the fakes, backups.py those of the backups; run.py runs every file at the same time
```

## See your change

```sh
npm run test:engine                       # must pass
python3 engine/tests/test_deploy.py -v    # one file
engine/bin/sites --help
engine/install.sh tunnel --dry-run        # changes nothing. On Ubuntu only: it looks at the ports and the packages of the machine
```

Nothing here starts Docker. If you change `docker.py`, a template, `proxy/` or `bin/sites-firewall`, say in your report that it was not
tried on a server, and what to look at there.

## What must stay true

1. **Visitors keep a working site.** Whatever fails, at any moment, the release before stays or comes back. What a switch changes is added to `undo` in
   `deploy.py`, before or right after it changes.
   With several copies, `proxy.serving(site)` says which containers are in service, and `Docker.leave` stops the others. Never call it before the
   proxy said that it read the route (`_clean` does both): Traefik keeps its old routes in silence when any file of its folder is wrong.
2. **Only merged pull requests go in production by themselves.** When GitHub does not answer, nothing is decided: the error goes up and the next minute tries again.
   It never becomes a refusal or an approval.
3. **The key of the GitHub App never leaves `github.py`**, and its token only goes to the git commands that ask GitHub something, through their environment.
   **Values of env files never leave `envfiles.py`**, except to be hidden in `logs.py` and `applogs.py`. Never in a command line, `state.json`, a log, an event or an
   error shown on the dashboard. Reasons written in the history go through `logs.clean`.
   **Values of `alerts.conf` never leave `notify.py`**, except to the service they are for. The text of an exception may hold an address: say `why(e)`, never `{e}`.
4. **Words from a repo are text.** Titles, branches, file names: arguments in a list, never a shell, and `shell.printable` before a terminal sees them.
5. **Nothing of someone else is replaced without being asked.** `install.sh` stops before its first change on a server that runs something. A route file
   without our first line is only replaced by `--take-over` or `adopt`, with a copy.
6. **Two tools never deploy one site.** `branch.py` stops when the release in service is not in the history.
7. **`docs/deploys.md` is a contract.** Field names of `state.json` are fixed, times are milliseconds, an unknown value is `null`. After a rollback `current` is
   the id of the `restored` line. A change goes in the document, `dashboard.py` and `contract_errors` in `tests/support.py`, together, with a new version.
8. **Files are written in one move** (`store.write_text`): a reader never sees half of one.
9. **A site has no more rights than it needs.** Not root, read-only, no capability, limits, its own network, no port, no Docker socket.
10. **Ubuntu 24.04, Python standard library, bash.** No dependency.
11. **Nothing about one person's server** in this folder: no name, address, domain or token. It goes in `/etc/sites/config.json`.
12. **What the dashboard asks for is written by a stranger.** `requests.py` reads it as if someone had taken over its container: no link followed, the file removed before
    anything is done, every field checked before it is used or repeated. It is off by default, never starts a site for the first time, never receives a
    value of a variable, and reading it asks GitHub nothing: a flood would use up what GitHub allows the app. A new kind of request is a new right: it gets its own name in `requests.allow`, and a
    line in "What the buttons open" of the README.
13. **A cache changes how long a build takes, never what it gives.** It belongs to one site, it is dropped when `build.env` changes, and it never enters an image.
14. **A preview gets nothing of production.** It runs code that nobody merged. `docker.preview_config` copies a short list of keys from the compose file of the site: a new key
    is a new right, so ask first what someone with a branch could do with it. No variable, volume, secret, network, clone, image name or build cache is shared. Nothing in
    `previews.py` writes the state, the route or the container of the site. Only the tip of a branch of the repo is built, never a fork, and no preview is shown without the password.
    An extra context of its build is a folder of its own commit, or an image that opens nothing new. `docker.preview_contexts` decides, when the compose file is written and again
    when the command is made, and refuses what it does not know. The one exception is a folder that root allowed with `sites previews <site> allow`: `outside.look` judges it each
    time, `preview_volumes` mounts it read-only, and `leave_closed` removes the previews that read it when it closes. The dashboard cannot allow one, no refusal shows a path of the
    server, and `move.arriving` drops the list from what comes from elsewhere.
15. **Whatever holds the lock of a site sends nothing.** `alerts.tell` runs in `sites report`, after the fact, with a limit for the whole. A new trouble is a line of the state that says when it is over.
    Words of a stranger go through `notify.line`, and never in the first line of a piece of news: it is the subject of the email, and all that is left when a service refuses the rest.
16. **What a backup reads and what a restore reads are both written by a stranger.** Root reads the files of the apps: `backup.py` opens each one from its folder, never through a link, and only what it listed.
    What one app does in its volume must never end the backup of the others, nor make an archive that a restore refuses: a name goes in once, and what cannot be read well is said.
    An archive proves nothing about who made it: `restore.py` refuses any line that `sites backup` does not write, before one file is written, and starts no site it brings. gpg is never piped into anything:
    the whole file is opened first, and its exit code says if it is good. The private key is never asked for. No site is stopped for a backup, and the last good one never leaves before a newer one is whole. A `--replace` that was cut is undone by `settle()`, from the `restoring` of the state.

Use the words of the code: a *release* is one build, a *site* one entry of the config, *aside* is before the switch, *in service* is what visitors get.
Comments say why. Messages say what happened, then what to type.

## Recipes

Each one is a prompt you can give your agent as is.

### Send the alerts to another service

> Send the alerts to [ntfy, Matrix, Teams]. In `engine/sites/notify.py`: its settings in `SHAPES`, `NEEDS` and `HEAD`, all starting with the name of the service, and one function in `SEND` that uses `ask`. `sites alerts` lists the services from there. Find out how
> it writes text without reading Markdown, HTML or a mention in it, and escape what it needs. For a service that people host themselves, read its address with `address()`; for one with a fixed address, a test replaces its entry of `SHAPES`. Test it in `engine/tests/test_alerts.py` with the hostile title of `Strangers`.
> Add it to the table of `engine/README.md`, and wherever the services are named: look for `Slack` in `README.md`, `docs/dashboard.md` and this file.

### Tell about something else

> Tell when [a certificate ends soon, the disk is nearly full]. Write it where it is found in a file under `/var/lib/sites`, and remove it when it is over. Read it in `facts()` of `engine/sites/alerts.py`, with a mark that stays
> the same as long as it is the same trouble, and give it its sentences in `words()`: one for the start, one for the end. Test that it is said once, then once more when it is over.

### Add a template for another framework

> Add a template for [Astro, Nuxt, a static site]. Make a folder in `engine/templates/` from the `nextjs` one: `site.json` with the port and what to check, a
> `Dockerfile` with a HEALTHCHECK, `Dockerfile.dockerignore`, and `compose.yml`. Keep the user, `read_only`, `cap_drop`, `security_opt`, the limits and the network: `test_every_template` checks
> them. List in `tmpfs` the folders the framework writes in while running. `build.env` stays a build secret, never an ARG.
> Name the stage that installs `deps` and the one that compiles `build`: `engine/sites/times.py` counts their time under these names.

### Keep 10 releases

> No code: set `"releases": { "keep": 10 }` in `/etc/sites/config.json`. Each release keeps one image on the disk.

### Check something else before a version goes live

> Before a release goes in service, also check [a login page, a JSON answer, a response time]. Add a setting to `check` in `SITE` (`engine/sites/config.py`), read it in
> `problems_of` in `engine/sites/check.py`, and return a sentence that starts with the path. Test it in `engine/tests/test_check.py`.

A setting is a text, a whole number, true or false, or a list of texts. When it is a list of pages, add it where `Site` checks that `check.pages` start with `/`.

The check then runs aside, in service, after a rollback and with `sites check`. A site that writes in a volume or has several services is not started aside: a check that fails there puts the previous
version back once visitors have seen the new one. Previews get it too, unless `Preview` in `config.py` empties it, as it does for `sitemap`.

`Visitor.get` tries a page four times, and the pages are asked several at once: to measure a time, ask for the page alone, with `tries=1`.

### Copy the database before each deployment

> No code: write an executable `/opt/sites/<site>/before-switch`. It runs after the build and before the switch, and stops the deployment if it fails.

### Give more memory to one site

> No code: change `mem_limit` in `/opt/sites/<site>/compose.yml`, then `sites redeploy <site>`.

### Add a subcommand

> Add `sites [name]` that [what]. One function `cmd_[name](tools, args)` in `engine/sites/cli.py` and one line in `parser()`. The work goes in the module that has that job. Take `lock(site)` if it
> changes something. Raise `UserError` with what to type next. Add it to the list in `engine/README.md` and to `engine/tests/test_cli.py`.

### Write the address of a preview on its pull request

> Not a small change: today this server can write nothing on GitHub, and the README says so. Make it a setting that is off by default, ask for the permission "Pull requests: write" only
> then, and say in the README what someone who takes the key could do with it. One comment for each pull request, changed in place, with the address and never the password.

## Before you open a pull request

`npm run check` ends with "Good.", a new rule has a test that fails without it, `engine/README.md` says what changed for the user, `CHANGELOG.md` has a line under `## Unreleased`, and your report says what was not tried on a server.
