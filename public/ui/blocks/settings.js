// Settings: the script to install, the site's settings, the theme, add or remove a site (site report).
import { T } from '../words.js';
import { $, esc, api, state, ago, day, n } from '../kit.js';
import { card } from '../bricks/card.js';
import { table } from '../bricks/table.js';
import { applyTheme } from '../theme.js';
import { picker, bindPicker } from '../bricks/picker.js';
import { timeZones } from '../lists.js';
import { configEditor, bindConfig, readConfig } from './config.js';

const code = (text) => `<pre class="code">${esc(text)}</pre>`;
const field = (label, input) => `<label class="block">${label}${input}</label>`;
// A labelled picker: the label names the button, since a <label> cannot wrap a popover.
const choice = (label, opts) => `<div class="block"><span>${label}</span>${picker({ ...opts, label })}</div>`;
const zonePicker = (id, value) => choice(T.settings.timezone, { id, name: 'timezone', value, options: timeZones(), search: true, width: 340 });

export const install = {
  id: 'install',
  view: (s) => {
    const host = location.origin; // the tracker, the collector and the API are on the address of this dashboard
    return card({
      title: T.settings.install,
      hint: esc(T.settings.installHint),
      body: code(`<script defer data-site="${s.id}" src="${host}/t.js"></script>`)
        + `<p class="small muted">${T.settings.consent}</p>`
        + code(`<script defer data-site="${s.id}" data-consent="required"\n  data-consent-key="my-consent-key" src="${host}/t.js"></script>\n<!-- ${T.settings.consentComment} -->`)
        + `<p class="small muted">${T.settings.browserApi}</p>`
        + code("ghza('goal', 'signup');"),
    });
  },
};

export const siteForm = {
  id: 'site-form',
  view: (s) => card({
    tag: 'form',
    attrs: 'id="siteform"',
    className: 'form',
    title: T.settings.site,
    body: field(T.settings.name, `<input class="field" name="name" value="${esc(s.name)}">`)
      + zonePicker('site-zone', s.timezone)
      + choice(T.settings.keep, { id: 'site-keep', name: 'keepDays', value: String(s.keepDays), options: Object.entries(T.settings.keepFor).map(([value, label]) => ({ value, label })) })
      + `<p class="small muted">${T.settings.keepHint}</p>`
      + `<div class="block"><span>${T.settings.config}</span><span class="small muted">${T.settings.configHint}</span></div>`
      + configEditor(s.config)
      + `<div class="save-bar"><button class="pill primary" type="submit">${T.settings.save}</button> <span class="small muted" id="saved" role="status"></span></div>`,
  }),
  bind(s, site, ui) {
    const form = $('#siteform');
    bindPicker('site-zone');
    bindPicker('site-keep');
    bindConfig(form);
    form.addEventListener('keydown', (e) => e.key === 'Enter' && e.target.matches('input:not([type=submit])') && e.preventDefault());
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const f = e.target;
      const keepDays = Number(f.keepDays.value);
      if (keepDays && (!s.keepDays || keepDays < s.keepDays) && !confirm(T.settings.keepConfirm(T.settings.keepFor[keepDays]))) return;
      const out = await api(`/api/sites/${s.id}`, { method: 'PATCH', json: { name: f.name.value, timezone: f.timezone.value, config: readConfig(f), keepDays } });
      await ui.refreshLists();
      state.data = out;
      ui.render();
      $('#saved').textContent = T.settings.saved;
    });
  },
};

/** What the tracker sent and the server did not count, over 7 days. */
export const leftOut = {
  id: 'left-out',
  view: (s) => card({
    title: T.settings.leftOut,
    hint: T.settings.leftOutHint,
    body: table({
      rows: s.leftOut,
      empty: T.settings.nothingLeftOut,
      columns: [
        { label: T.settings.leftOutWhy, text: (r) => T.settings.why[r.why] ?? r.why },
        { label: T.settings.leftOutHits, right: true, text: (r) => n(r.n) },
        { label: T.settings.leftOutLast, right: true, text: (r) => ago(r.last_at) },
      ],
    }),
  }),
};

/** The theme of this browser, among the files in public/themes/. */
export const appearance = {
  id: 'appearance',
  view: () => card({
    title: T.settings.appearance,
    hint: T.settings.appearanceHint,
    body: `<div class="look" id="look"></div>`,
  }),
  async bind() {
    const box = $('#look');
    const { themes, default: def } = await api('/api/themes');
    if (!box.isConnected) return; // the page was left meanwhile
    const options = [{ value: '', label: T.settings.themeDefault(def) }, ...themes.map((t) => ({ value: t, label: t[0].toUpperCase() + t.slice(1) }))];
    box.innerHTML = picker({ id: 'look-picker', value: localStorage.getItem('ghza-look') || '', options, label: T.settings.appearance });
    bindPicker('look-picker', (value) => applyTheme(value));
  },
};

export const sessions = {
  id: 'sessions',
  view: () => card({
    title: T.settings.sessions,
    hint: T.settings.sessionsHint,
    body: `<button class="pill" id="everywhere">${T.settings.everywhere}</button><div class="error" id="everywhere-problem" role="alert"></div>`,
  }),
  bind(s, site, ui) {
    $('#everywhere').addEventListener('click', () => confirm(T.settings.everywhereConfirm)
      && ui.logout({ everywhere: true }).catch(() => ($('#everywhere-problem').textContent = T.logoutFailed)));
  },
};

/** The "add a site" form: the page #new. */
export const addSiteForm = () => card({
  tag: 'form',
  attrs: 'id="addsite"',
  className: 'form narrow',
  title: T.settings.add,
  hint: T.settings.addHint,
  body: field(T.settings.domain, `<input class="field" name="domain" placeholder="example.com" value="${esc(state.domain)}" required>`)
    + field(T.settings.name, `<input class="field" name="name">`)
    + zonePicker('add-zone', Intl.DateTimeFormat().resolvedOptions().timeZone)
    + `<div class="error" id="adderr"></div><div><button class="pill primary" type="submit">${T.settings.create}</button></div>`,
});

export function bindAddSite(ui) {
  bindPicker('add-zone');
  $('#addsite').addEventListener('submit', async (e) => {
    e.preventDefault();
    const f = e.target;
    try {
      const s = await api('/api/sites', { method: 'POST', json: { domain: f.domain.value, name: f.name.value, timezone: f.timezone.value } });
      await ui.refreshLists();
      ui.go({ project: s.id, tab: 'settings' });
    } catch (err) {
      $('#adderr').textContent = err.message;
    }
  });
}

export const removeSite = {
  id: 'remove-site',
  view: () => card({ title: T.settings.remove, body: `<button class="pill danger" id="remove">${T.settings.remove}</button>` }),
  bind(s, site, ui) {
    $('#remove').addEventListener('click', async () => {
      if (prompt(T.settings.removeConfirm(s.domain)) !== s.domain) return;
      await api(`/api/sites/${s.id}`, { method: 'DELETE' });
      await ui.refreshLists();
      ui.go();
    });
  },
};
