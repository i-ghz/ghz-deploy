# Security

## Report a problem

Report it in private, on GitHub: open the Security tab of this repository, then "Report a vulnerability". Only the maintainers can read what you write there. If the button is missing, open an issue that only says you have something to report, without any detail.

Write:

- the version or the commit you use, and which part: the dashboard, the tracker or the engine
- the steps, from a fresh installation if you can
- what someone could do with it, and what they need to have first

Use made-up data in place of real visitors, keys and addresses. Try it on your own server only.

## What we do with it

We tell you on the same page whether we could reproduce the problem, and what we intend to do. When it is real, the fix comes in a new version, with an advisory that explains it and names you, if you want that.

There is no bounty, and we cannot promise a date. Fixes are made for the latest version only, on `main` until the first one is released.

## What counts

Anything that breaks a protection these documents promise. For instance:

- reading or changing something in the dashboard without being logged in, or making the browser of a logged-in person do it from another site
- a commit title, a branch, a log or a visit that runs code in the dashboard, or that gets out of its place in a command
- a commit that goes in production without being a merged pull request and without having been accepted
- the value of a variable shown in a log, an error, the dashboard or the list of processes
- a site or a preview that reaches another site, the server, or a variable or a volume of production
- a preview that answers without its password, or one made from a fork
- a request left by the dashboard that makes the engine do something other than what `requests.allow` names
- the tracker keeping something on a device before consent when the site asked it to wait, or an IP address stored with a visit
- someone without an account who stops the server with a few requests

## What does not

These are limits that we know and have written down. Tell us if one of them is wrong or badly explained.

- [What the dashboard does not protect](docs/dashboard-security.md)
- [What the engine does not protect](engine/README.md#limits), [what previews open](engine/README.md#what-previews-open) and [what the buttons open](engine/README.md#what-the-buttons-open)

In short: whoever can merge runs code on the server, whoever can push a branch does too once previews are on, root and the `docker` group read everything, and anyone can send made-up visits.

Also out of scope:

- a flaw in Docker, Traefik, Node, Python or Linux: report it to them. Tell us when our settings make it worse
- a flaw in a site that you deploy
- the output of a scanner without a way to use what it found
