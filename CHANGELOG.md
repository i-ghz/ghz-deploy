# Changelog

What changed for the person who runs the project, newest first. How to update, how to go back and what the numbers mean: [docs/versions.md](docs/versions.md).

## 0.1.0 (2026-12-24)

The first version. It has two parts, and each works without the other.

### The engine

- Deploys the pull requests merged on GitHub to one Ubuntu 24.04 server. It builds next to the version in service, checks the pages, switches, checks again, and puts the previous version back when something is wrong.
- Refuses a commit that is not the merge of a pull request, until a person accepts it.
- Installs on a new server, with ports 80 and 443 or behind a Cloudflare tunnel, or next to a Docker and a Traefik that already run. `sites adopt` takes charge of a container that another tool started.
- Reads the repos through a GitHub App of yours, or a deploy key for each repo.
- Prepares a site from its repo: Next.js, a build that makes files, a Node server, plain HTML, or a Dockerfile.
- Rolls back without a build, to one of the last 5 versions that worked.
- Runs several copies of a site, and switches without making a visitor wait.
- Shows open pull requests and the branches you name at addresses of their own, behind a password. Off by default.
- Makes previews of a site whose build uses `additional_contexts`, when each one is a folder of the repo or an image with its digest. It says why it refuses the others.
- Adds `sites previews <site> allow` and `forbid`: root lets the previews of a site read one folder of the server that its `compose.yml` names. Off by default, and checked again at each build.
- Sends a message when a deployment fails, a commit is refused, GitHub stops answering, or a backup fails, and another when it is over. Telegram, Discord, Slack, email, or an address of yours. Off by default.
- Makes one encrypted backup of the sites, their data and their settings each night, and puts it back on this server or a new one. The server holds the key that closes it, never the one that opens it. Off by default.
- Refuses to deploy a commit that has Git submodules or files kept in Git LFS, which it cannot read: it would put a site online without them.
- Takes a site away with `sites remove`, and leaves its data until you erase it.
- `sites doctor` says what is wrong on the server and what to type. `sites export` and `sites import` carry the sites to another server.

### The dashboard

- Goes online next to the engine with one command, `engine/install-dashboard`. The same command updates it, and puts the previous version back when the new one does not start.
- Shows the deployments, the previews and the build logs, the names of the variables, and the disk, the memory and the load of the server.
- Shows what an app writes while it runs, live, once the engine allows it. The values of its variables are hidden. Off by default.
- Imports a repo, redeploys and rolls back, for each action that the engine allows. Off by default.
- Measures visits, sources, pages, places, devices, goals, reading and speed, with a script to put in the pages of a site. The script can wait for the consent of the visitor.
- Imports the visits and the list of deployments from Vercel.
- Shows the icon of each site next to its name.
- Gives a summary of every site to a program of yours, at `GET /api/summary`, with a token that only reads.
- Lets you log in with GitHub or with a password. The password can ask for a code from an authenticator app too.
- Takes a name, a logo, colors and sections from `customize.json`, without code.

### For coding agents

- `AGENTS.md` and `engine/AGENTS.md`: a map of the files, the rules that must stay true, which page reads what, and a recipe for each common change.
- Two skills for Claude Code, in `.claude/skills`: change the dashboard, extend the engine.
