# GHZ Deploy: the engine

Deploys websites from GitHub on one Ubuntu server. You merge a pull request, the server builds it next to the version that
runs, checks every page, puts it in service, checks again, and goes back by itself if something is wrong.

It is one command, `sites`, written in Python 3 (standard library only) and bash. There is no service to keep running: a
timer looks at GitHub every minute, so no webhook and no open port are needed. The dashboard is optional and only reads
a folder that this engine writes ([docs/deploys.md](../docs/deploys.md)).
If you allow it, a person can also [import, redeploy and roll back](#buttons-on-the-dashboard) from it.

To change the engine with a coding agent, start with [AGENTS.md](AGENTS.md).

## Install

You need a server with Ubuntu 24.04, a domain, and a repo on GitHub. Builds happen on the server: a Next.js build commonly needs 1 to 2 GB of free memory.
On the server:

```sh
git clone https://github.com/i-ghz/ghz-deploy.git ghz-deploy
sudo ./ghz-deploy/engine/install.sh direct
```

The script says what it will do and asks before the first change. At the end it prints what is left to type:

1. For private repos, [connect GitHub](#connect-github-once), once for all your sites. The script prints the link to the form, already filled in.
2. `sudo sites new shop me/shop www.example.com example.com`. The first domain shows the site, the others redirect to it. The command looks at the repo, writes
   the files to build and run it, and lists what is still missing: the variables, and where the domains must point.
3. `sudo sites env shop edit`, if the app needs variables. It opens two files, one after the other: what the app reads when it starts, then what its build reads.
4. `sudo sites start shop`. In `direct` mode, do it once the domains point to the server: the certificate is asked for at that moment, and the command says whether it came. If it did not, correct the
   DNS, then `sudo docker restart traefik`: Traefik does not ask again by itself.

To see all of this in a browser, put [the dashboard](../README.md) online: `sudo ./ghz-deploy/engine/install-dashboard deploy.example.com`. It runs next to the sites, in a container of its own, and its files are in `/opt/dashboard`.

From then on, each pull request you merge goes online by itself. When something does not work, `sudo sites doctor` says what, and what to type.

| Mode | For | Visitors arrive |
| --- | --- | --- |
| `direct` | a new server | on ports 80 and 443, with certificates from Let's Encrypt |
| `tunnel` | a new server | through a Cloudflare tunnel. No port is open |
| `existing` | a server that already runs Docker and a Traefik | as they do now. See [A server that already runs](#a-server-that-already-runs) |

For `tunnel`, first create a tunnel in Cloudflare (Zero Trust, Networks, Tunnels). The script asks for its token: paste the whole command that Cloudflare shows.
It is written in `/opt/tunnel/tunnel.env`, for root only. With `--yes` nothing is asked: write `TUNNEL_TOKEN=...` in that file and run the script again.
Each domain is then added in Cloudflare, as a public hostname of the tunnel that goes to `http://traefik:8080`.

`direct` and `tunnel` install Docker if it is missing, write its settings, restart it once, and start Traefik in `/opt/proxy`.
On a server that already has containers, Docker settings, a proxy folder, a tunnel, or something on port 80, 443 or 8080, they stop
before changing anything and list what they found. The script does not touch SSH, UFW, users, swap or system updates: these stay yours to set up.
With `--dry-run` after the mode, it says everything it would do and changes nothing.

To update the engine: `git -C ghz-deploy pull`, then the script again, without a mode. Your config, your env files and your proxy files are never overwritten, and nothing changes when the new version
cannot read your config. What changed is in [CHANGELOG.md](../CHANGELOG.md), and how to go back in [docs/versions.md](../docs/versions.md). `sites --version` says which version is there.
When `engine/proxy/` or `engine/tunnel/` changed, compare and copy what you want: `diff ghz-deploy/engine/proxy/tunnel/_shared.yml /opt/proxy/routes/_shared.yml`.

## Connect GitHub once

A GitHub App of your own lets this server read the repos you choose, all with one key. You make it once; a new site then needs no key.

1. Open [this address](https://github.com/settings/apps/new?name=my-server&url=https://github.com&public=false&webhook_active=false&contents=read&metadata=read): the form is
   filled in, with the right to read the content of repos and nothing else. Change the name (it is unique on GitHub) and create the app. For an organization,
   the address starts with `https://github.com/organizations/NAME/settings/apps/new`.
2. On its page, note the **App ID** and click "Generate a private key". A `.pem` file is downloaded.
3. "Install App": choose the repos.
4. Give the key to the server, from your computer, then delete the file:

```sh
ssh my-server sudo sites github connect 123456 < my-server.private-key.pem
```

When `sudo` asks for a password on your server, the `ssh my-server sudo ...` commands of this page stop with "a terminal is required". Copy the file there with `scp`, log in, and type the end of the command:
`sudo sites github connect 123456 < my-server.private-key.pem`. Then delete that copy too.

`sites github` lists the repos the server can read. To add one later, open the address it prints. To change the key, make a new one and run `connect` again.

Without the app, `sites new` makes a deploy key for each repo. A site that has one moves to the app when you change its `repo` in the config to `https://github.com/me/shop.git`:
once `sites` has nothing to say about it after a minute, delete the deploy key on GitHub.

## Add a site

```sh
sudo sites new shop me/shop www.example.com
```

This writes `/opt/sites/shop/` and an entry in `/etc/sites/config.json`, and starts nothing. It says what it found in the repo and why it chose this template:

| Template | Chosen for | What runs |
| --- | --- | --- |
| `nextjs` | `next` in `package.json` | the server of Next.js, on port 3000 |
| `static` | a build that makes files: Vite, Astro, Docusaurus, Angular, Next.js with `output: 'export'` | nginx. If the build makes a single page, every address without a file shows it |
| `node` | a start script that runs a server: Express, Fastify, NestJS, Nuxt | the script. The app must listen on the port in `PORT`, 3000 |
| `html` | an `index.html` and nothing to build | nginx. Every file of the repo can be read by visitors, except those of `Dockerfile.dockerignore` |
| `dockerfile` | a `Dockerfile`, except in a Next.js repo | your image, on the port of its last `EXPOSE` |

- `--template` decides instead, and `--port` names another port. If the site is in a folder of the repo: `--subdir apps/web`. The build then sees that folder only: when the
  packages of a repo are installed together from its root (workspaces), write a Dockerfile at the root instead.
- For another branch than the main one, put it before the domains: `sites new shop me/shop beta beta.example.com`.
- With npm, pnpm or yarn, the lock file must be in the repo.
- A private repo without the GitHub App: the command prints a deploy key and cannot read the repo yet, so it assumes Next.js. Add the key on GitHub (Settings, Deploy keys), **without** write
  access, and run the same command again. It corrects the template, as long as the site was never started and you did not change its files.

`runtime.env` is read when the app starts, `build.env` while it is built (`NEXT_PUBLIC_...`, `VITE_...`). The names in the `.env.example` of the repo are already there, as
lines like `# NAME=`: remove the `#` and write the value, or delete the line.

On the `/` page and every page listed in `check.pages` of the config, the engine expects the answer 200. If `/` redirects (to `/en` for
instance), or if an API has nothing on `/`, list a page that answers 200 instead. The sitemap is checked when the repo has one. Next.js: set `compress: false` in `next.config`, because Traefik already compresses.

The first start takes what is on the branch as it is. After it, only merged pull requests are deployed.

## Every day

```
sites                           every site, and what needs attention
sites doctor                    what is wrong on this server, and what to type. Changes nothing, and works when the config is broken
sites deploys <site>            the releases
sites logs <site> [-f]          what the app writes
sites build <site> [release]    the build log
sites rollback <site> [release] put an older release back (the one before by default), without a build
sites redeploy <site>           build again, or try a failed merge again
sites env <site> [edit]         names of the variables. edit changes them and applies them; the old values come back if the site breaks
sites check <site> [--local]    check every page from the Internet, or through the proxy only
sites previews <site>           the versions of open pull requests, their addresses, and with "password" what opens them
                                "allow" and "forbid": the folders of this server that they may read
sites accept <site> <commit>    allow a commit that was refused, after reading it
sites connect [site]            write the routes again after a change in the config
sites github                    the repos this server may read
sites alerts [edit|test]        where a message goes when something fails, off until you set it. test sends one now
sites backup [list]             one encrypted file with what this server would lose, or those that are here
sites restore <file> [site]     put back what a backup holds. Says what it would do, and asks
sites remove <site>             take a site away. Its data stays, and it says how to erase it
sites export                    the sites of this server as text, without a secret, for `sites import` on another one
sites status --json             the same facts as the dashboard
```

`sites start`, `sites new` and `sites adopt` are for a new site. `sites poll` and `sites report` are run by the timers.

After a rollback the site stays on that release until the next pull request is merged.

`sites doctor` looks at Docker, the proxy, the tunnel, each site, where the domains point, the certificates (`direct` mode), the timers, the GitHub App, the disk and memory, who can read
the env files, the alerts that do not leave, and the variables that wait for a value. The most important comes first. It ends with 1 when there is something to correct, else 0.

`sites remove` asks for the name of the site, then removes what visitors reach and what a build makes again: its addresses, containers, previews, images, build logs, history, and its entry in the
config. The folder of the site, with the values of its variables, and its Docker volumes stay, and the end of the command says what to type to erase them. The next backups do not hold them any more.
Its settings are kept in that folder, in `settings-before.json`, for the day it comes back. Cut before its end, the same command goes on. It refuses when something else put another version
in the container since: that one is not the site it knows. No button of the dashboard does this.

To stop the automatic deployments of one site, set `"auto": false` in its config: merges then wait for `sites redeploy`.
To stop them for all sites: `systemctl disable --now sites-poll.timer`.

## Previews

Off until you turn them on. With them, each open pull request has an address of its own, and so has each branch you name:

```
https://pr-12-shop.example.dev      pull request 12
https://dev-shop.example.dev        the branch dev
```

A push builds it again, and the same address then shows the new version. It leaves about an hour after the pull request is merged or closed. Production never waits for them.

1. Take a domain for them, say `example.dev`, that none of your sites uses, nor your dashboard: a page can read and write the cookies that names of one domain share.
2. Make every name under it point to this server. In `tunnel` mode, add `*.example.dev` to the public hostnames of your tunnel, to `http://traefik:8080`, and a `*` record in the DNS.
   In `direct` mode, a `*` record that points to the server is enough.
3. In `/etc/sites/config.json`:

   ```json
   {
     "previews": { "domain": "example.dev" },
     "sites": { "shop": { "previews": { "pullRequests": true, "branches": ["dev"], "most": 3 } } }
   }
   ```

4. `sites previews shop password` shows the user and the password. All the previews of a site have the same.
5. `sites env shop edit --previews` gives them their variables. They never get those of production: the files only have their names, and each one waits for a value. Use test keys
   and a test database.

`most` is how many pull requests have a preview at the same time: those with the newest commits. The branches of `branches` come on top.

```
sites previews shop                      which ones, how they are, what they miss
sites previews shop redeploy [pr-12]     build one again, or all of them
sites previews shop new-password         the old one stops working at once
sites logs shop --preview pr-12          what the app writes
sites build shop --preview pr-12         its build log
sites previews shop allow [folder]       let them read a folder of this server. Alone: those that the site reads
sites previews shop forbid <folder>      take it back at once
```

What has no preview:

- A pull request made from a fork, ever. Neither has one whose branch was deleted, or that is in conflict with `main`: the preview it had stays an hour, then leaves.
- A site that writes in a volume or has several services, as a preview would share them with production, and a site with a Dockerfile from its repo (the `dockerfile` template).
  `sites` says so.
- A site whose build reads a folder of the server that you did not allow, or an address: see [the extra contexts](#extra-contexts).
- A site whose `compose.yml` gives its build something else than the templates do, like another secret than `build.env`. `sites` says which.
- A site that was never started here.

An app that sends every visitor to its own domain fails the check of a preview: its pages lead to another site. It can read `SITES_ENV`, which is `preview` there, and
`SITES_URL`, the address of the preview. An app that reads the `Authorization` header itself does not work behind the password. What `compose.yml` gives under `environment`
is not given to previews: write it with `sites env shop edit --previews`.

### Extra contexts

`additional_contexts`, under `build` in `compose.yml`, gives the build other folders and images than the one of the site. Production gets all that you write there. A
preview is code that nobody merged, and it can show all that its build reads, so it gets less:

| In `compose.yml` | In a preview |
| --- | --- |
| `articles: ${SITE_SOURCE:-.}/content/articles` | yes. A folder of the repo, as it is in the commit of the preview. With `subdir`, one next to it too: `${SITE_SOURCE:-.}/../../packages/ui` |
| `articles: docker-image://ghcr.io/me/articles@sha256:...` | yes, with the whole digest. Whoever can push a branch can read what is in this image |
| `node: docker-image://node:24-alpine` | only if a `FROM` line of the site's `Dockerfile` names the same image |
| `articles: /srv/articles` | not before you [allow this folder](#a-folder-of-this-server) |
| `articles: ./articles`, `../blog` | no. It is a folder of this server, next to `compose.yml` |
| `articles: https://...`, `git@...`, `oci-layout://...` | no |
| `docker-image://sites/...`, or the image of another site | no, not even with a digest: it holds what production is made of |
| `service:...`, `target:...` | no, and production cannot use them here either. Make it a stage of the `Dockerfile`, that `COPY --from=` reads |

With anything else than a yes, the site has no preview at all, and `sites previews shop` says which context and why. A site that reads a second repo from a folder of this server has
three ways to get previews: move these files into its repo, publish them as an image and write its digest, or allow the folder.

### A folder of this server

A site may read files that are on the server and not in its repo, like articles that something else writes in `/srv/articles/shop`: in its build with `additional_contexts`, in
its app with a read-only volume, or both. Its previews get neither, until you say so for this folder:

```
sites previews shop allow                          the folders that compose.yml reads, and what is said of each
sites previews shop allow /srv/articles/shop       shows what it holds, and asks
sites previews shop forbid /srv/articles/shop      the previews that read it leave at once
```

**Whoever can push a branch to the repo can then read all that this folder holds, and all that is put there later.** The command writes `previews.contexts` of this site in `sites.json`.
The build gets the folder as a context, and the app gets the same volume at the same place, read-only. A volume of any other folder stays out of the previews, as before: a read-only one
is left out without a word, and one that the app writes in means no preview at all. A variable of `compose.yml` that says where the folder is does not follow: the command shows the line
to write with `sites env shop edit --previews`.

It must be the exact path that `compose.yml` reads, once the links are followed. One of these closes it, when you allow it, at each build, and each minute while a preview reads it:

- it is `/`, a folder of the system (`/etc`, `/root`, `/home`, `/usr`, `/var/lib`, `/var/log`, `/run`, `/proc`, `/sys`, `/dev`...), of Docker, of this engine or of its backups, or it holds one
- another account than root owns it, a folder above it or a folder in it, or can write in one. The files in it may belong to anyone
- it holds an env file, a key (by its name or its first words), what is named like passwords or a database, a socket, a device, a git repo, another disk, or more than 20,000 files

A preview that reads a folder which closes leaves within a minute, and comes back once it is corrected. What a branch already copied or sent elsewhere cannot be taken back. Links in it are not followed. A repo is refused for its history, where what was
removed can still be read: the command says how to move its `.git` out, and `git pull` goes on working. A secret written in the middle of an article is not found: read what is there first.

The permission stays on this server: after `sites import`, `sites restore` or `sites remove`, look at the folder and allow it again.

## Alerts

A message when something fails, and another one when it is over. Off until you give an address:

```
shop: pull request 12 did not go live. The previous version still runs
Commit 1f2e3d4: Add a cart (#12), by ann
Why: the build failed
To see the log: sites build shop
https://github.com/me/shop/pull/12

Server: my server
```

`sudo sites alerts edit` opens the file where the addresses and tokens go, `sudo sites alerts test` sends a message to each service and says if it arrived. Fill one service or several:

| Service | What to write |
| --- | --- |
| Telegram | Talk to [@BotFather](https://t.me/BotFather), send `/newbot`, and copy the token in `TELEGRAM_TOKEN`. Write something to your new bot, or add it to a group and write `/start` there. `sites alerts test` then shows the number to put in `TELEGRAM_CHAT` |
| Discord | In the settings of a channel: Integrations, Webhooks, New Webhook. Copy its address in `DISCORD_WEBHOOK` |
| Slack | [An app](https://api.slack.com/apps) with "Incoming Webhooks" turned on. Copy its address in `SLACK_WEBHOOK` |
| Email | `EMAIL_SERVER` with its port (`smtp.example.com:587`), `EMAIL_FROM`, `EMAIL_TO` (several with a comma), and `EMAIL_USER` with `EMAIL_PASSWORD` if the server asks for them. Always encrypted: TLS at once on port 465, `STARTTLS` on any other, and nothing is sent without it |
| A program of yours | `WEBHOOK`, an address that gets a `POST` with [JSON](#what-a-webhook-gets) |

You are told that:

- a merge did not go live, and later that merges go live again;
- a commit is refused, so the merges after it wait;
- merged pull requests have not arrived for more than 10 minutes: GitHub does not answer, or refuses the key;
- what is in service was checked and does not work;
- the backup of the server failed.

How it behaves:

- The same trouble is said once, then once when it is over. Another merge that fails is said too.
- A message leaves right after the poll that found something, or within about a minute. Nothing is sent by the process that deploys: `sites-report.timer` compares the state of the sites with what each
  service was last told. A service that is slow or dead delays no deployment, no poll and no other service, and gets 15 seconds.
- A service that does not answer is tried again after 1 minute, then 2, 4, 8, and every 15. It then gets what is still true: what came and went meanwhile is not said. `sites` and
  `sites doctor` say which one does not work, `journalctl -u sites-report` keeps each try.
- 20 messages an hour at most for each service. The 20th says so, and how long the next one waits. When it leaves, it says what is still wrong then.
- A service that refuses a message gets it again at once without the title, the author and the reason, which strangers write: a spam filter that knows one of these words silences nothing.
- After a crash at the wrong moment, a message can come twice.
- Previews say nothing, as whoever can push a branch could fill your chat. `PREVIEWS=yes` in the same file changes that. They then get 10 of the 20 messages at most.
- A first start or a rollback that fails is not sent: the person who typed it is told on the screen. If it leaves the site broken, that is sent.

This does not watch your sites. An app that stops by itself between two deployments is shown by `sites` and on the dashboard, and sends nothing: use a monitor that asks for the page from another place.
It cannot say either that the whole server is down.

### What a webhook gets

```json
{
  "version": 1,
  "server": "my server",
  "at": 1767225600000,
  "text": "the message, as the other services get it",
  "news": [
    { "site": "shop", "preview": null, "kind": "failed", "over": false, "commit": "1f2e3d4...", "title": "Add a cart (#12)", "pr": 12,
      "reason": "the build failed", "link": "https://github.com/me/shop/pull/12" }
  ]
}
```

`kind` is `failed`, `refused`, `blocked`, `broken` or `backup`. `over` is true when it ends. `preview` is a name like `pr-12`, `site` is `null` for the backup, `at` is in milliseconds, and what is not known is `null`.
`news` is empty for a test. Any answer from 200 to 299 is a yes. Your program must be ready to get the same thing twice. It answers first and works after: past 10 seconds the message counts as lost and comes
again. If it refuses the message (400, 403 or 500 for instance, and not 401, 404, 408, 429, 502, 503 or 504), it gets the same news at once with `title` and `reason` at `null`.

The address may be on your private network. `http://` is only accepted there: when the other end turns out to be on the Internet, nothing is sent. A redirect is never followed.

## Backups

`sites backup` puts what this server would lose in one encrypted file. It is off until you give it a key. You make that key on your own computer and the server only gets its public half, which closes
a backup and cannot open one: someone who takes the server, or the disk where you send the files, cannot read them.

### Turn them on

On your computer (gpg comes with Ubuntu; `brew install gnupg` on a Mac, [Gpg4win](https://gpg4win.org) on Windows):

```sh
gpg --quick-gen-key "backups of my-server" default default never
gpg --armor --export "backups of my-server" | ssh my-server sudo sites backup key
gpg --armor --export-secret-keys "backups of my-server" > backup-private.asc
```

The first command makes the key pair and asks for a password. The second gives the public half to the server, which prints a fingerprint: compare it with `gpg --fingerprint "backups of my-server"`.
The private half is in the gpg folder of your computer. The third command copies it in a file that the password protects: put that file somewhere else than this computer, in a password manager or
on a USB stick in a drawer. Without the private half and its password, nobody can open a backup again, you included.

On the server, `sudo sites backup` makes the first one. For one every night, set `auto` in `backups`, in `/etc/sites/config.json`:

```json
"backups": { "auto": true }
```

`keep` (7) is how many stay in `/var/backups/sites`. `also` lists other files and folders to put in, like the folder of the dashboard, which `install-dashboard` adds by itself, and `without` what to leave out: the name of a volume, or a path that goes through no link.
`sites` and `sites doctor` say when the last good backup is more than two days old, when one failed, and what the last one lacks. `sites backup list` shows the files.

### Check that one opens

Do it once now, then from time to time. On your computer, without this engine:

```sh
ssh my-server 'sudo cat /var/backups/sites/sites-20260131T033000.tar.gpg' > backup.tar.gpg
gpg -o backup.tar --decrypt backup.tar.gpg && tar -tf backup.tar
```

The first line that `tar` shows is `about.json` and the last is `end.json`. If gpg ends with an error, throw `backup.tar` away: it writes what it has read before it finds out that a file was cut or changed.
`backup.tar` holds your secrets in clear, so remove it when you are done. `tar -xf backup.tar volumes/shop_data/app.db` takes one file out of it.

### Send them elsewhere

A backup on the same disk goes with the disk. The engine runs `/etc/sites/after-backup` after each one, with the path of the file:

```sh
#!/bin/sh
exec scp -q -o BatchMode=yes -i /root/.ssh/backups "$1" backups@backup.example.com:
```

```sh
sudo chown root:root /etc/sites/after-backup && sudo chmod 700 /etc/sites/after-backup
```

Root runs it, so it is refused when someone else can change it or its folder. When it ends with an error, `sites` says that the backup was not sent. Removing the old files on the other side is up to you.
Whoever takes the server can do there what this program can do: give it an account that adds files and cannot remove any, or let the other machine come and fetch them.

### What is in it

| In it | Not in it |
| --- | --- |
| `/etc/sites`: the config, the keys that read GitHub, `after-backup` | the images, the clones of the repos, the caches, the build logs: a new build makes them again |
| the folder of each site, env files and data included | `/opt/tunnel` and the settings of the proxy: `install.sh` writes them |
| the Docker volumes of the sites | a folder outside of `/opt/sites/<site>` that a site writes in: `sites backup` names it, add it to `also` |
| the routes, yours too, and the history of the releases | a volume that is on another machine (NFS) |
| what `backups.also` lists | the password of the previews: a new one is made |
| | a volume without a name, in your `compose.yml` or in the image of a service: `sites backup` says which folder, give it a name there |

No site is stopped. The files keep their owner and their rights, without their extended attributes. One that changes while it is read is copied as well as possible, and the backup says which. A folder with more than 2 million files in it stops the backup: name it in `without`. So does a file that says it is larger than the disk and is mostly empty (a sparse file, like the disk of a virtual machine): it is counted whole. A SQLite base is recognised by its content and copied whole, with the
backup function of SQLite, while the app writes. In WAL mode the app never waits; in the older modes its writes wait while a small database is read, and a large one is read in short pieces.

The files of a database server (Postgres, MySQL, MongoDB) are not safe to copy while it runs: the copy may not open. The backup warns about them. Add a dump, made just before: `sudo systemctl edit sites-backup`

```ini
[Service]
ExecStartPre=/bin/sh -c 'umask 077 && docker exec site-shop-db-1 pg_dump -U postgres shop > /opt/sites/shop/dump.new && mv /opt/sites/shop/dump.new /opt/sites/shop/dump.sql'
```

`site-shop-db-1` is the service `db` of the site `shop`. Then leave its volume out: `"without": ["shop_pgdata"]`. The dump is made by the timer and by `sudo systemctl start sites-backup`, not by `sites backup`.

A backup needs as much free space as what it copies, plus 3 GB that stay free for a deployment. When there is not enough it says so and nothing is removed: the last good backup only leaves once a newer one is whole.

### The server is dead

You need the last file and the computer that has the private key.

1. Install the engine on the new server, in the same mode: [Install](#install). With a tunnel, give it the token of the same Cloudflare tunnel. That is fine here, as the old server is gone.
2. Copy the file on it: `scp backup.tar.gpg new-server:`
3. On your computer: `gpg --show-session-key -o /dev/null --decrypt backup.tar.gpg`. It asks for the password of your key, reads the whole file, and prints a line that starts with
   `gpg: session key:`. On Windows, write `NUL` in place of `/dev/null`.
4. On the new server: `sudo sites restore backup.tar.gpg`. Paste that line when it asks.
5. It shows the date, the server and the content of the backup, and what it would do. Nothing is written before you say yes.
6. It ends with what is left to do, in order. For each site: `sudo sites start shop && sudo sites check shop --local`. The site is built again from its branch.
   For the dashboard: the command that it shows for `/opt/dashboard`, then `sudo ./ghz-deploy/engine/install-dashboard deploy.example.com`. It comes back with its visits, its settings and its password.
7. Move the domains (in `direct` mode), then turn the backups on again on this server.

The line of step 3 opens this one file. The private key stays on your computer: on the server, someone who is already there could take it and read every other backup.

If the old server was broken into, its secrets are known. Change the values of the env files and the keys on GitHub before you start the sites, and look at the files that come back.

What belongs to no site (your own routes, `also`, the old config) goes in `/var/backups/sites/restored-...` for you to look at and copy. It holds the keys of the old server in clear: remove that folder at the end.
Restoring takes about twice the size of the file in free space.

### A site lost its data

`sudo sites restore backup.tar.gpg shop --replace`. The site is stopped, its folder and its volumes are replaced by those of the backup, and it is started again with the release in service. What was there stays next
to it, in a name that ends with `.before-` and a date, and comes back by itself if the site does not work, or, within a minute of its return, if the server itself stopped in the middle. Without `--replace`, a site that is on the server is never touched.

### Backup, or `sites export`?

`sites export` is for [moving to another server](#move-to-another-server) while the old one still works. It is text you can read, it holds no secret and no data, and the new server gets keys of its own.
A backup is for the day the server or its data is lost. It holds everything, secrets included, and only your key opens it.

## Move to another server

This is for two servers that both work. If the old one is dead: [Backups](#the-server-is-dead).

Install the new server, then carry the sites over. From your computer:

```sh
ssh old-server sudo sites export > sites.json
ssh new-server sudo sites import < sites.json
ssh old-server 'cd /opt/sites && sudo tar -c */runtime.env */build.env' | ssh new-server 'sudo tar -x -C /opt/sites'
```

`sites.json` holds the config of each site and the files of its folder. No value of an env file is in it, only the names. The other files (`compose.yml`, `Dockerfile`, `before-switch`) travel as they are: `export` stops when one holds a value of 16
characters or more that is also in an env file, but a secret that you wrote only there would go with them.
The third command carries the values from one server to the other through SSH: they are never on the disk of your computer nor on your screen. If both servers have a site of
the same name, it replaces the env files of that one. You can also type the values yourself: `sites env shop edit`. The variables of [previews](#previews) stay on the old server: type them
again with `sites env shop edit --previews`.

`sites import` never changes a site that is already there, and starts nothing. It prints what is left, in order:

- The new server needs a key of its own: on the page of the same GitHub App, make a second private key and [connect it](#connect-github-once). Deploy keys are made again and printed.
- Data folders, pictures and other secrets in `/opt/sites/<site>` are named, not copied: copy the ones the app needs.
- `sites start shop && sites check shop --local` on the new server. Visitors still go to the old one.
- Then move the domain. With Cloudflare, make a new tunnel for the new server: two servers with the token of the same tunnel would share the visitors.
  In `direct` mode the certificate is made after the DNS changes, so visitors may see a warning for a moment.

If the site writes data (a database file), stop it on the old server before you copy the data. The settings of the server (`proxy`, `paths`, `github` in the config, your own files in `/opt/proxy`)
and the history of the releases stay on the old one.

## How a deployment works

1. **Look.** Every minute, `sites-poll.timer` fetches the branch, with a key that can only read.
2. **Decide.** Each new commit must be the merge of a pull request: signed by GitHub, with the number of the pull request in its
   title, and with exactly the content of "the branch before it + that pull request", computed again on the server with
   `git merge-tree`. A direct push, a file edited on github.com or a "Rebase and merge" is refused. The merges after it
   wait, because they contain it, until someone reads it and runs `sites accept`.
3. **Build** next to the version in service. Visitors see nothing.
4. **Try aside.** The new version starts in its own container, with the same limits and variables, in a network of its own. Its pages,
   the pages of its sitemap, and the scripts and styles they use must all answer.
5. **Switch.** The container is replaced. For a few seconds the proxy makes requests wait instead of answering with an error.
   With [several copies](#several-copies), nothing is replaced: visitors are sent to the new version while the old one still runs, and nobody waits.
6. **Check again** through the proxy, redirects included. If anything is wrong, the release before comes back.

The last 5 releases that worked keep their image, so a rollback takes seconds. An executable file `/opt/sites/<site>/before-switch` runs
between 4 and 5, for instance to copy a database.

The build log can be read while the release is built: it is written again every two seconds, without any value of the env files. It ends with the time
of each step, and with what the build was made of (install, compile, export).

If fetching from GitHub fails for more than 10 minutes (repo taken out of the app, key removed, GitHub unreachable), `sites` says so and `auto` becomes
`false` in the dashboard data.

### Several copies

A Next.js site is one Node process: it keeps one CPU busy, and the others do nothing for it. `"copies": 2` in the config of a site runs it twice, and
the proxy spreads the requests. 8 at most, and never more than the CPUs of the server. It applies at the next deployment, or now with `sites redeploy shop`.

- The copies have the same image, limits, variables and network. `mem_limit` and `cpus` in `compose.yml` are for each copy.
- They are named `copy-shop-a1`, `copy-shop-a2`, then `copy-shop-b1`, `copy-shop-b2` for the next version, and so on in turn. `site-shop` is gone: a program of
  yours that uses this name must use the domain of the site instead.
- Every 10 seconds the proxy asks each copy for the first page of `check.pages`. One that does not answer well gets no more visitors until it does. The site is `online`
  as long as one works, and `sites` says which one does not. When none works, the proxy answers 503 at once.

A deployment then goes like this. The new copies start next to the old ones, and each is checked. The route changes, in one move. The engine asks the proxy
whether it has read it, then checks the site through it. The old copies keep running for 30 seconds, to end their requests, then they are told to stop and have
30 seconds more. If anything goes wrong before that, visitors are sent back to the old copies, which never stopped. A rollback and `sites env edit` work the same way.

`"sideBySide": true` gives this switch to a site with one copy.

Before you turn one of them on:

- **Memory.** Two versions run for about a minute. The engine starts nothing when the server has less memory free than the new copies may take (`copies` x `mem_limit`): the
  version in service stays, and the reason says how much is missing.
- **Two versions use the same database** for that minute. A change that the old version cannot live with (a column that goes away) takes two deployments.
- **Each copy is on its own.** What an app keeps in memory or in its cache folder (sessions, a counter, pages that Next.js builds again) is not shared: two copies can show a page of
  a different age, `revalidatePath` only reaches the copy that runs it, and a task the app starts on a timer runs once per copy.
- A site that writes in a volume, has several services, or publishes a port cannot run twice. It keeps one container, replaced in place, and its build log says so.

## The config

`/etc/sites/config.json` holds only what differs from the defaults, which are at the top of `engine/sites/config.py` with a comment on
each. An unknown setting is an error. After a change of domain, port or middleware: `sites connect`. After a change of `copies` or `sideBySide`: `sites redeploy`.

```json
{
  "server": { "name": "my server" },
  "proxy": { "mode": "tunnel" },
  "sites": {
    "shop": {
      "repo": "https://github.com/me/shop.git",
      "branch": "main",
      "domain": "www.example.com",
      "aliases": ["example.com"],
      "port": 3000,
      "check": { "pages": ["/", "/about"], "sitemap": "/sitemap.xml", "headers": ["strict-transport-security"] }
    }
  }
}
```

### Merges that do not need a build

By default every merge is built. If the repo also holds things the site is not made of, list them in `ignore` of the site:

```json
"ignore": ["docs", "apps/admin", "*.md"]
```

Paths start at the root of the repo. A folder holds all that is in it, and `*.md` is every such file, in any folder. A merge that only changes these files is checked
like any other, then accepted without a build, and `journalctl -u sites-poll` says so. What you forget to list costs a build, never a missing change. A build is still
made after a failed deployment, after a rollback, when the site has a problem, and each time you type `sites redeploy`.

### Faster builds

The Next.js template keeps two things on the server from one build to the next, for each site: the packages it downloaded, and what Next.js compiled. They only save time.
The compiled code is thrown away when `build.env`, the packages, the settings at the root of the app or Node change, and after a build that failed. What pages got from other servers is never kept.

`install.sh` never changes the files of a site: when a new version of the engine comes with a better Dockerfile, your sites keep theirs. To take the new one (put your own changes in it again, if you made some):

```sh
sudo cp /opt/sites/shop/Dockerfile /opt/sites/shop/Dockerfile.before
sudo cp /usr/local/lib/sites/templates/nextjs/Dockerfile /opt/sites/shop/Dockerfile
sudo sites redeploy shop
```

If the log shows time for `install` in every build although the lock file did not change, the cache is too small for all your sites: raise `buildCache` in `releases` (6GB for all of them by default).

| Where | What | Back it up |
| --- | --- | --- |
| `/etc/sites` | config, key of the GitHub App, deploy keys, GitHub's signing key, addresses of the [alerts](#alerts) | yes |
| `/opt/sites/<site>` | `compose.yml`, `Dockerfile`, env files. Yours to edit | yes |
| `/var/lib/sites/<site>` | history, state, a clone of the repo | `history.json` and `state.json` |
| `/var/lib/sites/deploys` | what the dashboard reads. Mount it read-only and set `DEPLOYS_DIR` | no |
| `/var/lib/sites-requests` | what the dashboard asks for. See [Buttons on the dashboard](#buttons-on-the-dashboard) | no |
| `/opt/proxy` | Traefik and its routes. `<site>.yml` files are written by `sites`, the others are yours | the folder of the routes |
| `/var/backups/sites` | the backups, encrypted | send them elsewhere |

Never run `docker compose up` in a site's folder: without the `sites` command it refuses to start.

## Buttons on the dashboard

A person can import a project, redeploy and roll back from the dashboard, without SSH. This is off until you turn it on. Read
[what it opens](#what-the-buttons-open) first.

1. In `/etc/sites/config.json`, name what you allow, one by one:

```json
"requests": { "allow": ["new", "redeploy", "rollback"] }
```

2. `install-dashboard` has done the rest. For a dashboard that you installed another way, give the folder to its container, next to the one of the deployments, and say where it is in its `.env`:

```yaml
    volumes:
      - /var/lib/sites/deploys:/deploys:ro
      - /var/lib/sites-requests:/requests
```

```sh
DEPLOYS_DIR=/deploys
REQUESTS_DIR=/requests
```

3. Make the container again (`docker compose up -d`). The buttons show within a minute. `sites` says if a unit they need is stopped.

In every mode, `install.sh` makes the folder, for the user 1000 only, which is the user of the dashboard's image. The dashboard leaves a file there, and systemd
starts `sites requests` at once (`sites-requests.path`), or within a minute if it missed it (`sites-requests.timer`). Each request then runs in a process of its own
(`sites-requests@.service`) and does what the command of the same name does. `new` recognises the repo as `sites new` does, and takes only a repo of the [GitHub App](#connect-github-once).
It never starts the site: that takes `sites env <site> edit` and `sites start <site>`, typed on the server.

Nothing waits in line. When a site is already being deployed, or when three requests are being done, the next one is refused and says so: ask again a little later.

To see what was asked: `journalctl -u 'sites-requests*'`. To turn everything off, put `"allow": []` back: the next request is not even read. What runs at
that moment goes on to its end.

Add `"logs"` to the list to read in the dashboard what your apps write, as `sites logs` shows it, for production and for each preview. While the page is open, one process
(`sites-requests@logs`) reads the end of the logs that someone looks at, every 2 seconds, and more slowly when that takes more than a tenth of one CPU. It ends 90 seconds
after the last page is closed, and removes what it wrote. It follows five logs at the same time: one more takes the place of the one asked for the longest ago.

## The proxy

The engine only talks to Traefik through files: one or two per site in `/opt/proxy/routes`. Traefik must read that folder with
`providers.file.directory` and `watch: true`. Each site has its own Docker network, and the proxy joins all of them, so sites cannot
reach each other. When the container of Traefik is made again it leaves these networks: `sites connect` puts it back, and
the `sites-report` timer does it within a minute.

If a command says that the proxy does not run: `sudo docker compose -p proxy -f /opt/proxy/compose.yml up -d --wait`, then `sudo docker logs traefik`.

## A server that already runs

`sudo ./ghz-deploy/engine/install.sh existing` adds the `sites` command, its config and its timers. It does not touch
Docker or its settings, any container, the proxy, the tunnel or the firewall, and it never restarts Docker. Until a site is added
to the config, nothing else happens.

It also adds a folder that belongs to the user 1000, and the units that read it for the [buttons on the dashboard](#buttons-on-the-dashboard). They do nothing until
you allow it. On a server that already runs, the user 1000 is often the account of a person: that person could then ask for the same things as the dashboard.

### 1. Describe the proxy

In `/etc/sites/config.json`:

- `paths.routes`: the folder where your Traefik reads its route files.
- `proxy.container`: the name of its container.
- `proxy.address`: an address where it answers in plain HTTP, from this server, without redirecting to https. The page checks use it.
  If you have none, add an entry point bound to `127.0.0.1` like `local` in `engine/proxy/direct/traefik.yml`.

A site uses four middlewares by default (`ratelimit`, `headers`, `compress`, `wait`). Either copy
`engine/proxy/tunnel/_shared.yml` (behind a Cloudflare tunnel) or `engine/proxy/direct/_shared.yml` in your folder of routes, or name yours in `middlewares` of the site.
Without one like `wait`, visitors get an error for the few seconds of a switch.

### 2. Stop the tool that deploys the site today

Its timer, its webhook or its CI job, and wait for a deployment in progress to end. **Two tools must never deploy the same site.** If the
engine finds in service a release it did not put there, it stops deploying that site and `sites` says why.

### 3a. Keep the container: `sites adopt`

For a site run by Docker Compose. Nothing restarts. The images of its past releases stay usable for a rollback if their tag is a time
in UTC like `20260131T094500`.

Write the site in the config with the names it has now, which `docker inspect <container>` shows, and with `auto` at `false` until you have
seen a first deployment work (otherwise a pull request merged since then is deployed within a minute of the adoption):

```json
"auto": false,
"docker": { "project": "web", "service": "app", "container": "web-app-1", "network": "web_default", "image": "web-app" }
```

Then `sites new` with the same name and repo writes the missing files in `/opt/sites/<site>`, and prints a deploy key if there is no GitHub App. Make
`compose.yml` say what your current compose file says (volumes, variables, memory), and fill the variables (`sites env shop edit`, which only saves them until the site is adopted). Then, with the commit that runs now:

```sh
sudo sites adopt shop 1f2e3d4     # checks the site, takes over its routes, touches no container
sudo sites redeploy shop          # the first real deployment, at a moment when you can watch
```

`redeploy` also takes the pull requests merged since that commit. Once it works, remove `"auto": false`.

`adopt` refuses, and changes nothing, when a name does not match, when the site has a problem, or when it does not work through the new
routes. The route files it replaces keep a copy that ends in `.before-sites`.

Two sites that share one Docker network can reach each other. The engine accepts it, for a site that is adopted.

### 3b. Or start next to it: `sites start --take-over`

For a site that runs any other way. Leave `docker` out of the config. The engine builds and tries a new container while the old one
serves visitors, then replaces the routes. If the checks fail, the old routes come back. The old container is never touched:
stop it yourself once you are happy. If the site writes data (a database file), two versions must not run at once: stop the old one first, and expect the site to be down during the build.

A route file that also serves other domains is never taken over: move the routes of this site to a file of their own first.

### Going back to the tool before

If you turned on `copies` or `sideBySide`, turn them off and run `sites redeploy <site>` first: the site then has its one container again, under its own name.

1. `sudo systemctl disable --now sites-poll.timer`, or `"auto": false` for this site only.
2. In the folder of routes, give the `.before-sites` files their name back (`mv shop.yml.before-sites shop.yml`) and remove `<site>_aliases.yml` if the engine wrote it.
3. If the engine deployed since the adoption, its container was made from `/opt/sites/<site>/compose.yml`, and a tool that reads the compose file from
   the labels of the container finds that one. Make the container again from your old compose file, naming an image that is still here:
   `docker compose -p <project> -f <old compose file> -f <a file that names the image> up -d --no-build`. Docker Compose
   replaces it, because the project and the service are the same. Without the second file, it may start an old image.
4. Start the old tool again. Do this last.

Right after `adopt`, before any deployment, steps 1, 2 and 4 are enough: the container never changed.

## Security

What the engine does:

- Only merged pull requests go in production, and the content of the merge is computed again on the server.
- The server can write nothing on GitHub. With the app, it signs its question with a key that stays in `/etc/sites` and gets a token that only reads, for one hour, only the
  repos you chose. The token is never in a command line, a file or a log. A deploy key reads one repo. GitHub's SSH host keys are fixed, not learned.
- A site runs as a normal user, on a read-only disk, without any Linux capability, with limits on memory, CPU and processes, in its own network.
- Env files can be read by root only. Names are shown, never values. Values are not given on a command line, and `build.env` is given to the
  build as a secret that no image layer keeps. What the app itself puts in its pages (`NEXT_PUBLIC_...`) is public.
- Docker does not see that the content of a secret changed. The Next.js template has `ARG SITES_BUILD_ENV` just before its compile
  step: the engine gives it a hash of `build.env`, and only that step is done again. With a Dockerfile of your own, add the same
  line in the stage that compiles. Without it, the first build after a change takes nothing from the cache, which is slower.
- A folder kept between builds (`RUN --mount=type=cache`) belongs to one site, whatever its Dockerfile calls it. In a Dockerfile of your own, if you keep
  compiled code this way, put `${SITES_BUILD_ENV}` in the `id` of the folder: compiled code holds values of `build.env`.
- What a command of a Dockerfile (`RUN`) gave is kept for the next build of the same site. Another site runs it again, even with the same packages.
- Build logs are cleaned of every value of the env files, in several shapes (JSON, URL, base64), before anyone can read them, and cut to 200 KB. So is what an app writes, if you let
  the dashboard show it.
- A repo with a link that points outside of itself is refused. Titles and logs are stripped of terminal codes.
- The dashboard gets a folder to read. It has no access to Docker, Git or SSH.
- If you allow it, the dashboard also gets a folder where it writes what a person asks for. See [what the buttons open](#what-the-buttons-open).
- If you set [alerts](#alerts), their tokens and addresses are in `/etc/sites/alerts.conf`, for root only. They are never in the config, a log, an error, the dashboard or a command line: when a service refuses, the
  engine says it in its own words. Certificates are always checked, redirects never followed, and the proxy settings of the shell are ignored.
- Titles, authors and reasons are written by strangers. In a message they are text: no Markdown, no HTML, one line, 100 or 300 characters at most, without the characters that change the
  direction of a text or that nobody sees, and without a mention that calls people. None of these words is in the subject of an email. Values of env files are hidden in them once more.
- A build runs the code of the site and of its packages. All builds together get at most 75% of the memory and 4096 processes, and the CPU that the
  sites in service leave (`sitesbuild.slice`, `systemctl edit sitesbuild.slice` to change it). A build starts with 3 GB free on the disk, and is stopped when
  less than 1 GB is left. The cache of old builds is then cut until 5 GB are free. A build can reach the Internet, as it downloads
  packages: what is in `build.env` can be sent away by code you merged. Put there only what a build needs.
- A backup is encrypted for a key whose private half never comes on the server. The files of the sites are read as if someone had taken the site over: a link is copied and never followed, and a SQLite base is
  opened by the user it belongs to, shut in its folder. `sites restore` reads a backup as if a stranger had made it, because anyone who has the public key can make one: no path or link that leads out,
  no device, no program with the rights of its owner, and nothing is started. The `compose.yml` of a site can still do anything once you start it, so restore only a file that you made.
- In `tunnel` and `direct` modes, `bin/sites-firewall` keeps every container closed to the Internet, except the proxy. It also keeps containers and
  builds away from the server itself (SSH, a database that listens on it) and from the address where a cloud provider gives out keys.
  A site that needs a service of the server: `"firewall": { "hostPorts": ["5432"] }` in the config, then `systemctl restart sites-firewall`.
  It closes the ports of the server on every interface whose name starts with `br`, as Docker names its own, except the one that leads to the Internet. The addresses it
  knows for keys are those of AWS, Google, Oracle, Alibaba, Scaleway, Azure and all those that answer in `169.254.0.0/16`. The rules come right after Docker has started, at boot too: a container that starts together with Docker may run for a moment before the rules apply.
- Every site and every preview can also ask the proxy for the pages of another site, as a visitor does, but without going through Cloudflare: Access, its firewall and its limits do not see these requests.
  A site that must stay closed to them needs a login of its own. An app that believes the headers of Cloudflare Access must check the signed one, `Cf-Access-Jwt-Assertion`, not only the email.
- In `existing` mode the firewall is yours. Docker goes around UFW, and a container can reach every port that the server opens to everybody, SSH included.

### What previews open

They are off by default. Turned on for a site, they change who can run code on this server: **whoever can push a branch to its repo**, without a review and without a merge.

What the engine does about it:

- Only the tip of a branch of the repo itself is built, never the code of a fork. A stranger who opens a pull request on a public repo runs nothing of their own here. If its
  last commit is also the last one of a branch of yours, that branch gets a preview.
- A preview never gets a variable, a secret file or a network of production, nor a volume, except a folder that you allowed, read-only. Its compose file is made from a short list of settings, and is refused when it holds a value
  of the env files of production, of 16 characters or more: a shorter one can be a word like any other. Write none in `command` or `args`. Its own env files start with names and no value. `sites doctor` says when you gave one of them the value of production.
- Its build reads the files of its own commit, and the images that your `Dockerfile` starts from or that you name with a digest. No folder of this server that you did not
  [allow](#a-folder-of-this-server): links are followed before the check, and each build is checked again. See [the extra contexts](#extra-contexts).
- It runs as a normal user, without any Linux capability, with one CPU and 256 processes at most. All the previews of the server together have 25% of the memory
  (`sitespreviews.slice`), and are stopped first when memory is missing. One does not start if less than 1 GB would be left.
- Their commits and builds stop when less than 4 GB is left on the disk, and a build starts with 5 GB: they leave to production the 3 GB it needs to start one. What a preview
  prints is cut to 100 MB. The commits that are not shown any more leave the disk.
- Previews are built one at a time, with half of the memory that builds may take, and a build of production reads nothing that they keep.
- The proxy asks for a password of 144 random bits before the app is reached, and does not give it to the app. Each new version is also asked for without it: if it answers,
  it does not stay in service. Search engines and CDNs are told to keep nothing. Root can read the password in clear.
- They have their own timer, clone of the repo, image names, state and logs.

What stays open:

- Whoever can push a branch can read what you wrote in the env files of the previews, and use the Internet from this server. Never write a value of production there.
- A folder that you allowed is open whole, with what is added to it later. Whoever writes in it decides what a branch can read.
- A bot that writes branches in your repo (Dependabot, Renovate) counts as someone who can push: the new version of a package runs here before anyone looks at it.
- A preview writes on the disk of the server if your `compose.yml` has no `read_only: true`, and nothing stops it. The templates have that line.
- In `existing` mode the firewall is yours: a preview can reach the ports of this server, and the address where a cloud provider gives out keys.
- The previews of one site share a network and the folders kept between builds: they can reach each other, not those of another site.
- In `direct` mode each preview gets a certificate, and certificates are listed in public: anyone can read the name of the site and the number of the pull request there.
- Containers share the Linux kernel of the server. A flaw in it would be within reach of whoever can push a branch.

### What the buttons open

The engine treats the folder of the requests as if an attacker wrote in it. It opens files without following links, reads 8 KB of each at most, removes a request
before it acts, and refuses any field it does not know. It does not trust `by`, the name of the person: it is only shown.

Someone who takes over the dashboard, or any program that runs as the user 1000 on this server outside of a container, could then:

- with `redeploy`: build your sites again and again, three at a time. While a site builds, its merges wait and your own commands on it are refused. For a site with `"auto": false`, a
  redeploy also takes the merged pull requests that you left waiting.
- with `rollback`: put back one of the last releases that worked, for instance one with a flaw you have fixed since. It stays until the next merge or `sites redeploy`.
- with `new`: read the names of the repos of your GitHub App, and prepare up to 10 sites with a name and a domain of their choice. Before `sites start`, read the site in
  the config: name, repo, branch and domain.
- with `logs`: read the last 500 lines that each app and each preview writes, five at the same time, for as long as they want. **An app often writes personal
  data**: addresses, emails, what people search for or type, links that open an account. The values of the env files are replaced by `***`: as they are, in JSON, in an
  address or in base64. A value that the app changed another way is not recognised (in hexadecimal, cut in two, in capitals), one under 8 characters is hidden only where
  it stands alone, and an old value of `build.env` is not known any more. Whoever can also make the app write a word of their choice sees whether it is one of your values: take long
  random ones. Without `logs`, none of it leaves the server. While a page is open, the text is on the disk, in a folder that only root and the group of the user 1000 can open. A backup of the whole disk made at that moment holds it.
- fill the disk with files, as they could with the data folder of the dashboard, and push what they did out of the last 20 requests the dashboard shows. The journal
  keeps every one.

They could not:

- run a command, or choose one: the engine does the things above and nothing else.
- read the log of anything that is not a site of the config or one of its previews: not the one of the proxy, of the dashboard or of another container.
- deploy a commit that is not a merged pull request, or accept a refused one.
- start a site for the first time, change or remove one that exists, or use a repo that your GitHub App does not read.
- take a domain that another site or another route file of the proxy uses.
- read or change a variable, read a file of the server, or put back a release that does not pass its checks.

Allow only what you use: `redeploy` and `rollback` are enough once your sites are there.

Without `logs`, `sites logs` still shows the same lines to whoever has SSH.

## Limits

What it does not do:

- One server. If it is down, the sites are down. There is no CDN: put one in front if you need it.
- By default a site is replaced, not doubled: requests wait a few seconds during a switch, and a long request can be cut. With [several copies](#several-copies) or
  `sideBySide` nobody waits, and only a request longer than 30 seconds can be cut.
- The files of the old version leave with it, in both cases. A page opened just before a switch may ask for a script that no longer exists: it then works only after a
  reload. Next.js reloads by itself at the next click when `deploymentId` is set in `next.config` (its guide on self-hosting, "Version Skew").
- A site keeps its repo. To give its name to another one, `sites remove` it first. Do not only take it out of the config: visitors would still see it, as its route and its container stay.
- One branch per site in production. The others can have [previews](#previews). GitHub only, with "Squash and merge" or "Create a merge commit".
- No submodules, no Git LFS: a commit with one of them is refused, unless the config says that the site does not need these files (`ignore`).
- Merges are deployed one after the other, all sites together: the second one waits for the end of the first. With more than about 110 sites, looking for them takes more than a minute, even when there is none.
- While `sites env edit` is open, the merges of that site wait, and only the journal says so: close the editor when you are done.
- `sites remove` stops when Docker refuses to remove the image of a preview, because a container that is not ours uses it. Remove that container, then type the same command again.
- A site that writes in a volume, or has several services, is not tried aside first: it is only checked once in service. A
  rollback puts the code back, not the data.
- [Backups](#backups) are whole each time: each one takes the room of all the data. Nothing in the file says who made it, so note where each one comes from, or send them to a place where a file cannot be replaced.

What stays open, and why it matters who can merge:

- **Whoever can merge can run code on this server**, and with [previews](#what-previews-open) whoever can push a branch. The engine checks that a commit is a merged pull request, not that it is
  harmless. Protect the branch on GitHub, and require reviews if you are several.
- A build runs the code of the repo and of its packages. It can read `build.env` and use the Internet. In `existing` mode it can also reach what
  listens on the server's Docker address.
- The Next.js template refuses a repo without a lock file, so a build takes the versions you tried. It follows `node:24-alpine`: each build takes the
  security fixes of Node, so two builds of one commit can differ by them. Write a digest after the tag in the Dockerfile of the site to fix it, and
  change it yourself from then on.
- With the `dockerfile` template, the repo writes its own Dockerfile. It can start from the image of another site of this server,
  or, with a `# syntax` line of its own, reach the build cache of another one. Put on one server only sites whose maintainers trust each other.
- A running site can read its `runtime.env` and send it anywhere: outgoing traffic is not filtered.
- In `tunnel` mode, a site that floods the proxy with the name of another one can make the page checks of that one fail, so its deployments wait. Its visitors see nothing.
- Hiding values in logs protects from accidents. Code that wants to leak a value can write it in a way nobody recognises.
- The first start and `sites adopt` trust the branch as it is that day.
- Whoever takes the key of the GitHub App can read every repo it was given, until you delete the key on the page of the app. Give it only the repos you deploy.
- Root, and anyone in the `docker` group, can read every value with `docker inspect`.
- With [alerts](#alerts), the names of your sites, commit titles, authors and reasons go to the service you chose, and stay there. Whoever takes a token of `alerts.conf` can write in your chat in the name of the server,
  and with the one of a Telegram bot read what is written to it. An address in a title can be opened from the message: read where it leads.

## Tests

```sh
npm run test:engine                       # everything, in a minute or two, no Docker needed
python3 engine/tests/test_deploy.py -v    # one file
```

They need Python 3.10, git 2.38 and gpg. They use real git repos with signed merges, a real local web server, and
`install.sh` in a temporary folder. Docker, Traefik, systemd, apt and the firewall are replaced: what they really do can only be seen on a server.
