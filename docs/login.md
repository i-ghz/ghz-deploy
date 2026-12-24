# Who can log in

There are two ways in. Set one, or both: then the password is behind a link under the GitHub button.

GitHub is the one to use on the Internet. There is no password to steal, and the two-factor authentication of the GitHub account protects the dashboard too.

1. Open https://github.com/settings/applications/new. The homepage is the address of your dashboard. The callback URL is the same address followed by `/api/login/github/callback`, for instance `https://deploy.example.com/api/login/github/callback`.
2. Register the app, then generate a client secret.
3. Find the number of your account: it is the `id` in `https://api.github.com/users/<your user name>`.
4. Add these lines to `.env`, remove `ADMIN_PASSWORD`, and start the dashboard again. Next to the engine, that file is `/opt/dashboard/.env`, and `sudo ./ghz-deploy/engine/install-dashboard` starts it again:

```
GITHUB_CLIENT_ID=...
GITHUB_CLIENT_SECRET=...
GITHUB_USERS=583231
```

`GITHUB_USERS` lists who may come in, separated by commas. Everybody else is refused, and an empty list turns GitHub off. User names work too, but a name that you give up can be taken by someone else, and a number cannot. GitHub is asked for no permission: the dashboard reads the public profile once and does not keep the token.

A password needs no other service. Take a long one that you use nowhere else, for instance from `openssl rand -base64 24`. If GitHub is down or you lose your account, put `ADMIN_PASSWORD` back in `.env` and start the dashboard again.

An account taken out of `GITHUB_USERS`, or a password taken out of the settings, ends its sessions at the next start.

Google, email codes and company logins are not built in. You can put a login proxy such as Cloudflare Access, Authelia or oauth2-proxy in front. Leave `/t.js` and `/e` open, because the visitors of your sites use them, and `/api/summary` if a program of yours reads it.

## A second factor for the password

It is off until you turn it on, under Login on the first page or in the Settings of any site: type the password again, scan the QR code with an authenticator app, and type the code that the app shows. The login then asks for the password and a code. Logging in with GitHub does not change.

- A code lasts 30 seconds and works once. The one before and the one after are accepted too, so the clock of the phone can be up to 30 seconds early or late. The clock of the server has to be right. If it was ahead when you logged in and is then corrected, codes are refused until it is past that moment again. Recovery codes work meanwhile.
- You get ten recovery codes, shown once. Each one works once in place of a code. For new ones, or for another phone, turn it off, then on again.
- Turning it off asks for the password and a code. Turning it on or off closes every other session.
- With the right password, 30 wrong codes in 24 hours, from all addresses together, are the limit. After that, only a recovery code or GitHub opens the dashboard, until fewer than 30 are left in the last 24 hours. The login page does not say so, because that would tell that the password is right. The page where you turned it on and the log of the server do, from the first wrong code: if it was not you, change `ADMIN_PASSWORD`, and the count starts again.

If you lose the phone and the recovery codes, there is no way back through the web. One command, on the server, turns it off and closes every session. The dashboard can stay on. Take the line of your installation:

```sh
sudo docker exec ghz-dashboard node scripts/second-factor.mjs off                               # next to the engine
docker compose -f docker-compose.example.yml exec dashboard node scripts/second-factor.mjs off  # with Docker, in the folder of the project
DATABASE=data/analytics.db node scripts/second-factor.mjs off                                   # without Docker, with the DATABASE of the dashboard
```

The database holds the key encrypted, and a hash of each recovery code, both made with `SESSION_SECRET`: a copy of the file alone makes no code. If `SESSION_SECRET` changes, no code and no recovery code can be checked, and the password opens nothing. The log says it when the dashboard starts. Put the old secret back, or run the command above and turn it on again. An older copy of the database, put back, brings back what it held that day: a second factor that was off, or recovery codes used since then.
