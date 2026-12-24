// What the dashboard asks of the engine: prepare a project, build it again, put an older version back. The dashboard runs
// nothing. It leaves one small file per request in REQUESTS_DIR, a folder of its own, and the engine decides: it checks
// everything again, removes the file, does it or refuses, then writes how it went in state.json (docs/deploys.md).
// The checks here are for the person: a wrong field is said at once, next to it.
// The log of an app is asked for in the same folder, and has none of the other rules (watch, below).
import { randomBytes } from 'node:crypto';
import { readFileSync, readdirSync, renameSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { DOMAIN, REQUEST_ID, matches, named } from './deploys.mjs';
import { W } from './words.mjs';

const EXPIRES = 10 * 60_000; // the engine refuses an older file
const NO_END = 60 * 60_000; // no build lasts that long: the engine was stopped in the middle
const MOST_WAITING = 5;
const MOST_DOMAINS = 10;
const REMEMBERED = 50;
// The engine keeps the log of an app for 90 seconds after a request, and follows five of them (engine/sites/applogs.py).
const KEPT = 90_000, MOST_LOGS = 5;
const CLOSED = 10_000; // an open page reads its log every 1 to 4 seconds: after that, nobody has it in front of them
const AGAIN = 25_000; // each page asks every 30 seconds: one file is enough for all those that show the same log

// The same rules as engine/sites/config.py, which has the last word. DOMAIN too.
const NAME = /^[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?$/;
const BRANCH = /^(?!.*(?:\.\.|\/\/|@\{))[A-Za-z0-9][\w./-]{0,199}$/;

/** Said to the person. `field`: the one of the form that is wrong. */
class Refused extends Error {
  constructor(status, message, field = null) {
    super(message);
    Object.assign(this, { status, field, refused: true });
  }
}

const said = (v) => (typeof v === 'string' ? v.trim() : '');
/** "https://Shop.example.com/" is "shop.example.com". An address with a page in it stays as it is, to be refused. */
const domainOf = (v) => said(v).toLowerCase().replace(/^https?:\/\//, '').replace(/\/$/, '');

function domain(value, field, projects) {
  const name = domainOf(value);
  if (!DOMAIN.test(name)) throw new Refused(400, W.requests.badDomain(name.slice(0, 100)), field);
  const owner = projects.find((p) => p.domain?.toLowerCase() === name);
  if (owner) throw new Refused(409, W.requests.domainTaken(name, owner.name), field);
  return name;
}

/** The project of a request about one that runs already. */
function started(asked, { projects }) {
  const project = projects.find(named(asked.project));
  if (!project) throw new Refused(404, W.requests.noProject);
  if (!project.current) throw new Refused(409, W.requests.neverStarted(project.name));
  if (project.building) throw new Refused(409, W.requests.building);
  return project;
}

// One check per kind. Each returns the fields of the file: what the browser sent more than that is left out.
const CHECKS = {
  new(asked, { projects }, repos) {
    const project = said(asked.project), branch = said(asked.branch);
    const repo = repos?.repos.find((r) => r.name === asked.repo)?.name;
    if (!repo) throw new Refused(400, W.requests.badRepo, 'repo');
    if (!NAME.test(project)) throw new Refused(400, W.requests.badName, 'project');
    if (projects.some(named(project))) throw new Refused(409, W.requests.nameTaken(project), 'project');
    if (!BRANCH.test(branch)) throw new Refused(400, W.requests.badBranch, 'branch');
    const main = domain(asked.domain, 'domain', projects);
    const others = Array.isArray(asked.aliases) ? asked.aliases : [];
    if (others.length > MOST_DOMAINS) throw new Refused(400, W.requests.tooManyDomains(MOST_DOMAINS), 'aliases');
    const aliases = others.map((v) => domain(v, 'aliases', projects));
    const twice = aliases.find((v, i) => v === main || aliases.indexOf(v) !== i);
    if (twice) throw new Refused(400, W.requests.domainTwice(twice), 'aliases');
    return { project, repo, branch, domain: main, aliases };
  },
  redeploy: (asked, state) => ({ project: started(asked, state).name }),
  rollback(asked, state) {
    const project = started(asked, state);
    const release = project.releases.find((r) => r.id === asked.release && r.status === 'ready');
    if (!release) throw new Refused(400, W.requests.noRelease);
    if (release.id === project.current) throw new Refused(409, W.requests.isLive);
    return { project: project.name, release: release.id };
  },
};

/** What the dashboard shows of a file. */
const shown = ({ id, kind, project, at, by, domain, aliases }) => ({ id, kind, project, at, by, domain, aliases });

/** Not answered yet: `waiting` for the engine to take it, or `running`. */
const pending = (r) => r.status === 'waiting' || r.status === 'running';

export function requests(dir, deploys) {
  // What this process sent. Between the moment the engine takes a file and the moment it writes state.json, nobody else knows.
  const sent = new Map();

  /** What the disk refuses (a folder of someone else) must not take the deployments down with it. */
  const attempt = (read, otherwise) => {
    try {
      return read();
    } catch {
      return otherwise;
    }
  };
  const enabled = () => !!dir && deploys.enabled() && attempt(() => statSync(dir).isDirectory(), false);
  /** The kinds that can be asked now. None while the server is silent: people would act on what they see, and it is old. */
  const allowed = (state = deploys.read()) => (!enabled() || state.at == null || state.stale ? [] : state.requests.allowed);

  /** May the logs of the apps be shown? */
  const reads = (state = deploys.read()) => enabled() && state.at != null && !state.stale && state.requests.logs;

  /** The files the engine has not taken yet. */
  const files = () => attempt(() => readdirSync(dir), [])
    .filter((f) => f.endsWith('.json') && REQUEST_ID.test(f.slice(0, -5)))
    // The name says the id, not the content: old files are removed by it. null: taken since the folder was listed.
    .map((f) => attempt(() => ({ ...shown(JSON.parse(readFileSync(join(dir, f), 'utf8'))), id: f.slice(0, -5) }), null))
    .filter(Boolean);

  /** Every request that is known, newest first: what the engine wrote, then what it has not said anything about. */
  function list(state = deploys.read()) {
    if (!enabled()) return [];
    const known = new Set(state.requests.last.map((r) => r.id));
    const silent = new Map([...sent.values(), ...files().filter((r) => r.kind !== 'logs')].filter((r) => !known.has(r.id)).map((r) => [r.id, r]));
    const age = (r) => Date.now() - r.at;
    const waiting = [...silent.values()].map((r) => (age(r) > EXPIRES ? { ...r, status: 'failed', message: W.requests.notTaken } : { ...r, status: 'waiting', message: null }));
    const answered = state.requests.last.map((r) => ({
      ...sent.get(r.id), // the domains of a new project
      ...r,
      ...(r.status === 'running' && age(r) > NO_END ? { status: 'failed', message: W.requests.noEnd } : {}),
    }));
    return [...waiting, ...answered].sort((a, b) => b.at - a.at);
  }

  /** Written aside, then renamed: the engine never sees half a file. */
  function write(request) {
    const file = join(dir, request.id);
    try {
      for (const old of files()) if (Date.now() - old.at > EXPIRES) rmSync(join(dir, `${old.id}.json`), { force: true });
      writeFileSync(`${file}.tmp`, JSON.stringify(request), { flag: 'wx', mode: 0o600 });
      renameSync(`${file}.tmp`, `${file}.json`);
    } catch (e) {
      console.error('[requests]', e.message);
      rmSync(`${file}.tmp`, { force: true });
      throw new Refused(500, W.requests.cannotWrite);
    }
  }

  // The logs that the engine follows now: { name: the last request of each, and when a page read it (`seen`) }.
  const watched = new Map();
  const nameOf = (project, preview) => JSON.stringify([project, preview]);
  /** With its file, when the server did not take it: they never add up. */
  const forget = (key) => {
    attempt(() => rmSync(join(dir, `${watched.get(key).id}.json`), { force: true }));
    watched.delete(key);
  };

  /**
   * A page shows the log of an app, and says it again every 30 seconds. It is not a request like the others: nothing changes on the
   * server, it is never in the list, and it never keeps a redeploy waiting.
   */
  function watch({ project: name, preview = null }, by) {
    const state = deploys.read(), project = state.projects.find(named(name)), now = Date.now();
    if (!reads(state)) throw new Refused(404, W.requests.off);
    if (!project || (preview !== null && !project.previews?.list.some((v) => v.name === preview))) throw new Refused(404, W.requests.noApp);
    for (const [key, r] of watched) if (now - r.at >= KEPT) forget(key);
    const key = nameOf(project.name, preview), before = watched.get(key);
    if (!before && watched.size >= MOST_LOGS) {
      if ([...watched.values()].every((r) => now - r.seen < CLOSED)) throw new Refused(429, W.requests.tooManyLogs(MOST_LOGS));
      // The engine drops the one asked for the longest ago. A page that still shows it asks for it again.
      forget([...watched].sort(([, a], [, b]) => a.at - b.at)[0][0]);
    }
    if (!before || now - before.at >= AGAIN) {
      if (before) forget(key);
      const request = { version: 1, id: randomBytes(16).toString('hex'), at: now, by, kind: 'logs', project: project.name, preview };
      write(request);
      watched.set(key, request);
    }
    looks(project.name, preview);
    return { kind: 'logs', project: project.name, preview };
  }

  /** A page has just read this log. */
  function looks(project, preview = null) {
    const r = watched.get(nameOf(project, preview));
    if (r) r.seen = Date.now();
  }

  return {
    allowed,
    reads,
    looks,

    /** For the page of one project: what can be asked, and its last request. */
    of: (project) => ({ allowed: project ? allowed() : [], last: (project && list().find((r) => r.project === project.name)) || null }),

    /** One request, or null: { id, kind, project, at, by, status, message, domain?, aliases? }. */
    find: (id) => (matches(REQUEST_ID, id) && list().find((r) => r.id === id)) || null,

    /**
     * Checks what was asked and writes it for the engine. `by`: from the session. Nothing here waits, so two requests that
     * arrive together are checked one after the other.
     */
    send(asked, by) {
      if (asked?.kind === 'logs') return watch(asked, by);
      const state = deploys.read();
      if (!Object.hasOwn(CHECKS, asked?.kind) || !allowed(state).includes(asked.kind)) throw new Refused(404, W.requests.off);
      const fields = CHECKS[asked.kind](asked, state, asked.kind === 'new' ? deploys.repos() : null);
      const waiting = list(state).filter(pending);
      if (waiting.some((r) => r.project === fields.project)) throw new Refused(409, W.requests.pending);
      if (waiting.filter((r) => r.status === 'waiting').length >= MOST_WAITING) throw new Refused(429, W.requests.tooMany);
      const request = { version: 1, id: randomBytes(16).toString('hex'), at: Date.now(), by, kind: asked.kind, ...fields };
      write(request);
      sent.set(request.id, shown(request));
      if (sent.size > REMEMBERED) sent.delete(sent.keys().next().value);
      return this.find(request.id);
    },
  };
}
