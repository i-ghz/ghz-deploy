// What a page of a project can ask of the server: build it again, or put an older version back. The buttons leave a request
// (POST /api/requests); the engine does it or refuses, and its answer comes back with the deployments (`requests`).
import { T } from '../words.js';
import { $, esc, api, elapsed, say } from '../kit.js';
import { note } from '../bricks/card.js';
import { ask } from '../bricks/dialog.js';

const A = T.actions;
const SLOW = 60_000;
const SHOWN = 15 * 60_000; // an answer stays on the page that long after the request

/** Not answered yet: `waiting` for the server to take it, or `running`. */
export const pending = (r) => r?.status === 'waiting' || r?.status === 'running';

/** Milliseconds before the deployments are read again: soon after a click, often during a build, of a preview too. */
export const pace = (d) => (d.at == null || d.project?.building || d.project?.previews?.list.some((v) => v.building) ? 4000 : pending(d.requests?.last) ? 1500 : 30_000);

const may = (d, kind) => !!d.requests?.allowed.includes(kind) && !!d.project?.current;
const busy = (d) => !!d.project.building || pending(d.requests.last);
const button = (d, attrs, label) => `<button type="button" class="pill" ${attrs} ${busy(d) ? `disabled title="${esc(A.busy)}"` : ''}>${label}</button>`;

export const redeployButton = (d) => (may(d, 'redeploy') ? button(d, 'id="redeploy" data-redeploy', A.redeploy) : '');

/** On a version that went live before. After a rollback, the version it put back is the one that is live: same commit. */
export function rollbackButton(d, r, title) {
  const live = d.project.releases.find((x) => x.id === d.project.current);
  const isLive = r.id === d.project.current || (live?.status === 'restored' && !!r.commit && r.commit === live.commit);
  if (!mayRollback(d) || r.status !== 'ready' || isLive) return '';
  return button(d, `id="back-${esc(r.id)}" data-rollback="${esc(r.id)}" data-title="${esc(title)}" aria-label="${esc(A.rollbackTo(title))}"`, A.rollback);
}
export const mayRollback = (d) => may(d, 'rollback');

/** How the last request goes. Nothing when the page says it already: the build that goes on, the alert of a failed one. */
export function requestNote(d) {
  const r = d.requests?.last, p = d.project;
  if (!p || !r || r.kind === 'new') return '';
  if (pending(r)) {
    if (p.building) return '';
    const slow = r.status === 'waiting' && Date.now() - r.at > SLOW;
    return `<div class="deploy-building" id="request" tabindex="-1"><span class="dot"></span><div>
      <div>${A.asked[r.kind]}${r.by ? ` <span class="muted">${esc(A.by(r.by))}</span>` : ''} · ${elapsed(r.at)}</div>
      <div class="small muted">${r.status === 'running' ? A.running[r.kind] : slow ? A.slow : A.waiting}</div></div></div>`;
  }
  if (Date.now() - r.at > SHOWN || (r.status === 'failed' && p.alert?.kind === 'failed' && r.kind === 'redeploy')) return '';
  const color = { done: 'green', failed: 'red' }[r.status] ?? '';
  return `<div id="request" tabindex="-1">${note(`<b>${A[r.status][r.kind]}</b>${r.message ? ` ${esc(r.message)}` : ''}`, color)}</div>`;
}

const lines = (texts) => texts.map((t) => `<p>${esc(t)}</p>`).join('');
let heard = null; // the last request, as it was when the page was drawn before

/** `d`: the deployments, as the page received them. `root`: the part that was drawn again, when it is not the page. */
export function bindActions(d, site, ui, root = document) {
  if (!d.project) return;
  const { name, branch } = d.project, last = d.requests?.last;
  if (last && last.id === heard?.id && pending(heard) && !pending(last) && A[last.status][last.kind]) say(`${A[last.status][last.kind]} ${last.message ?? ''}`);
  heard = last;

  const send = (question, request) => async () => {
    const run = async () => (d.requests.last = await api('/api/requests', { method: 'POST', json: { ...request, project: name } }));
    if (!(await ask({ ...question, run }))) return;
    ui.rerender();
    $('#request')?.focus();
    ui.refresh();
  };
  root.querySelectorAll('[data-redeploy]').forEach((b) => b.addEventListener('click', send(
    { title: esc(A.redeployTitle(name)), body: lines(A.redeployBody(branch)), action: A.redeploy },
    { kind: 'redeploy' },
  )));
  root.querySelectorAll('[data-rollback]').forEach((b) => b.addEventListener('click', send(
    { title: A.rollbackTitle, body: `<p><b>${esc(b.dataset.title)}</b></p>${lines(A.rollbackBody)}`, action: A.rollback },
    { kind: 'rollback', release: b.dataset.rollback },
  )));
}
