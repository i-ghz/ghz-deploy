// The previews of a project (`previews` in docs/deploys.md): a pull request or a branch at an address of its own. The whole
// card is on the Deployments page, a short one on the overview. Their versions are in the table of deploys.js, their logs in
// build-log.js. Null: the site has none turned on, and nothing is said.
// Titles, branches, reasons and names come from commits and settings: always through esc().
import { T } from '../words.js';
import { $, esc, n, ago, tag, state } from '../kit.js';
import { card, note } from '../bricks/card.js';
import { copyable, bindCopy } from '../bricks/copy.js';
import { icon } from '../bricks/icon.js';
import { addressOf } from '../address.js';
import { alertOf, buildingNote, commitLink, live, logAddress, openButton, prLink, problemNote, titleOf, when } from './deploys.js';

const D = T.deploys;
const P = T.previews;
const FIRST = 5; // on the Deployments page, before "Show more"
const FEW = 3; // on the overview

/** Online or not, then what goes on. One that was never online says why: it is being built, or its build failed. */
function tags(v) {
  const status = v.status !== 'stopped' ? v.status : v.building ? null : alertOf(v) ? 'failed' : 'stopped';
  return `<div class="tags">${status ? tag(...P.status[status]) : ''}${v.building ? tag(D.building, 'amber') : ''}</div>`;
}

/**
 * The version it shows or, before the first one, the last that was tried. The one being built has its own line. After ten
 * failed builds the one it shows is not in the list any more: only its id is known.
 */
const versionOf = (v) => (v.current ? live(v) ?? { id: v.current } : v.building ? null : v.releases[0]);

/** Its name, its version, where it comes from, and the button to open it once there is something to see. */
function head(v, repo, site) {
  const r = versionOf(v);
  const facts = [
    v.pr && prLink(repo, v.pr),
    v.branch && `<span class="branch">${icon('branch')}${esc(v.branch)}</span>`,
    r?.at != null && `<span title="${esc(when(r, site))}">${esc(ago(r.at))}</span>`,
    r?.author && esc(D.by(r.author)),
  ];
  return `<div class="preview-head"><div>
      <div class="preview-name"><h3>${esc(v.name)}</h3>${tags(v)}</div>
      ${r ? `<div>${esc(titleOf(r))}</div>` : ''}
      <div class="preview-facts small muted">${facts.filter(Boolean).map((x) => `<span>${x}</span>`).join('')}</div>
    </div>${v.current ? openButton(v) : ''}</div>`;
}

/** What goes on: a build, or why the last one did not work, each with its log. */
function news(v, repo) {
  const { building: b } = v, alert = alertOf(v);
  if (b) return buildingNote({ repo, building: b }, b.id && logAddress({ ...b, preview: v.name }));
  if (alert) return problemNote(v, alert, [
    `<b>${alert.broken ? P.broken : P.failed}</b>`,
    D.reason(alert.commit && commitLink(repo, alert.commit), alert.reason && esc(alert.reason)),
    v.current && v.status === 'online' && !alert.broken ? P.oldStays : '',
  ], v.name);
  return v.status === 'down' ? note(P.down, 'red') : '';
}

const list = (previews, view) => `<ul class="previews">${previews.map((v) => `<li data-preview="${esc(v.name)}">${view(v)}</li>`).join('')}</ul>`;

export const previews = {
  id: 'deploy-previews',
  view({ project: p }, site) {
    if (!p?.previews) return '';
    const { missing, problem, list: all } = p.previews;
    const some = state.allPreviews === state.project ? all : all.slice(0, FIRST);
    return card({
      title: P.title,
      hint: P.hint,
      body: `<div class="deploy-now">
        ${problem ? note(`<b>${P.problem}</b> ${esc(problem)}`) : ''}
        ${all.length ? list(some, (v) => head(v, p.repo, site) + news(v, p.repo)) : problem ? '' : `<p class="muted">${P.none}</p>`}
        ${all.length > some.length ? `<p class="center"><button type="button" class="pill" id="more-previews">${T.more(n(all.length - some.length))}</button></p>` : ''}
        ${missing.length ? `<div class="preview-more"><p>${P.missing}</p><p class="deploy-names">${missing.map((name) => `<code class="tag">${esc(name)}</code>`).join(' ')}</p></div>` : ''}
        ${all.length ? `<div class="preview-more"><p>${P.password}</p>${copyable(`sudo sites previews ${p.name} password`)}</div>` : ''}
      </div>`,
    });
  },
  bind(d, site, ui) {
    if (d.project?.previews?.list.length) bindCopy();
    $('#more-previews')?.addEventListener('click', () => ((state.allPreviews = state.project), ui.rerender()));
  },
};

/** On the overview: the first ones, without what goes on in each. */
export const previewsShort = {
  id: 'deploy-previews-short',
  view({ project: p }, site) {
    const all = p?.previews?.list ?? [];
    return !all.length ? '' : card({
      title: P.title,
      hint: P.passwordShort,
      actions: `<a class="pill" href="${esc(addressOf({ ...state, tab: 'deployments' }))}">${P.all}</a>`,
      body: list(all.slice(0, FEW), (v) => head(v, p.repo, site)),
    });
  },
};
