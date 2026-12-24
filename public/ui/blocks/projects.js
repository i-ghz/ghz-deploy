// The first page (GET /api/projects): one card per project. The line for the server is in server.js.
// Names, titles and reasons come from settings and commits: always through esc().
import { T } from '../words.js';
import { $, esc, n, ago, tag, state } from '../kit.js';
import { addressOf } from '../address.js';
import { card, note } from '../bricks/card.js';
import { siteIcon } from '../bricks/site-icon.js';
import { freshness as deployFreshness, domainLink, projectTags, releaseTag, prLink, titleOf, buildingNote, alertLines } from './deploys.js';

const P = T.projects;

/** Said first: the server's state cannot be read, or it is old. Nothing to say on a server without deployments. */
export const freshness = { id: 'home-freshness', view: (d) => (d.deploys ? deployFreshness.view(d) : '') };

/** The last thing that happened: its title, then how it ended, its pull request and when. */
function lastDeployment(p) {
  if (!p.project) return `<p class="muted">${state.deploys ? P.notDeployed : ''}</p>`;
  if (!p.last) return `<p class="muted">${p.serving || p.building ? P.noDeployment : P.notStarted}</p>`;
  const r = p.last;
  return `<div class="last-deployment">
    <div class="small muted">${P.last}</div>
    <div class="title">${esc(titleOf(r))}</div>
    <div class="small muted">${[r.status && releaseTag(r), r.pr && prLink(p.repo, r.pr), r.at != null && esc(ago(r.at))].filter(Boolean).join(' · ')}</div>
  </div>`;
}

/** Visits are being lost, the last deployment did not go live, or a commit was refused. */
function problem(p) {
  const alert = p.alert ?? (p.last?.status === 'failed' ? { kind: 'failed' } : null);
  const paused = p.paused ? note(esc(P.paused[p.paused]), 'red') : '';
  return paused + (alert ? note(alertLines(p.repo, alert).map((line) => `<div>${line}</div>`).join(''), alert.kind === 'failed' ? 'red' : '') : '');
}

const visitors = (p) => (p.visitors == null
  ? `<span class="muted">${p.site ? P.noVisitYet : P.notMeasured}</span>`
  : `<span><b class="num">${n(p.visitors)}</b> ${P.visitors(p.visitors)}</span>${p.online ? `<span class="online"><span class="dot"></span>${n(p.online)} ${T.online}</span>` : ''}`);

const projectCard = (p) => card({
  tag: 'article',
  className: 'project',
  attrs: `data-find="${esc(`${p.name} ${p.domain ?? ''} ${p.repo ?? ''}`.toLowerCase())}"`,
  image: siteIcon(p),
  title: `<a class="cover" href="${esc(addressOf({ project: p.key }))}">${esc(p.name)}</a>`,
  hint: p.domain ? domainLink(p.domain) : P.noDomain,
  actions: p.project ? `<div class="tags">${p.status || p.building ? projectTags(p) : tag(P.unknownState)}</div>` : '',
  body: `${problem(p)}${buildingNote(p, p.building?.id && addressOf({ project: p.key, tab: 'logs', period: state.period, item: p.building.id }))}${lastDeployment(p)}<footer>${visitors(p)}</footer>`,
});

/** Show only the cards that hold what is typed in the search field of the bar (../context.js). */
export function filterCards() {
  const wanted = state.find.trim().toLowerCase();
  let shown = 0;
  for (const el of document.querySelectorAll('[data-find]')) {
    el.hidden = !el.dataset.find.includes(wanted);
    shown += !el.hidden;
  }
  $('#no-project')?.toggleAttribute('hidden', shown > 0);
}

export const cards = {
  id: 'home-projects',
  view: ({ projects, can }) => (projects.length
    ? `<div class="projects">${projects.map(projectCard).join('')}</div><div class="card empty" id="no-project" hidden>${T.noMatch}</div>`
    : card({ className: 'empty', body: `<p>${P.none}</p><p>${can?.includes('new') ? `<a class="pill primary" href="#import">${T.import.title}</a> ` : ''}<a class="pill" href="#new">${T.settings.add}</a></p>` })),
  bind: filterCards,
};
