// Deployments, read from the folder the build machine writes: state.json, repos.json, logs/ and app-logs/. The contract is in
// docs/deploys.md. Read only: what the dashboard may ask for is written elsewhere, by requests.mjs.
// Titles, reasons and logs come from commits and builds: they are plain text, escaped by the dashboard.
import { readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { tagOf } from './http.mjs';
import { W } from './words.mjs';

const STALE_AFTER = 5 * 60_000;
const LOG_MAX = 400_000; // characters; the build machine already stops at 200 KB
const LINES_MAX = 500, LINE_MAX = 4100; // of the log of an app. The engine cuts a line after 2000 characters, and JavaScript counts some of them twice

// These three become parts of a file path: no slash, and never a dot first.
const PROJECT_NAME = /^[A-Za-z0-9][\w.-]{0,99}$/;
const RELEASE_ID = /^[A-Za-z0-9][\w-]{0,99}$/;
const PREVIEW_NAME = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/;
/** A domain and nothing after it, as in engine/sites/config.py. The one of a preview becomes a link. */
export const DOMAIN = /^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$/;

export const VERSIONS = [1, 2]; // of state.json. The second one adds the id of the build going on, and the requests
/** What the dashboard can ask of the engine (requests.mjs). The engine says which of them it takes. */
export const KINDS = ['new', 'redeploy', 'rollback']; // and "logs", which is apart: it changes nothing, and has no button
export const REQUEST_ID = /^[0-9a-f]{32}$/;
const REPO = /^[A-Za-z0-9][\w-]*\/[\w.-]+$/;
const INSTALL = /^https:\/\/github\.com\/(?:apps|github-apps)\/[\w-]+\/installations\/new$/; // it becomes a link

export const matches = (re, v) => typeof v === 'string' && re.test(v);
const list = (v) => (Array.isArray(v) ? v : []);
const object = (v) => (v && typeof v === 'object' && !Array.isArray(v) ? v : null);
const objects = (v) => list(v).filter(object);
const text = (v, max = 300) => (typeof v === 'string' && v.trim() ? v.trim().slice(0, max) : null);
const number = (v) => (Number.isFinite(v) ? v : null);
const oneOf = (v, allowed) => (allowed.includes(v) ? v : null);
// Names only: if "NAME=value" ever slips in, the value is dropped here.
const names = (v) => list(v).filter((x) => typeof x === 'string').map((x) => x.split('=')[0].trim()).filter((x) => /^[A-Za-z_]\w{0,99}$/.test(x));

/** A domain without `www.`, to compare a project with a site. */
const bare = (domain) => String(domain ?? '').toLowerCase().replace(/^www\./, '');

// Each function below keeps the fields of the contract and nothing else. A new field starts here.
const cleanServer = (s) => object(s) && { name: text(s.name, 80), disk: number(s.disk), memory: number(s.memory), load: number(s.load), cpus: number(s.cpus) };

const cleanCommit = (c) => ({ commit: text(c.commit, 40), title: text(c.title), pr: number(c.pr), branch: text(c.branch, 200), author: text(c.author, 100) });

const cleanRelease = (r) => ({ id: r.id, at: number(r.at), status: oneOf(r.status, ['ready', 'failed', 'restored']), seconds: number(r.seconds), environment: oneOf(r.environment, ['production', 'preview']) ?? 'production', ...cleanCommit(r), log: r.log === true });

const cleanAlert = (a) => (object(a) && oneOf(a.kind, ['failed', 'refused']) ? { kind: a.kind, commit: text(a.commit, 40), reason: text(a.reason, 500), broken: a.broken === true } : null);

/** What a project says of its version in production, and a preview of its own. */
const cleanRun = (p) => ({
  status: oneOf(p.status, ['online', 'down', 'stopped']),
  current: text(p.current, 100),
  building: object(p.building) && { id: matches(RELEASE_ID, p.building.id) ? p.building.id : null, since: number(p.building.since), ...cleanCommit(p.building) },
  alert: cleanAlert(p.alert),
  releases: objects(p.releases).filter((r) => matches(RELEASE_ID, r.id)).map(cleanRelease),
});

// Whatever its release says, a preview is never production, and its commits are never refused. One that left has no log any more.
const ofPreview = (r) => ({ ...r, environment: 'preview' });
const cleanPreview = (v) => {
  const run = cleanRun(v);
  return { name: v.name, domain: matches(DOMAIN, v.domain) ? v.domain : null, branch: text(v.branch, 200), pr: number(v.pr), ...run, alert: run.alert?.kind === 'failed' ? run.alert : null, releases: run.releases.map(ofPreview) };
};
const cleanPreviews = (p) => object(p) && {
  missing: names(p.missing),
  problem: text(p.problem, 500),
  list: objects(p.list).filter((v) => matches(PREVIEW_NAME, v.name)).map(cleanPreview),
  past: objects(p.past).filter((r) => matches(PREVIEW_NAME, r.name) && matches(RELEASE_ID, r.id)).slice(0, 50).map((r) => ({ name: r.name, ...ofPreview(cleanRelease(r)), log: false })),
};

const cleanProject = (p) => ({
  name: p.name,
  domain: text(p.domain, 200),
  repo: text(p.repo, 200),
  branch: text(p.branch, 100),
  auto: p.auto !== false,
  blocked: object(p.blocked) && { since: number(p.blocked.since), reason: text(p.blocked.reason, 500) },
  env: { runtime: names(p.env?.runtime), build: names(p.env?.build) },
  ...cleanRun(p),
  previews: cleanPreviews(p.previews),
});

const cleanRequest = (r) => ({
  id: r.id,
  kind: r.kind,
  project: matches(PROJECT_NAME, r.project) ? r.project : null,
  at: number(r.at),
  by: text(r.by, 80),
  status: oneOf(r.status, ['running', 'done', 'failed', 'refused']) ?? 'running',
  message: text(r.message, 500),
});
const cleanRequests = (r) => ({
  allowed: list(r?.allowed).filter((kind) => KINDS.includes(kind)),
  logs: list(r?.allowed).includes('logs'),
  last: objects(r?.last).filter((x) => matches(REQUEST_ID, x.id) && KINDS.includes(x.kind)).slice(0, 20).map(cleanRequest),
});

// What an app writes is the text of a stranger. The engine takes these characters away; they are never sent to a browser anyway:
// controls, and those that show nothing or change the order of the others.
const HIDDEN = /[\x00-\x08\x0a-\x1f\x7f-\x9f\u2028\u2029\ufff9-\ufffb\p{Default_Ignorable_Code_Point}]/gu;
const AT = /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{9}Z$/, COPY = /^[ab][1-8]$/;
const DOING = ['running', 'restarting', 'stopped', 'absent', 'unknown'];
const cleanLine = (l) => ({ at: l.at, copy: matches(COPY, l.copy) ? l.copy : null, text: typeof l.text === 'string' ? l.text.replace(HIDDEN, '').slice(0, LINE_MAX) : '' });
const cleanAppLog = (d) => ({
  status: oneOf(d.status, DOING) ?? 'unknown',
  message: text(d.message, 500)?.replace(HIDDEN, '') ?? null,
  copies: objects(d.copies).filter((c) => matches(COPY, c.name)).slice(0, 8).map((c) => ({ name: c.name, status: oneOf(c.status, DOING) ?? 'unknown' })),
  cut: d.cut === true,
  lines: objects(d.lines).filter((l) => matches(AT, l.at)).slice(-LINES_MAX).map(cleanLine),
});

const cleanRepo = (r) => ({ name: r.name, branch: text(r.branch, 200), private: r.private === true, project: matches(PROJECT_NAME, r.project) ? r.project : null });

/** Which project: the one with the domain of a site, or the one with a name. */
export const ofSite = (site) => (p) => !!p.domain && bare(p.domain) === bare(site.domain);
export const named = (name) => (p) => p.name === name;

/** Is there a log to read, of production or of a preview? */
export const hasLog = (p) => [p, ...(p?.previews?.list ?? [])].some((x) => x?.building?.id || x?.releases.some((r) => r.log));

export function deploys(dir) {
  /**
   * Everything the server says: { at, stale, server, projects, requests }, with only what the contract allows. `at` is null
   * when state.json is missing, half-written or of an unknown version: nothing is known right now.
   */
  function read() {
    try {
      const state = object(JSON.parse(readFileSync(join(dir, 'state.json'), 'utf8')));
      if (VERSIONS.includes(state?.version) && number(state.at) != null && Array.isArray(state.projects)) {
        return {
          at: state.at,
          stale: Date.now() - state.at > STALE_AFTER,
          server: cleanServer(state.server),
          projects: objects(state.projects).filter((p) => matches(PROJECT_NAME, p.name)).map(cleanProject),
          requests: cleanRequests(state.requests),
        };
      }
    } catch {}
    return { at: null, stale: false, server: null, projects: [], requests: cleanRequests(null) };
  }

  return {
    /** Is the feature on: DEPLOYS_DIR is set and the folder is there. */
    enabled: () => !!dir && !!statSync(dir, { throwIfNoEntry: false })?.isDirectory(),

    /** For the list of projects (lib/projects.mjs). */
    read,

    /** What the "Deployments" tab of one project shows. */
    view(which) {
      const { at, stale, projects } = read();
      return { at, stale, project: projects.find(which) ?? null };
    },

    /** The repos the GitHub App of the engine can read: { at, repos, install }. Null without an app: the file is not there. */
    repos() {
      try {
        const file = object(JSON.parse(readFileSync(join(dir, 'repos.json'), 'utf8')));
        if (file?.version !== 1 || !Array.isArray(file.repos)) return null;
        return { at: number(file.at), repos: objects(file.repos).filter((r) => matches(REPO, r.name)).map(cleanRepo), install: matches(INSTALL, file.install) ? file.install : null };
      } catch {
        return null;
      }
    },

    /**
     * The build log of one release of that project, or of the one being built: { text, tag }, or null. The tag changes with
     * the text. The log of a build that has just started can be missing for a moment: it is empty.
     * `preview`: the name of the preview it belongs to. The same id can exist in production, so one is never read for the other.
     */
    log(which, id, preview = null) {
      if (!matches(RELEASE_ID, id)) return null;
      const project = read().projects.find(which);
      const from = preview == null ? project : project?.previews?.list.find((v) => v.name === preview);
      const running = from?.building?.id === id;
      if (!running && !from?.releases.some((r) => r.id === id && r.log)) return null;
      let text = '';
      try {
        text = readFileSync(join(dir, 'logs', from === project ? project.name : `${project.name}__${from.name}`, `${id}.log`), 'utf8')
          .replace(/\x1b\[[0-9;?]*[A-Za-z]/g, '') // terminal colors
          .slice(-LOG_MAX);
      } catch {
        if (!running) return null;
      }
      return { text, tag: tagOf(text) };
    },

    /**
     * What the app of that project writes, or the one of its preview: { project, log, tag }, or null when there is no such app. The engine writes
     * the file while it is asked for (requests.mjs), then removes it: until it comes, all that is known is { status: 'waiting' }, with a
     * message when this process may not open the folder: it would wait for ever.
     */
    appLog(which, preview = null) {
      const project = read().projects.find(which);
      if (!project || (preview != null && !project.previews?.list.some((v) => v.name === preview))) return null;
      let log = { status: 'waiting' };
      try {
        const file = object(JSON.parse(readFileSync(join(dir, 'app-logs', `${preview == null ? project.name : `${project.name}__${preview}`}.json`), 'utf8')));
        // One whose time is over was left by an engine that stopped.
        if (file?.version === 1 && file.until > Date.now()) log = cleanAppLog(file);
      } catch (e) {
        if (e.code === 'EACCES') log.message = W.requests.notOurs;
      }
      return { project: project.name, log, tag: tagOf(JSON.stringify(log)) };
    },
  };
}
