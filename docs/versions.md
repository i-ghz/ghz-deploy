# Versions: update, go back, and what you can build on

What changed in each version is in [CHANGELOG.md](../CHANGELOG.md). A version is a tag of this repository, such as `v0.1.0`. Its number is written in one place, `version` in `package.json`.

This project was published once, as version 0.1.0. The next versions are the ones that you make in your copy: `git pull` below brings what it holds.

While the first number is 0, the second one goes up when an update asks something from you, and the third one when it does not.
What it asks is written first in the changelog, under "Before you update".

## Update the dashboard

The database is brought up to date when the new version starts. An older version may not read it afterwards, so copy it first, while the dashboard is stopped.

Next to the engine:

```sh
git -C ghz-deploy pull
sudo ./ghz-deploy/engine/install-dashboard
```

It copies the database in `/opt/dashboard/data/before`, in place of the copy of the run before. When the new version does not start, the one before comes back with that copy.

With Docker, without the engine, in the folder of your copy:

```sh
export COMPOSE_FILE=docker-compose.example.yml
docker compose stop
docker compose run --rm dashboard sh -c 'ls /data/analytics.db && rm -rf /data/before && mkdir /data/before && cp /data/analytics.db* /data/before/'
git pull
docker compose up -d --build
```

The copy is in the same volume as the database: it is there to go back, and it is not a backup. Remove it when you no longer need it.

Without Docker: stop the server, copy `data/analytics.db` and the files whose names start the same way, run `git pull`, then start the server.

## Update the engine

```sh
git -C ghz-deploy pull
sudo ./ghz-deploy/engine/install.sh
```

The script first reads your config with the new code, and stops before it changes anything when that code refuses it. Your config, your env files, your sites and your proxy files are left alone.
`sites --version` says which version is installed. [engine/README.md](../engine/README.md#install) says how to compare the proxy files when they changed.

## Go back

`git tag` lists the versions. Take the one you had.

The dashboard loses what it measured since the copy. When the second `docker compose` command answers `No such file or directory`, there is no copy: nothing was erased, and going further would start an older version on a database that it may not read.

Next to the engine:

```sh
cd /opt/dashboard
sudo docker compose -p ghz-dashboard stop
sudo docker compose -p ghz-dashboard run --rm --entrypoint sh dashboard -c 'ls /data/before/analytics.db && rm /data/analytics.db* && cp /data/before/analytics.db* /data/'
git -C ~/ghz-deploy checkout v0.1.0
sudo ~/ghz-deploy/engine/install-dashboard
```

With Docker, without the engine:

```sh
export COMPOSE_FILE=docker-compose.example.yml
docker compose stop
docker compose run --rm dashboard sh -c 'ls /data/before/analytics.db && rm /data/analytics.db* && cp /data/before/analytics.db* /data/'
git checkout v0.1.0
docker compose up -d --build
```

The engine:

```sh
git -C ~/ghz-deploy checkout v0.1.0
sudo ~/ghz-deploy/engine/install.sh
```

After a `checkout`, `git pull` answers that you are not on a branch. To take new versions again: `git -C ~/ghz-deploy switch main`, then update as above.

## Remove everything

These steps are for a server that was installed with `direct` or `tunnel`. They follow what the scripts put there, and nobody has run them from start to end yet: read each line before you type it.

1. Copy what you want to keep: [a backup](../engine/README.md#backups), or the folders of the sites in `/opt/sites` and the database in `/opt/dashboard/data`.
2. Take each site away: `sudo sites remove shop`. It says how to erase its data.
3. Stop the timers, then the dashboard and the proxy:

   ```sh
   sudo systemctl disable --now sites-poll.timer sites-report.timer sites-previews.timer sites-backup.timer sites-requests.timer sites-requests.path sites-firewall.service
   sudo docker compose -p ghz-dashboard -f /opt/dashboard/compose.yml down
   sudo docker compose -p proxy -f /opt/proxy/compose.yml down
   sudo docker compose -p tunnel -f /opt/tunnel/compose.yml down   # tunnel mode only
   ```

4. Delete the files: `/usr/local/bin/sites`, `/usr/local/lib/sites`, `/etc/sites`, `/var/lib/sites`, `/var/lib/sites-requests`, `/opt/sites`, `/opt/dashboard`, `/opt/proxy`, `/opt/tunnel`, and the units named `sites*` in `/etc/systemd/system`.
5. Restart the server: the firewall rules of the engine go then. Docker stays.
6. On GitHub, delete the App that you made for the server.

With `existing`, the proxy and its files are yours: skip them, and only take the dashboard and the engine away.

When it stops with `unknown setting`, nothing was changed: that setting came with the version you are leaving. Take it out of `/etc/sites/config.json` and run the script again.
The timers and services that only the newer version had are turned off and removed.

To put back an older version of one of your sites, there is nothing to do here: `sudo sites rollback shop`.

## What you can build on

Two things are made to be read by other programs, and tests hold them:

- [The folder of deployments](deploys.md). `version` in its files changes with the format, and the dashboard still reads the versions before.
- [`GET /api/summary`](measure.md#read-the-figures-from-another-program). Fields are added to it. None is renamed or removed.

The rest can change in any version, and an address that you add is yours to keep stable: the other addresses under `/api/`, that the dashboard calls, the tables of the database, the code of the pages, the names of the Python modules.
