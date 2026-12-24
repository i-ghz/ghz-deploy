# Security

Nobody maintains this project. It was published once, as a base to build on: there is nobody to receive a report here, and no fix will come. The copy that you run is yours to look after. If you find a flaw, correct it there, with a test that fails without the correction.

## What stays yours to update

- Traefik and cloudflared are fixed to one exact version, so they never change by themselves. Follow their releases. To take a new one, change the `image:` line, with its digest, in `/opt/proxy/compose.yml` or `/opt/tunnel/compose.yml` on the server, then type `sudo docker compose -f /opt/proxy/compose.yml up -d` (or the other file). The sites stop answering for a few seconds.
- Node and nginx, under your sites and the dashboard: `sudo docker pull node:24-alpine` and `sudo docker pull nginx:stable-alpine-slim`, then `sudo sites redeploy <site>`, and `install-dashboard` again.
- Ubuntu and Docker: the scripts leave the updates of the system to you.

## What must stay true

These documents promise protections. None of the following should be possible, before or after your changes:

- reading or changing something in the dashboard without being logged in, or making the browser of a logged-in person do it from another site
- a commit title, a branch, a log or a visit that runs code in the dashboard, or that gets out of its place in a command
- a commit that goes in production without being a merged pull request and without having been accepted
- the value of a variable shown in a log, an error, the dashboard or the list of processes
- a site or a preview that reaches another site, the server, or a variable or a volume of production
- a preview that answers without its password, or one made from a fork
- a request left by the dashboard that makes the engine do something other than what `requests.allow` names
- the tracker keeping something on a device before consent when the site asked it to wait, or an IP address stored with a visit
- someone without an account who stops the server with a few requests

## What it does not protect

These limits are known and written down:

- [What the dashboard does not protect](docs/dashboard-security.md)
- [What the engine does not protect](engine/README.md#limits), [what previews open](engine/README.md#what-previews-open) and [what the buttons open](engine/README.md#what-the-buttons-open)

In short: whoever can merge runs code on the server, whoever can push a branch does too once previews are on, root and the `docker` group read everything, and anyone can send made-up visits.
