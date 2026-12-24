---
name: extend-engine
description: Change the deployment engine in engine/ (the command `sites`), such as a new alert service, a check before a version goes live, a template for a framework, a setting or a subcommand. Use when someone asks to change how sites are built, checked, switched, previewed, backed up or reported.
---

# Extend the engine

Read `engine/AGENTS.md` first. It has the map, the rules that must stay true and a recipe for each common change. The engine runs as root on the server of someone: the rules come before the request.

1. See if a setting is enough: `DEFAULTS` and `SITE` in `engine/sites/config.py` list every one. If it is, give the lines to write in `/etc/sites/config.json` and stop there.
2. Follow the matching recipe. When none matches, find the module that has that job in the map, and change that one.
3. A new right (something the dashboard, a preview or the network may do) is off by default, and `engine/README.md` says what it opens.
4. Write a test that fails without the change, in the file of the module under `engine/tests/`. Run it alone, then `npm run check` until it ends with "Good."
5. Say what was not tried on a server: Docker, Traefik, systemd and the firewall are replaced in the tests.

Never run `sites`, `install.sh` or `install-dashboard` on a real server to try a change, unless you are asked to. `engine/install.sh tunnel --dry-run` changes nothing. Do not commit, push or deploy unless you are asked to.
