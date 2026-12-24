// The build log of one version (tab "Build logs"). While that version is being built, the log grows on the page: the shell
// reads the deployments again every two seconds and calls followBuild(), which adds the new lines and leaves the rest alone.
// When the build ends, the page is drawn again with how it ended. A version of a preview works the same way.
import { T } from '../words.js';
import { $, esc, api, ago, date, dur, elapsed, say, state, tag } from '../kit.js';
import { card, empty, note } from '../bricks/card.js';
import { picker, bindPicker } from '../bricks/picker.js';
import { log, growLog } from '../bricks/log.js';
import { itemOf, previewOf } from '../address.js';
import { change, commitLink, deploysPath, domainLink, releaseTag, titleOf, failureOf } from './deploys.js';

const D = T.deploys;
const P = T.previews;
const MANY = 10; // versions, before the list gets a search field
const NEAR = 40; // pixels from the end that still count as the end

/** The versions of production or of one preview (`of`), the one being built first. `preview`: its name. */
const versionsOf = (of, preview) => [
  ...(of.building?.id ? [{ ...of.building, at: of.building.since, status: null, running: true }] : []),
  ...of.releases.filter((r) => r.id !== of.building?.id),
].map((r) => ({ ...r, of, preview }));
/** All of them: production, then each preview, then what is left of the ones that are gone. */
const versions = (p) => [
  ...versionsOf(p),
  ...(p.previews?.list ?? []).flatMap((v) => versionsOf(v, v.name)),
  ...(p.previews?.past ?? []).map(({ name, ...r }) => ({ ...r, of: null, preview: name })),
];
const hasLog = (r) => r.running || r.log;
/** The one of the address, else the newest. Never the one of production in place of a preview that is gone. */
const opened = (p) => {
  const all = p ? versions(p) : [];
  return all.find((r) => itemOf(r) === state.item) ?? (previewOf(state.item) ? null : all.find(hasLog));
};

/** What the page knows of the log it shows, kept when it is drawn again: `tag` names the text, `end` follows its last line. */
let known = { id: null };

const took = (r) => (r.seconds == null ? '' : dur(r.seconds * 1000));
/** How the build ended, and why, in one sentence for people who listen, or as a note. */
function ending(r) {
  if (!r.of) return P.gone;
  const words = r.preview ? P : D;
  return r.status === 'failed' ? words.hasFailed(took(r)) : r.id === r.of.current ? words.isReady(took(r)) : words.wasReady(took(r));
}

function result(r) {
  const { of } = r;
  if (!of) return note(ending(r), 'deploy-note plain');
  if (r.running) return `<div class="deploy-building" id="log-state"><span class="dot"></span><div>${D.buildingFor(elapsed(r.since))}</div></div>`;
  if (r.status === 'failed') {
    const why = failureOf(of, r);
    return note(`<div><div><b>${esc(ending(r))}</b></div><div>${why?.reason ? esc(why.reason) : D.seeLog}</div>${of.current && of.status === 'online' && !why?.broken ? `<div>${(r.preview ? P : D).oldStays}</div>` : ''}</div>`, 'red deploy-note');
  }
  if (r.status !== 'ready') return '';
  return note(`<div>${esc(ending(r))}</div>${r.id === of.current && of.domain ? domainLink(of.domain) : ''}`, `deploy-note${r.id === of.current ? ' green' : ' plain'}`);
}

export const buildLog = {
  id: 'deploy-log',
  view({ at, project: p }, site) {
    if (at == null) return '';
    const r = opened(p);
    if (!r) {
      const name = previewOf(state.item), gone = name && !p?.previews?.list.some((v) => v.name === name);
      return card({ body: empty(gone ? P.gone : D.noLog) }); // else its preview is there: this version is too old
    }
    const some = versions(p).filter(hasLog), item = itemOf(r);
    const options = some.map((x) => ({
      value: itemOf(x), label: titleOf(x), hint: `${x.running ? D.building : x.status ? D.release[x.status][0] : ''}, ${ago(x.at)}`.replace(/^, /, ''), keywords: `${x.commit ?? ''} ${x.branch ?? ''} ${x.preview ?? ''}`,
      group: some.some((y) => y.preview) ? (x.preview ? P.one(x.preview) : D.production) : '',
    }));
    return card({
      title: picker({ id: 'release', value: options.some((o) => o.value === item) ? item : '', placeholder: titleOf(r), options, label: D.version, search: options.length > MANY, width: 460 }),
      actions: `<div class="small muted">${[r.preview && tag(P.one(r.preview)), r.running ? '' : releaseTag(r), change(p.repo, r), r.at != null && esc(date(r.at, site.timezone))].filter(Boolean).join(' · ')}</div>`,
      body: `${result(r)}
        <div class="log-box" id="log" data-release="${esc(item)}" tabindex="0" role="region" aria-label="${D.log}">${known.id === item && known.text ? log(known.text) : '<div class="empty">…</div>'}</div>
        <p class="center" id="log-end" hidden><button type="button" class="pill">${D.toTheEnd}</button></p>`,
    });
  },
  bind({ project: p }, site, ui) {
    const box = $('#log');
    if (!box) return;
    bindPicker('release', (id) => ui.go({ item: id }));
    const r = opened(p), id = itemOf(r);
    if (known.id !== id) known = { id, text: '', tag: '', end: !!r.running, top: 0, running: !!r.running };
    const ended = known.running && !r.running;
    known.running = !!r.running;
    box.addEventListener('scroll', () => {
      known.top = box.scrollTop;
      known.end = box.scrollHeight - box.scrollTop - box.clientHeight < NEAR;
      showEnd(box);
    });
    $('#log-end button').addEventListener('click', () => ((box.scrollTop = box.scrollHeight), box.focus({ preventScroll: true })));
    place(box, r);
    if (ended) say(`${ending(r)} ${(r.of && failureOf(r.of, r)?.reason) ?? ''}`);
    if (hasLog(r)) read(box, site, r, ended);
    else box.innerHTML = empty(D.noLog);
  },
};

/** The button only shows while a log grows and someone reads higher up. */
const showEnd = (box) => $('#log-end')?.toggleAttribute('hidden', !known.running || known.end || box.scrollHeight <= box.clientHeight);

/** Where the box is scrolled: the end of a log that grows, the first error of a failed one, else where it was. */
function place(box, r, first = false) {
  const bad = r.status === 'failed' && first && box.querySelector('.bad');
  if (bad) box.scrollTop = bad.offsetTop - box.clientHeight / 2;
  else box.scrollTop = known.end ? box.scrollHeight : known.top;
  showEnd(box);
}

/** Reads the log. The server sends it only when it has changed. */
async function read(box, site, r, ended = false) {
  const before = known.text, path = `${deploysPath(site)}/${encodeURIComponent(r.id)}/log${r.preview ? `?preview=${encodeURIComponent(r.preview)}` : ''}`;
  let text = '', tag = '';
  try {
    const answer = await api(path, { raw: true, headers: known.tag ? { 'if-none-match': known.tag } : {} });
    if (answer.status === 304) text = before;
    else [text, tag] = [await answer.text(), answer.headers.get('etag') ?? ''];
  } catch (e) {
    if (e.status !== 404 && box.isConnected && !before) box.innerHTML = empty(esc(T.error(e.message)));
    if (e.status !== 404) return; // what is on the page stays, and a build is asked again in two seconds
  }
  if (!box.isConnected || box.dataset.release !== known.id) return; // another version was opened meanwhile
  if (tag) known.tag = tag;
  known.text = text;
  const pre = box.querySelector('.log');
  if (!text.trim()) box.innerHTML = empty(r.running ? D.firstLines : D.noLog);
  else if (!pre) box.innerHTML = log(text);
  else if (text !== before) growLog(pre, before, text);
  if (!pre || ended || text !== before) place(box, r, !pre || ended);
}

/** The build on the page still goes on: only its log moves. False when it ended, or when something else is to be shown. */
export function followBuild(d, before, site) {
  const r = opened(d.project), box = $('#log');
  if (d.at == null || before.at == null || d.stale !== before.stale || !r?.running || box?.dataset.release !== itemOf(r)) return false;
  read(box, site, r);
  return true;
}
/** How often: every two seconds during a build that is on the page. A finished log does not move. */
export const logPace = (d) => (d.at == null ? 4000 : opened(d.project)?.running ? 2000 : 0);
