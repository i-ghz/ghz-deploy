// The part of engine/ in `npm run demo`: it takes the requests of the dashboard, writes build logs line by line and answers. The log of
// an app is there while a page asks for it.
// Nothing is built, and nothing leaves the two folders. It runs in the process of the server, so it stops with it.
//
// To see every answer: Demo garden shop fails to build, the other projects work, and a new project with the domain
// taken.example.com is refused. Nobody types `sites start` here: a new project starts by itself after a while.
import { mkdirSync, readFileSync, readdirSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { appLog } from './demo-app-logs.mjs';
import { FAILS, buildLog, logFolder, releaseId } from './demo-deploys.mjs';

/** `pace`: milliseconds between two lines of a log. `startsAfter`: before a new project starts. Returns a function that stops it. */
export function demoEngine(dir, inbox, { pace = 700, startsAfter = 25_000 } = {}) {
  const read = (name) => JSON.parse(readFileSync(join(dir, name), 'utf8'));
  const write = (name, content) => {
    writeFileSync(join(dir, `${name}.tmp`), typeof content === 'string' ? content : JSON.stringify(content, null, 2));
    renameSync(join(dir, `${name}.tmp`), join(dir, name));
  };
  const later = [], builds = [], watched = new Map();
  const wait = (ms, then) => later.push({ at: Date.now() + ms, then });
  /** Change state.json: change(state, project of that name). */
  const update = (name, change) => {
    const state = read('state.json');
    change(state, state.projects.find((p) => p.name === name));
    write('state.json', state);
  };
  const answer = (id, status, message = null) => update('', (state) => Object.assign(state.requests.last.find((r) => r.id === id) ?? {}, { status, message }));

  /** What runs: production of a project or, with a name, one of its previews. */
  const running = (p, preview) => (preview ? p.previews.list.find((v) => v.name === preview) : p);

  function build(name, { commit, title, pr }, done = () => {}) {
    const since = Date.now(), id = releaseId(since);
    update(name, (state, p) => (p.building = { id, since, commit, title, pr }));
    mkdirSync(join(dir, 'logs', name), { recursive: true });
    write(join('logs', name, `${id}.log`), '');
    builds.push({ name, id, since, commit, title, pr, lines: buildLog(name, title), written: 0, done });
  }

  function finish({ name, preview, id, since, commit, title, pr, branch, author, done }) {
    const failed = name === FAILS.project && !preview;
    update(name, (state, project) => {
      const p = running(project, preview);
      p.building = null;
      p.releases.unshift({ id, at: since, status: failed ? 'failed' : 'ready', seconds: Math.max(1, Math.round((Date.now() - since) / 1000)), environment: preview ? 'preview' : 'production', commit, title, pr, branch, author, log: true });
      p.alert = failed ? { kind: 'failed', commit, reason: FAILS.reason } : null;
      if (!failed) Object.assign(p, { current: id, status: 'online' }, preview ? {} : { auto: true });
    });
    done(failed);
  }

  const act = {
    redeploy({ id, project }) {
      const p = read('state.json').projects.find((x) => x.name === project);
      const { commit, title, pr } = p.releases.find((r) => r.status !== 'restored'); // the last merge, even after a rollback
      build(project, { commit, title, pr }, (failed) => answer(id, failed ? 'failed' : 'done', failed ? FAILS.reason : null));
    },
    rollback({ id, project, release }) {
      wait(4 * pace, () => {
        update(project, (state, p) => {
          const { commit, title, pr } = p.releases.find((r) => r.id === release), at = Date.now();
          p.releases.unshift({ id: releaseId(at), at, status: 'restored', seconds: null, commit, title, pr, log: false });
          p.current = p.releases[0].id;
        });
        answer(id, 'done');
      });
    },
    new({ id, project, repo, branch, domain, aliases }) {
      wait(4 * pace, () => {
        if ([domain, ...aliases].includes('taken.example.com')) return answer(id, 'refused', 'taken.example.com is already used by another site of this server.');
        update('', (state) => state.projects.push({ name: project, domain, status: 'stopped', repo, branch, auto: false, blocked: null, current: null, building: null, alert: null, env: { runtime: [], build: [] }, releases: [] }));
        const repos = read('repos.json');
        repos.repos.find((r) => r.name === repo).project = project;
        write('repos.json', { ...repos, at: Date.now() });
        answer(id, 'done');
        wait(startsAfter, () => build(project, { commit: '3e1f0a9', title: 'First version', pr: null }));
      });
    },
  };

  /** The logs of the apps that a page shows, and not one more. */
  function showLogs() {
    if (!watched.size) return;
    const { projects } = read('state.json');
    mkdirSync(join(dir, 'app-logs'), { recursive: true });
    for (const [name, { project, preview, until }] of watched) {
      const file = join('app-logs', `${name}.json`), p = projects.find((x) => x.name === project), app = p && running(p, preview);
      if (app && until > Date.now()) write(file, appLog(project, preview, app));
      else (rmSync(join(dir, file), { force: true }), watched.delete(name));
    }
  }

  function take() {
    for (const file of readdirSync(inbox).filter((f) => f.endsWith('.json'))) {
      const request = JSON.parse(readFileSync(join(inbox, file), 'utf8'));
      rmSync(join(inbox, file));
      const { id, kind, project, at, by, preview } = request;
      if (kind === 'logs') {
        watched.set(logFolder(project, preview), { project, preview, until: Date.now() + 90_000 });
        continue;
      }
      update('', (state) => (state.requests.last = [{ id, kind, project, at, by, status: 'running', message: null }, ...state.requests.last].slice(0, 20)));
      act[kind](request);
    }
  }

  let turn = 0;
  const step = () => {
    turn += 1;
    take();
    showLogs();
    for (const job of later.filter((x) => x.at <= Date.now())) (later.splice(later.indexOf(job), 1), job.then());
    for (const job of builds.filter((x) => !(turn % (x.every ?? 1)))) {
      job.written += 1;
      write(join('logs', logFolder(job.name, job.preview), `${job.id}.log`), job.lines.slice(0, job.written).join('\n'));
      if (job.written >= job.lines.length) (builds.splice(builds.indexOf(job), 1), finish(job));
    }
  };

  // The builds that go on in the demo data: from the lines that are written already, and slowly, to leave time to log in.
  for (const p of read('state.json').projects) {
    for (const x of [p, ...(p.previews?.list ?? [])].filter((x) => x.building)) {
      const { building: b } = x, preview = x === p ? undefined : x.name;
      const written = readFileSync(join(dir, 'logs', logFolder(p.name, preview), `${b.id}.log`), 'utf8').split('\n').length;
      builds.push({ ...b, name: p.name, preview, lines: buildLog(p.name, b.title, { preview, branch: b.branch }), written, every: 3, done() {} });
    }
  }
  const timer = setInterval(step, pace);
  timer.unref();
  return () => clearInterval(timer);
}

// `node --import ./scripts/demo-engine.mjs server.mjs`: next to the server. The tests import this file and start it themselves.
if (process.argv[1]?.endsWith('server.mjs')) demoEngine(process.env.DEPLOYS_DIR, process.env.REQUESTS_DIR);
