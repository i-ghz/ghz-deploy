# When something does not work

On a server with the engine, start with this command. It changes nothing, puts the most important problem first, and says what to type:

```sh
sudo sites doctor
```

## Visits

### Nothing is counted on my computer

The script does not measure pages opened on `localhost`, `127.0.0.1` or a name in `.local`, so that your own work does not end up in the figures. To try it there, add `data-local` to its tag. Browsers driven by a program are never counted.

### Nothing is counted on the site

1. Open the page and look at the network tab of your browser. `t.js` must answer 200, then a request to `/e` must leave.
2. If `t.js` is blocked, look at the Content-Security-Policy of the site: it must allow the address of the dashboard in `script-src` and `connect-src`. An ad blocker can stop it too: try in a private window without extensions.
3. If `/e` leaves and nothing shows, open the settings of the site in the dashboard. "Visits that were not counted" says how many hits were refused in the last 7 days, and why: a page of another domain, a robot, a page that you excluded, too many hits in a minute.
4. With `data-consent="required"`, a visitor who has not agreed is counted for the day only, and is not recognised the next day.

### Every visitor seems to be the same person

`TRUST_PROXY` does not say what is in front of the dashboard. See [Behind a proxy](dashboard.md#behind-a-proxy).

### The country is unknown

The dashboard does not guess it: something in front has to add it to the request. Cloudflare sends the country when the name of the dashboard goes through its proxy (the orange cloud), then the region and the city once "Add visitor location headers" is on, in Rules, Settings, Managed Transforms. Without Cloudflare, they are not measured.

## Log in

| What you see | What to do |
| --- | --- |
| Nobody can log in, and the log of the dashboard speaks of `SESSION_SECRET` | it is missing, or has less than 32 characters. `openssl rand -hex 32` makes one |
| "Too many tries" | ten wrong passwords or codes came from this address. Wait 15 minutes |
| Every code is refused | look at the time of your phone and of the server first, then see [A second factor for the password](login.md#a-second-factor-for-the-password) |
| GitHub answers, and the dashboard refuses | the name is not in `GITHUB_USERS`. See [Who can log in](login.md) |

The log of the dashboard: `sudo docker logs ghz-dashboard` next to the engine.

## Deployments

### A merge is not deployed

`sudo sites` says why. Only pull requests merged on GitHub with "Squash and merge" or "Create a merge commit" are deployed. These are refused, and the merges after them wait:

- a commit pushed directly to the branch, or a file edited on github.com
- "Rebase and merge"
- a title without the number of its pull request, such as `(#12)`: GitHub adds it, so leave it there when you write the title of a merge

Read the commit, then allow it with `sudo sites accept shop 1f2e3d4`.

### The build fails

`sudo sites build shop` shows its log. The usual causes:

- no lock file in the repo: commit `package-lock.json`, `pnpm-lock.yaml` or `yarn.lock`
- a variable that the build needs: `sudo sites env shop edit` opens `runtime.env`, then `build.env`. What a page reads in the browser (`NEXT_PUBLIC_...`, `VITE_...`) goes in the second one
- not enough memory: a Next.js build commonly needs 1 to 2 GB free

Once it is corrected on the server, `sudo sites redeploy shop` tries again.

### The build works, and the version is refused

The new version is started aside, and its pages must answer 200. If `/` redirects, or has nothing to show, list another page in `check.pages`: see [Add a site](../engine/README.md#add-a-site). `sudo sites logs shop` shows what the app writes.

### The browser says that the certificate is wrong

This is about `direct` mode. The domain must point to the server before the certificate is asked for. `sudo sites doctor` says where it points. Correct the DNS, then ask again with `sudo docker restart traefik`: Traefik does not do it by itself.

### The buttons are not there

Redeploy, roll back and import are off until you allow them on the server: [Buttons on the dashboard](../engine/README.md#buttons-on-the-dashboard).

## Still stuck

[Open an issue](https://github.com/i-ghz/ghz-deploy/issues) with the version (`sudo sites --version`), what you typed and what came back. Read the text before you send it, and take out your domains, addresses and names. For a security problem, read [SECURITY.md](../SECURITY.md) instead.
