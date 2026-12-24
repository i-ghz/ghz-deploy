# Work on your copy

This repository does not change any more: nobody reads issues or pull requests here. [Fork it](https://github.com/i-ghz/ghz-deploy/fork), or make a repository of your own from it, private if you want. The [MIT license](LICENSE) allows both. What follows is how the project was made, and it goes on working in your copy.

## What you need

Node 22.13 or later. For the engine, also Python 3.10 or later, git 2.38 or later, and gpg. There is nothing to install in the project.

```sh
npm run demo        # the dashboard with made-up data, on http://127.0.0.1:8787, password "demo"
npm run check       # everything that must pass, then what failed and where
```

The browser tests need Playwright. `npm run check` skips them, and says so, when it does not find it: [AGENTS.md](AGENTS.md#see-and-check-a-change) says how to install it.

## Make a change

1. Read [AGENTS.md](AGENTS.md), with or without a coding agent. It says where each thing goes and lists [what must stay true](AGENTS.md#what-must-stay-true): no dependency, no build step, no number shown that was not measured. For the engine, read [engine/AGENTS.md](engine/AGENTS.md).
2. Work on a branch, on one subject. Leave the lines that your change does not need as they are.
3. Add a test that fails without your change. A security rule always needs one.
4. Run `npm run check` until it ends with "Good.". When something visible changes, look at it in the demo, in dark and light, on a wide screen and at 390 px.
5. Add a line to [CHANGELOG.md](CHANGELOG.md), under "Unreleased", when the person who runs the project will notice the change. Change the README or the page in `docs/` when it is no longer true.
6. In the pull request, say what changes for that person, how you tried it, and what you could not try. The template asks for it.

The tests start no container and change nothing on the machine. What Docker, Traefik, systemd and the firewall really do is only seen on a server. If a change touches one of them, look at it on a server before you merge it.

Use made-up names, `example.com` and `example.org` in code, tests and screenshots. `npm run check:public` looks for email addresses, public IP addresses, home folders and keys. It does not read pictures.

## With a coding agent

The project is laid out for it. Read the whole diff before you merge it: the engine runs as root on your server.

## What GitHub runs

Each pull request to `main` runs [the same check](.github/workflows/check.yml) on Ubuntu 24.04 with the browser tests, on Node 22.13 and 24, then starts the Docker image and has systemd read the units. A fork has it turned off until you allow it in its Actions tab. It never ran in this repository, so its first run in yours can need a correction.

## Licenses

The project ships no font and no icon set: it uses the fonts of the device, and its icons are paths in `public/ui/bricks/icon.js`. The only files that come from someone else are the public keys of GitHub, in `engine/github/`. If you publish your copy, keep the [license](LICENSE), and add the one of each file, icon or piece of code that is not yours.

## Release a version

1. In a pull request, set `version` in `package.json`, and turn "Unreleased" in the changelog into that version and its date: `## 0.2.0 (2027-01-31)`. What the people who run it have to do goes first, under "Before you update". A test compares the two files.
2. Once it is merged:

   ```sh
   git switch main && git pull
   node scripts/release.mjs v0.2.0     # says what is missing, or that it is ready
   git tag -a v0.2.0 -m v0.2.0
   git push origin v0.2.0
   ```

3. The tag runs the whole check again, and compares itself with `package.json`, the changelog and `main`. When it is green:

   ```sh
   node scripts/release.mjs notes | gh release create v0.2.0 --verify-tag --title v0.2.0 --notes-file -
   ```

A tag that was pushed is never moved. When a release is wrong, make the next one.
