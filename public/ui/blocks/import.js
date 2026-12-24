// "New project" (tabs/import.js), in three views that each have an address: the repos the server can read (GET /api/repos),
// the form of the chosen one, then what the server answered (GET /api/requests/:id) and what is left to do.
// Names of repos and messages come from GitHub and the server: always through esc().
import { T } from '../words.js';
import { $, esc, agoLive, api, elapsed, say, state, tag } from '../kit.js';
import { addressOf } from '../address.js';
import { card, empty, note } from '../bricks/card.js';
import { icon } from '../bricks/icon.js';
import { chips, readChips, bindChips } from '../bricks/chips.js';
import { bindCopy } from '../bricks/copy.js';
import { pending } from './actions.js';
import { steps } from './steps.js';
import { buildingNote } from './deploys.js';

const I = T.import;
const OLD = 60 * 60_000; // the server reads the list again every 10 minutes
const SLOW = 60_000;

let sent = {}; // the last form that was sent, to fill it again when the server refuses
let typed = ''; // in the search field

/* 1. The repos */

const repoAddress = (name) => `#import/${name}`;
const giveAccess = (d) => (d.install ? `<a class="pill" href="${esc(d.install)}" target="_blank" rel="noopener">${I.giveAccess}${icon('external')}</a>` : '');
// The ones that are not deployed yet come first.
const sorted = (repos) => [...repos.filter((r) => !r.project), ...repos.filter((r) => r.project)];

const repoLine = (r) => `<li data-repo="${esc(r.name.toLowerCase())}">
  <div><a class="cover" id="repo-${esc(r.name)}" href="${esc(repoAddress(r.name))}">${esc(r.name)}</a>
    <div class="small muted">${[r.branch && esc(r.branch), r.private ? I.private : I.public, r.project && tag(I.deployedAs(r.project), 'blue')].filter(Boolean).join(' · ')}</div></div>
  <span class="pill" aria-hidden="true">${I.open}</span></li>`;

function repoList(d) {
  if (!d.repos) return card({ title: I.choose, body: `<p>${I.noApp}</p>` });
  return card({
    title: I.choose,
    hint: d.at == null ? I.unread : I.read(agoLive(d.at)),
    actions: d.repos.length ? `<input class="field search" type="search" id="find-repo" aria-label="${I.find}" placeholder="${I.find}" value="${esc(typed)}" autocomplete="off" spellcheck="false">` : '',
    body: `${d.at != null && Date.now() - d.at > OLD ? note(I.old) : ''}
      ${d.repos.length ? `<ul class="repos">${sorted(d.repos).map(repoLine).join('')}</ul><div class="empty" id="no-repo" hidden>${T.noMatch}</div>` : empty(I.noRepos)}
      <div class="missing"><div><b>${I.missing}</b><div class="small muted">${I.missingHint}</div></div>${giveAccess(d)}</div>`,
  });
}

function bindRepoList() {
  const field = $('#find-repo');
  if (!field) return;
  const lines = [...document.querySelectorAll('[data-repo]')];
  const filter = () => {
    typed = field.value;
    for (const li of lines) li.hidden = !li.dataset.repo.includes(typed.trim().toLowerCase());
    $('#no-repo').hidden = lines.some((li) => !li.hidden);
  };
  field.addEventListener('input', filter);
  field.addEventListener('keydown', (e) => e.key === 'Enter' && lines.find((li) => !li.hidden)?.querySelector('a').click());
  filter();
  if (matchMedia('(pointer: fine)').matches && document.activeElement === document.body) field.focus(); // on a phone it would open the keyboard
}

/* 2. The form */

/** "me/My_Shop" makes "my-shop", then "my-shop-2" when a project has that name. */
export function nameFor(repo, taken = []) {
  const name = repo.split('/')[1].toLowerCase().replace(/[^a-z0-9]+/g, '-').slice(0, 37).replace(/^-+|-+$/g, '') || 'site';
  for (let i = 1; ; i++) if (!taken.includes(i === 1 ? name : `${name}-${i}`)) return i === 1 ? name : `${name}-${i}`;
}
/** Some repos are named after their domain. "next.js" is not one. */
const domainIn = (repo) => {
  const name = repo.split('/')[1].toLowerCase();
  return /^[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}$/.test(name) && !/\.(?:js|ts|io)$/.test(name) ? name : '';
};

const problem = (name) => `<span class="error" id="problem-${name}" role="alert"></span>`;
const field = (name, label, hint, input) => `<div class="block"><label for="import-${name}">${label}</label>${input}<span class="small muted" id="hint-${name}">${hint}</span>${problem(name)}</div>`;
const textField = (name, label, hint, value, more = '') => field(name, label, hint, `<input class="field" id="import-${name}" name="${name}" value="${esc(value)}" aria-describedby="hint-${name} problem-${name}" autocomplete="off" autocapitalize="none" spellcheck="false" required ${more}>`);

function form(d) {
  const repo = d.repos?.find((r) => r.name === state.repo);
  if (!repo) return card({ className: 'narrow', title: esc(state.repo), body: `<p>${esc(I.notListed(state.repo))}</p><p class="muted">${I.missingHint}</p><p class="tags"><a class="pill" href="#import">${I.other}</a>${giveAccess(d)}</p>` });
  const before = sent.repo === repo.name ? sent : {};
  const names = state.home.projects.map((p) => p.project);
  return card({
    tag: 'form',
    attrs: 'id="import" novalidate',
    className: 'form narrow',
    title: esc(repo.name),
    hint: `<a href="#import">${I.other}</a>`,
    body: (repo.project ? note(esc(I.already(repo.project))) : '')
      + `<div class="error" id="problem-repo" role="alert"></div>`
      + textField('project', I.name, I.nameHint, before.project ?? nameFor(repo.name, names), 'maxlength="40"')
      + textField('branch', I.branch, I.branchHint, before.branch ?? repo.branch ?? 'main')
      + textField('domain', I.domain, '', before.domain ?? domainIn(repo.name), `placeholder="${I.domainExample}" inputmode="url"`)
      + `<div class="block"><span>${I.aliases}</span>${chips({ id: 'aliases', values: before.aliases ?? [], placeholder: I.aliasesExample, label: I.aliases })}<span class="small muted">${I.aliasesHint}</span>${problem('aliases')}</div>`
      + `<div class="error" id="problem-any" role="alert"></div>
        <div class="submit"><button class="pill primary" type="submit">${I.submit}</button><span class="small muted">${I.submitHint}</span></div>`,
  });
}

function bindForm() {
  const f = $('#import');
  if (!f) return;
  bindChips(f);
  const fieldOf = (name) => (name === 'aliases' ? f.querySelector('.chips input') : f.elements[name]);
  if (matchMedia('(pointer: fine)').matches) f.elements.domain.focus(); // the only one that is not filled in
  const button = f.querySelector('[type=submit]');
  let sending = false;
  f.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (sending) return;
    sending = true;
    for (const el of f.querySelectorAll('.error')) el.textContent = '';
    for (const el of f.querySelectorAll('[aria-invalid]')) el.removeAttribute('aria-invalid');
    button.textContent = T.sending;
    sent = { repo: state.repo, project: f.elements.project.value, branch: f.elements.branch.value, domain: f.elements.domain.value, aliases: readChips(f, 'aliases') };
    try {
      const { id } = await api('/api/requests', { method: 'POST', json: { kind: 'new', ...sent } });
      location.hash = repoAddress(id);
    } catch (err) {
      sending = false;
      button.textContent = I.submit;
      (f.querySelector(`#problem-${err.field}`) ?? f.querySelector('#problem-any')).textContent = err.message;
      const wrong = err.field && fieldOf(err.field);
      wrong?.setAttribute('aria-invalid', 'true');
      wrong?.focus();
    }
  });
}

export const chooseRepo = {
  id: 'import-repo',
  view: (d) => (state.repo ? form(d) : repoList(d)),
  bind: () => (state.repo ? bindForm() : bindRepoList()),
};

/* 3. The answer */

const progress = (r) => card({
  className: 'narrow',
  title: esc(I.preparing(r.project)),
  body: `<div class="deploy-building"><span class="dot"></span><div><div>${r.status === 'running' ? I.running : I.waiting} · ${elapsed(r.at)}</div>
    ${r.status === 'waiting' && Date.now() - r.at > SLOW ? `<div class="small muted">${T.actions.slow}</div>` : ''}</div></div>`,
});

const refusal = (r) => card({
  className: 'narrow',
  title: esc(r.project),
  body: `<div class="deploy-now">${note(`<b>${I[r.status]}</b>${r.message ? ` ${esc(r.message)}` : ''}`, r.status === 'failed' ? 'red' : '')}
    <p><a class="pill primary" href="${esc(sent.project === r.project ? repoAddress(sent.repo) : '#import')}">${I.change}</a></p></div>`,
});

function ready(r, p) {
  const open = `<a class="pill" href="${esc(addressOf({ project: `@${r.project}` }))}">${I.openProject}</a>`;
  if (p?.current) return card({ title: esc(I.isOnline(r.project)), actions: open });
  if (p?.building) {
    const log = p.building.id && addressOf({ project: `@${r.project}`, tab: 'logs', period: state.period, item: p.building.id });
    return card({ title: I.firstBuild, actions: open, body: buildingNote(p, log) });
  }
  const domains = [r.domain ?? p?.domain, ...(r.aliases ?? [])].filter(Boolean);
  return card({ title: esc(I.ready(r.project)), hint: T.steps.hint, actions: open, body: (r.message ? `<p>${esc(r.message)}</p>` : '') + steps({ project: r.project, domains }) });
}

export const answer = {
  id: 'import-answer',
  view: ({ request: r, project }) => (pending(r) ? progress(r) : r.status === 'done' ? ready(r, project) : refusal(r)),
  bind: bindCopy,
};

/** Often until the server has answered, then until the site is online. */
export const answerPace = ({ request: r, project }) => (pending(r) ? 1500 : r.status === 'done' && !project?.current ? 4000 : 0);

/** Nothing moved: the page stays as it is, with what is being copied or typed. */
export function sameAnswer({ request: r, project: p }, before) {
  const facts = (q, x) => JSON.stringify([q, x?.current, x?.building, x?.status]);
  if (pending(before.request) && !pending(r)) say(r.status === 'done' ? I.ready(r.project) : `${I[r.status]} ${r.message ?? ''}`);
  return !pending(r) && facts(r, p) === facts(before.request, before.project);
}
export const sameRepos = (d, before) => JSON.stringify(d) === JSON.stringify(before);
