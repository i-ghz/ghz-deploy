// Deployments of one project (GET /api/sites/:id/deploys, contract in docs/deploys.md): production, versions, variables.
// The build log is in build-log.js, the previews in previews.js, what can be asked of the server in actions.js. The small
// pieces are used by the list of projects and the server page too.
// Titles, reasons and domains come from commits and settings: always through esc() or `text:`.
import { T } from '../words.js';
import { $, esc, n, dur, ago, date, day, elapsed, tag, state } from '../kit.js';
import { card, note } from '../bricks/card.js';
import { table, bindRowClicks } from '../bricks/table.js';
import { kpi, kpiGrid } from '../bricks/kpi.js';
import { bindCopy } from '../bricks/copy.js';
import { icon } from '../bricks/icon.js';
import { picker, bindPicker } from '../bricks/picker.js';
import { addressOf, itemOf } from '../address.js';
import { bindActions, mayRollback, pending, redeployButton, requestNote, rollbackButton } from './actions.js';
import { steps } from './steps.js';

const D = T.deploys;
const P = T.previews;
const PAGE = 10;

/** Where a project is read: by its analytics site, or by its name when it has none. Then its deployments, and what its app writes. */
const projectPath = (site) => (site.id ? `/api/sites/${site.id}` : `/api/projects/${encodeURIComponent(site.project)}`);
export const deploysPath = (site) => `${projectPath(site)}/deploys`;
export const appLogPath = (site, preview) => `${projectPath(site)}/app-log${preview ? `?preview=${encodeURIComponent(preview)}` : ''}`;

/* Small pieces shared by the blocks */

const link = (url, label) => `<a href="${esc(url)}" target="_blank" rel="noopener">${esc(label)}</a>`;
// Links go to GitHub only, and only from an owner/repo, a hex commit and a whole number. Anything else stays plain text.
const repoUrl = (repo) => (/^[a-z0-9][a-z0-9-]*\/[\w.-]*\w[\w.-]*$/i.test(repo ?? '') ? `https://github.com/${repo}` : null);
export const commitLink = (repo, commit) => (repoUrl(repo) && /^[0-9a-f]{7,40}$/i.test(commit ?? '') ? link(`${repoUrl(repo)}/commit/${commit}`, commit.slice(0, 7)) : esc(commit ?? '–'));
export const prLink = (repo, pr) => (!Number.isInteger(pr) || pr < 1 ? '–' : repoUrl(repo) ? link(`${repoUrl(repo)}/pull/${pr}`, D.pull(pr)) : esc(D.pull(pr)));
const isDomain = (domain) => /^[a-z0-9-]+(\.[a-z0-9-]+)+$/i.test(domain ?? '');
export const domainLink = (domain) => (isDomain(domain) ? link(`https://${domain}`, domain) : esc(domain ?? '–'));
/** The same as a button, for a preview. Nothing when it is not a domain. */
export const openButton = ({ domain, name }) => (!isDomain(domain) ? '' : `<a class="pill" id="open-${esc(name)}" href="https://${esc(domain)}" target="_blank" rel="noopener" title="${esc(domain)}" aria-label="${esc(P.openOne(name))}">${P.open}${icon('external')}</a>`);

export const change = (repo, r) => [r.commit && commitLink(repo, r.commit), r.pr && prLink(repo, r.pr)].filter(Boolean).join(' · ') || '–';
export const titleOf = (r) => r.title ?? r.commit ?? r.id ?? '–';
/** The release that runs: of a project, or of a preview. */
export const live = (p) => p.releases.find((r) => r.id === p.current) ?? null;
export const logAddress = (r) => addressOf({ ...state, tab: 'logs', item: itemOf(r) });
const seconds = (r) => dur(r.seconds == null ? null : r.seconds * 1000);
export const when = (r, site) => (r.at == null ? '' : date(r.at, site.timezone));

export const releaseTag = (r) => (r.status ? tag(...D.release[r.status]) : '–');
export const projectTags = (p) => [p.status && tag(...D.status[p.status]), p.building && tag(D.building, 'amber')].filter(Boolean).join(' ') || '–';

/** The alert that says why this version failed, or nothing: it is about the last one of its commit. */
export const failureOf = (p, r) => (p.alert?.kind === 'failed' && p.releases.find((x) => x.status === 'failed' && x.commit === p.alert.commit)?.id === r.id ? p.alert : null);

/* The blocks */

/** Said first: the state cannot be read, or it is old. Empty the rest of the time. */
export const freshness = {
  id: 'deploy-freshness',
  view: (d) => (d.at == null ? note(D.unavailable) : d.stale ? note(esc(D.stale(ago(d.at)))) : ''),
};

/** What went wrong, in lines of HTML: a failed deployment or a refused commit, then why. */
export const alertLines = (repo, { kind, commit, reason, broken }) => [
  `<b>${broken ? D.broken : kind === 'failed' ? D.failed : D.refused}</b>`,
  D.reason(commit && commitLink(repo, commit), reason && esc(reason)),
].filter(Boolean);

/** The alert of a project or of a preview. The engine has none for a first start that failed. */
export const alertOf = (p) => p.alert ?? (!p.current && p.releases[0]?.status === 'failed' ? { kind: 'failed', commit: p.releases[0].commit } : null);

/** An alert with the way to the log of what failed, when there is one. `preview`: the name of the preview it is about. */
export function problemNote(p, { kind, commit }, lines, preview) {
  const failed = p.releases.find((r) => kind === 'failed' && r.status === 'failed' && r.log && r.commit === commit);
  return note(
    `<div>${lines.filter(Boolean).map((l) => `<div>${l}</div>`).join('')}</div>${failed ? `<a class="pill" href="${esc(logAddress({ ...failed, preview }))}">${D.openLog}</a>` : ''}`,
    kind === 'failed' ? 'red deploy-note' : 'deploy-note',
  );
}

function alertNote(p) {
  const alert = alertOf(p);
  return !alert ? '' : problemNote(p, alert, [
    ...alertLines(p.repo, alert),
    alert.kind === 'refused' ? D.refusedNext : '',
    p.current && p.status === 'online' && !alert.broken ? D.oldStays : '',
  ]);
}

/** What is being built, for how long, and the way to its log: `href`, when the engine gives the id of the build. */
export const buildingNote = ({ repo, building: b }, href = b?.id && logAddress(b)) => !b ? '' : `<div class="deploy-building"><span class="dot"></span><div>
  <div>${D.buildingSince(elapsed(b.since))}</div>
  <div class="small muted">${[b.title && esc(b.title), change(repo, b)].filter(Boolean).join(' · ')}</div></div>
  ${href ? `<a class="pill" href="${esc(href)}">${D.followLog}</a>` : ''}</div>`;

export const production = {
  id: 'deploy-production',
  view(d, site) {
    if (d.at == null) return '';
    const p = d.project;
    if (!p) return card({ title: D.production, body: `<p>${esc(D.noProject(site.domain))}</p><p class="muted">${esc(D.noProjectHint)}</p>` });
    const r = live(p);
    return card({
      title: D.production,
      actions: `<div class="tags">${projectTags(p)}${redeployButton(d)}</div>`,
      body: `<div class="deploy-now">
        ${p.status === 'down' ? note(D.down, 'red') : ''}
        ${requestNote(d)}
        ${alertNote(p)}
        ${buildingNote(p)}
        ${!p.current ? `<p class="muted">${D.noCurrent}</p>${toStart(d) ? `<div><h3>${T.steps.title}</h3><p class="small muted">${T.steps.hint}</p></div>${steps({ project: p.name, domains: p.domain ? [p.domain] : [] })}` : ''}` : `<div><div class="small muted">${D.col.current}</div><h3>${esc(r ? titleOf(r) : p.current)}</h3></div>`}
        ${!r ? '' : kpiGrid([
          kpi({ label: D.when, value: `<span title="${esc(when(r, site))}">${esc(ago(r.at))}</span>` }),
          kpi({ label: D.took, value: r.seconds == null ? `<span class="dim small">${T.notMeasured}</span>` : esc(seconds(r)) }),
          kpi({ label: D.commit, value: commitLink(p.repo, r.commit) }),
          kpi({ label: D.pr, value: prLink(p.repo, r.pr) }),
        ], 'deploy-facts')}
        ${p.blocked ? note(`<div><b>${esc(D.blocked(p.blocked.since == null ? '' : ago(p.blocked.since)))}</b></div>${p.blocked.reason ? `<div>${esc(p.blocked.reason)}</div>` : ''}`)
          : p.auto ? '' : `<p class="small muted">${D.manual}</p>`}
      </div>`,
    });
  },
  bind(d, site, ui) {
    bindActions(d, site, ui);
    bindCopy();
  },
};
/** Its first start is still to be done by hand. Said on a server whose engine takes requests: the commands are its own. */
const toStart = (d) => !!d.requests?.allowed.length && !d.project.building;

/** What goes on, above the versions: a request, a build, or why the last one did not go live. */
export const building = {
  id: 'deploy-building',
  view(d) {
    const p = d.project;
    if (!p) return '';
    const going = requestNote(d) + buildingNote(p);
    return (going && (p.building || pending(d.requests?.last)) ? card({ body: going }) : going) + (p.building ? '' : alertNote(p));
  },
};

/** Ready, then how long the build took. */
const outcome = (r) => {
  const [word, color] = D.release[r.status] ?? ['–', ''], label = word[0].toUpperCase() + word.slice(1);
  return `<span class="outcome"><span class="dot ${color || 'none'}"></span>${esc(label)}</span>${r.seconds == null ? '' : `<div class="small muted">${esc(seconds(r))}</div>`}`;
};
/** For whom. Only production is ever "live": a preview that runs is "online", at its own address. */
const environment = (p, r) => tag(D.environment[r.environment] ?? '–') + (p && r === live(p) ? ` ${tag(D.live, 'blue')}` : r.online ? ` ${tag(...P.status.online)}` : '');

/** Versions as rows. The ones with a build log open it. `back`: the last column, to put one back. */
const versions = (p, rows, site, back, empty = D.noReleases) => table({
  records: true,
  rows,
  empty,
  rowAttrs: (r) => (r.log ? `class="click" tabindex="0" id="release-${esc(itemOf(r))}" data-log="${esc(logAddress(r))}"` : ''),
  columns: [
    { label: D.col.title, className: 'title', html: (r) => `<div>${esc(titleOf(r))}</div><div class="small muted">${change(p?.repo, r)}</div>` },
    { label: D.col.status, className: 'state', html: outcome },
    { label: D.col.environment, className: 'environment', html: (r) => environment(p, r) },
    { label: D.col.branch, className: 'branch', html: (r) => (r.branch ? `<span title="${esc(r.branch)}">${icon('branch')}<span>${esc(r.branch)}</span></span>` : '–') },
    { label: D.col.when, className: 'when', html: (r) => `<div>${esc(ago(r.at))}</div>${r.author ? `<div class="small muted">${esc(D.by(r.author))}</div>` : ''}`, title: (r) => when(r, site) },
    ...(back ? [{ label: '', right: true, className: 'act', html: back }] : []),
  ],
});
const bindVersions = () => bindRowClicks('tr[data-log]', (tr) => (location.hash = tr.dataset.log));

export const recent = {
  id: 'deploy-recent',
  view: ({ project: p }, site) => (!p?.releases.length ? '' : card({
    title: D.recent,
    actions: `<a class="pill" href="${esc(addressOf({ ...state, tab: 'deployments' }))}">${D.all}</a>`,
    body: versions(p, p.releases.slice(0, 5), site),
  })),
  bind: bindVersions,
};

/* All the versions, with filters: production and previews on this server, then the ones another host made before it. */

const FILTERS = ['branch', 'environment', 'status'];
const ANY = { branch: D.anyBranch, environment: D.anyEnvironment, status: D.anyStatus };
const nameOf = { branch: (v) => v, environment: (v) => D.environment[v] ?? v, status: (v) => D.release[v]?.[0] ?? v };

/** The filters of the open project: they start again with another one. */
const wanted = () => (state.versions.of === state.project ? state.versions : (state.versions = { of: state.project, find: '', branch: '', environment: '', status: '' }));

/** The versions of the previews, the ones that left too, each with the name of its `preview`. `online`: the one it shows now. */
const ofPreviews = ({ list, past }) => [
  ...list.flatMap((v) => v.releases.map((r) => ({ ...r, preview: v.name, online: v.status === 'online' && r.id === v.current }))),
  ...past.map(({ name, ...r }) => ({ ...r, preview: name })),
];
const allOf = ({ deploys: d, past }) => [...(d?.project?.releases ?? []), ...(d?.project?.previews ? ofPreviews(d.project.previews) : []), ...(past?.releases ?? [])].sort((a, b) => (b.at ?? 0) - (a.at ?? 0));

/** A canceled deployment built nothing: it shows only when it is asked for. */
export const matching = (rows, w) => rows.filter((r) =>
  FILTERS.every((key) => !w[key] || r[key] === w[key]) && (w.status || r.status !== 'canceled')
  && (!w.find || `${r.title ?? ''} ${r.branch ?? ''} ${r.commit ?? ''} ${r.pr ? `#${r.pr}` : ''} ${r.author ?? ''} ${r.preview ?? ''}`.toLowerCase().includes(w.find.trim().toLowerCase())));

/** What there is to choose from, the most frequent first. Nothing when every version has the same. */
function choices(rows, key) {
  const count = new Map();
  for (const r of rows) if (r[key]) count.set(r[key], (count.get(r[key]) ?? 0) + 1);
  if (count.size < 2) return '';
  const canceled = key === 'status' ? count.get('canceled') : 0;
  return picker({
    id: `versions-${key}`, value: wanted()[key], label: D.col[key], variant: 'pill', icon: key === 'branch' ? 'branch' : '', search: count.size > PAGE,
    options: [{ value: '', label: ANY[key], hint: canceled ? D.withoutCanceled(n(canceled)) : '' }, ...[...count].sort((a, b) => b[1] - a[1]).map(([value, times]) => ({ value, label: nameOf[key](value), hint: n(times) }))],
  });
}

function versionList(all, site) {
  const { deploys: d, past } = all, p = d?.project ?? null;
  const rows = matching(allOf(all), wanted()), shown = state.shown || PAGE, visible = rows.slice(0, shown);
  const old = visible.find((r) => r.origin);
  return versions(p, visible, site, p && mayRollback(d) && ((r) => (r.origin || r.preview ? '' : rollbackButton(d, r, titleOf(r)))), allOf(all).length ? D.noMatch : D.noReleases)
    + (rows.length > shown ? `<p class="center"><button class="pill" id="more-releases">${T.more(n(rows.length - shown))}</button></p>` : '')
    + (old ? `<p class="small muted">${esc(D.past(D.host[old.origin] ?? old.origin, day(past.releases[0].at, site.timezone)))}</p>` : '');
}

/** Takes the whole answer of the page: { deploys, past }. */
export const releases = {
  id: 'deploy-releases',
  view(all, site) {
    const rows = allOf(all);
    if (!all.deploys?.project && !rows.length) return '';
    const filters = FILTERS.map((key) => choices(rows, key)).join('');
    return card({
      title: D.releases,
      hint: D.releasesHint,
      actions: all.deploys?.project ? redeployButton(all.deploys) : '',
      body: `${rows.length > PAGE || filters ? `<div class="version-filters"><input class="field" type="search" id="find-version" aria-label="${esc(D.find)}" placeholder="${esc(D.find)}" value="${esc(wanted().find)}">${filters}</div>` : ''}<div id="versions">${versionList(all, site)}</div>`,
    });
  },
  bind(all, site, ui) {
    const list = () => {
      bindVersions();
      $('#more-releases')?.addEventListener('click', () => ((state.shown = (state.shown || PAGE) + 50), again()));
    };
    // Only the list: what is being typed stays.
    const again = () => {
      $('#versions').innerHTML = versionList(all, site);
      list();
      if (all.deploys) bindActions(all.deploys, site, ui, $('#versions'));
    };
    const change = (key) => (value) => ((wanted()[key] = value), (state.shown = 0), again());
    list();
    if (all.deploys) bindActions(all.deploys, site, ui);
    $('#find-version')?.addEventListener('input', (e) => change('find')(e.target.value));
    for (const key of FILTERS) bindPicker(`versions-${key}`, change(key));
  },
};

export const variables = {
  id: 'deploy-variables',
  view(d) {
    if (!d.project) return '';
    const group = (label, names) => `<div><h3>${label}</h3><p class="deploy-names">${names.map((name) => `<code class="tag">${esc(name)}</code>`).join(' ') || `<span class="muted">${D.noVariables}</span>`}</p></div>`;
    return card({ title: D.variables, hint: D.variablesHint, body: `<div class="pair">${group(D.runtime, d.project.env.runtime)}${group(D.build, d.project.env.build)}</div>` });
  },
};

/** A project without an analytics site: how to add one. */
export const measure = {
  id: 'deploy-measure',
  view: (d, site) => (site.id ? '' : card({ title: D.measure, body: `<p class="muted">${D.measureHint}</p><p><a class="pill" href="#new/${esc(encodeURIComponent(site.domain ?? ''))}">${T.settings.add}</a></p>` })),
};
