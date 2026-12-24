# Deployments: what the server tells the dashboard

The dashboard never touches Docker, Git or SSH. The machine that builds the sites writes in a folder, and the
dashboard reads that folder, read-only. Set `DEPLOYS_DIR` to the folder. Without it, the dashboard shows analytics only.
What a person asks for on the dashboard goes the other way, through [a folder of its own](#requests-what-the-dashboard-asks-for).

```
$DEPLOYS_DIR/
  state.json
  repos.json                       the repos a person can import. Not always there, see below
  logs/<project>/<release>.log     build log of one release, already cleaned of secret values, 200 KB at most.
                                   While a release is built, its log can be there and grow
  logs/<project>__<preview>/<release>.log    the same, for a release of a preview
  app-logs/<project>.json          what the app of a project writes, only while someone looks at it. See "The log of an app"
  app-logs/<project>__<preview>.json         the same, for a preview
```

`state.json` is replaced in one move (written aside, then renamed). Times are milliseconds since 1970. A value that is
not known is `null`.

```json
{
  "version": 2,
  "at": 1797937000000,
  "server": { "name": "my server", "disk": 0.34, "memory": 0.41, "load": 1.2, "cpus": 4 },
  "projects": [
    {
      "name": "my-site",
      "domain": "www.example.com",
      "status": "online",
      "repo": "me/my-site",
      "branch": "main",
      "auto": true,
      "blocked": null,
      "current": "20261222T104702",
      "building": null,
      "alert": null,
      "env": { "runtime": ["API_KEY"], "build": ["NEXT_PUBLIC_API"] },
      "releases": [
        { "id": "20261222T104702", "at": 1797936422000, "status": "ready", "seconds": 73, "commit": "1f2e3d4", "environment": "production", "title": "New home page (#24)", "pr": 24, "branch": "main", "author": "Ann", "log": true }
      ],
      "previews": {
        "missing": ["STRIPE_KEY"],
        "problem": null,
        "list": [
          {
            "name": "pr-25",
            "domain": "pr-25-my-site.example.dev",
            "branch": "new-footer",
            "pr": 25,
            "status": "online",
            "current": "20261222T113015",
            "building": null,
            "alert": null,
            "releases": [
              { "id": "20261222T113015", "at": 1797939015000, "status": "ready", "seconds": 64, "commit": "9be01d2", "environment": "preview", "title": "New footer", "pr": 25, "branch": "new-footer", "author": "Ann", "log": true }
            ]
          }
        ],
        "past": [
          { "name": "pr-24", "id": "20261222T101200", "at": 1797934320000, "status": "ready", "seconds": 66, "commit": "11aa22b", "environment": "preview", "title": "New home page", "pr": 24, "branch": "home", "author": "Ann", "log": false }
        ]
      }
    }
  ],
  "requests": {
    "allowed": ["redeploy", "rollback"],
    "last": [
      { "id": "9f86d081884c7d659a2feaa0c55ad015", "kind": "redeploy", "project": "my-site", "at": 1797936349000, "by": "me", "status": "done", "message": null }
    ]
  }
}
```

A reader accepts versions 1 and 2. Version 1 has no `requests` and no `id` in `building`.

| Field | Values |
| --- | --- |
| `status` | `online`, `down` (running but unhealthy, or stopped by itself), `stopped` (never started) |
| `auto` | `false` when merges on GitHub do not start a deployment: not connected yet, a pause chosen in the config, or `blocked` |
| `blocked` | `null`, or `{ "since": ms, "reason" }` when merges stopped arriving more than 10 minutes ago, GitHub refusing the key for instance |
| `current` | the release now serving visitors, or `null` |
| `building` | `null`, or `{ "id": "20261222T104702", "since": ms, "commit": "1f2e3d4", "title": "...", "pr": 24, "branch": "main", "author": "Ann" }` while a release is being built. `id` is the release and the name of its log, or `null` |
| `alert` | `null`, `{ "kind": "failed", "commit", "reason", "broken" }` (the last release did not go live, the old one still runs) or `{ "kind": "refused", "commit", "reason", "broken" }` (a commit that is not a merged pull request; later merges wait until someone accepts it). `broken` is `true` when what is in service was checked and does not work either: it is said before any other alert, until a check goes well |
| `env` | names only, never values |
| `releases` | newest first, the last 50 and always the one in service. `ready` (went live), `failed` (never went live), `restored` (an older release put back). `environment` is `production`, or `preview` for a version visitors of the domain never get; when it is missing, `production`. `author` is the author of the commit, as git names them. `branch` and `author` are `null` when they are not known |
| `previews` | `null` when the site has none turned on, or when the field is missing. See [previews](#previews) |
| `requests.allowed` | what a person may ask for on the dashboard: `new`, `redeploy`, `rollback`, `logs`. Empty: nothing. A reader leaves out a word it does not know |
| `requests.last` | the last 20 requests, newest first. `at` is when the server read it. `status`: `running`, `done`, `failed` (it was tried) or `refused` (nothing was done). `message` is one sentence, or `null`. `kind`, `project` and `by` are `null` when the request did not say them properly. `by` is what the dashboard wrote, not a proof |

On the first page, a project and the analytics site with the same domain, with or without `www.`, share one card. The others
have a card each.

When `at` is more than 5 minutes old, the dashboard says so and shows the state of every project as unknown. When the file is
missing or cannot be read, it says that too, and tries again every 4 seconds.

## Previews

A preview is a version of a site at an address of its own, behind a password: an open pull request, or a branch that the config names. It never
changes `status`, `current`, `building`, `alert` or `releases` of the project, which only speak of production.

| Field | Values |
| --- | --- |
| `missing` | names of the variables that production has and that previews do not. Never a value |
| `problem` | `null`, or one sentence: why this site can have no preview at all |
| `list` | the previews that exist now, the branches of the config first, then the pull requests, the newest first. Maybe empty |
| `list[].name` | `pr-25`, or the name of a branch in small letters, digits and dashes. It is part of the path of the logs |
| `list[].domain` | where it answers, always over https. The browser asks for the password, which is not in this file |
| `list[].pr` | the number of the pull request, or `null` for a branch of the config |
| `list[].status` | as for a project. `stopped`: its first build has not ended, or failed |
| `list[].current`, `building`, `alert`, `releases` | as for a project. An alert is always `failed`. The last 10 releases, with the one online always among them |
| `past` | the last 50 releases of the previews that left, newest first, each with the `name` of its preview. They have no log any more |

A release has the same `id` as another one only when they belong to two different lists: production, or two previews.

## Deployments made before this server

The deployments another host made are not in this folder: nothing can be done with them. `scripts/vercel.mjs` saves the ones of Vercel, with their branch and
their environment, and puts them in the database of the dashboard, next to the imported visits. The Deployments page lists them after the ones of this server.

## The repos a person can import

`repos.json`, next to `state.json`, is there when the server has a GitHub App and allows `new`. The list is read again on GitHub
every 10 minutes: `at` is the last time. When GitHub does not answer, the old list stays.

```json
{
  "version": 1,
  "at": 1797937000000,
  "repos": [
    { "name": "me/my-site", "branch": "main", "private": true, "project": "my-site" },
    { "name": "me/shop", "branch": "main", "private": false, "project": null }
  ],
  "install": "https://github.com/apps/my-server/installations/new"
}
```

`branch` is the main branch of the repo. `project` is the site that already uses it, or `null`. `install` is the page where the owner gives more
repos to the app, or `null`.

## Requests: what the dashboard asks for

The dashboard runs no command. It writes one file per request in a folder of its own, `REQUESTS_DIR`, and the server reads it. This folder is not in
`DEPLOYS_DIR`, which stays read-only. `requests.allowed` in `state.json` says what the server accepts.

A request is a file `<id>.json`, where the id is 32 characters among `0-9a-f`, picked at random. It is written as `<id>.tmp`, then renamed. 8 KB at most.

```json
{ "version": 1, "id": "9f86d081884c7d659a2feaa0c55ad015", "at": 1797936348000, "by": "me", "kind": "redeploy", "project": "my-site" }
```

| `kind` | More fields | Does the same as |
| --- | --- | --- |
| `new` | `repo` (`"me/shop"`, one of `repos.json`), `branch`, `domain`, `aliases` (a list, maybe empty) | `sites new`: the site is prepared, never started. A person then types `sites env <project> edit` and `sites start <project>` |
| `redeploy` | none | `sites redeploy <project>` |
| `rollback` | `release`, an id of `releases` | `sites rollback <project> <release>` |
| `logs` | `preview`, the name of a preview, or `null` for production | `sites logs <project>`, for 90 seconds. See [the log of an app](#the-log-of-an-app) |

`by` is the login of the person, or `null`. Every field is required and no other is accepted.

The server removes the file, then acts: a request is never done twice. It appears in `requests.last` within a few seconds, with its id. It is refused when it is
older than 10 minutes, when a field is wrong, when its site is already being deployed, or when three other requests are being done. Nothing waits in line: the
person asks again.

A request for `logs` follows none of this: it is never in `requests.last`, it is not one of the three, and it is accepted during a deployment.

## The log of an app

A request for `logs` makes the server write `app-logs/<project>.json` (`<project>__<preview>.json` for a preview) within a few seconds, and again each time the app writes,
every 2 seconds at most. 90 seconds after the last request, the file is removed. The page asks again every 30 seconds while it is open and visible, and the
dashboard leaves one request for all the people who look at the same log. The server follows five logs at the same time: one more takes the place of the one
asked for the longest ago, whose file is removed. A request for a site or a preview that does not exist is left out, and so is each one when `logs` is not in
`requests.allowed`. The journal says why, and no file comes.

Only root and the group of the folder `REQUESTS_DIR` can open the folder `app-logs`: what an app writes often holds personal data.

```json
{
  "version": 1,
  "project": "my-site",
  "preview": null,
  "until": 1797937090000,
  "status": "running",
  "message": null,
  "copies": [{ "name": "a1", "status": "running" }, { "name": "a2", "status": "restarting" }],
  "cut": true,
  "lines": [
    { "at": "2026-12-22T11:55:37.123456789Z", "copy": "a1", "text": "GET /cart 200 in 12ms" }
  ]
}
```

| Field | Values |
| --- | --- |
| `until` | when the file is removed, unless someone asks again. A reader takes a file whose time is over for one that is not there |
| `status` | `running`, `restarting` (it stops and starts again), `stopped`, `absent` (no container: never started, or its first build has not ended), `unknown` (Docker does not answer). With several copies, the first of this list that one of them has |
| `message` | `null`, or one sentence: why Docker did not give the log |
| `copies` | empty for a site with one container. Otherwise each copy that visitors are sent to |
| `cut` | `true` when the app wrote more before the first line |
| `lines` | the last 500 at most and 200 KB in all, the oldest first. A line of more than 2000 characters is cut, and says so |
| `lines[].at` | when Docker got the line, in UTC and to the nanosecond, so that lines of the same millisecond keep their order. This is the only time that is not a number |
| `lines[].copy` | the name of a copy, or `null` for a site with one container |
| `lines[].text` | one line without the values of the env files ([what is recognised](../engine/README.md#what-the-buttons-open)), terminal codes, control or invisible characters. It is still the text of a stranger: a reader shows it as text |

A line can come after another one that is more recent, when a copy or an output is late: a reader puts each line at its place.
