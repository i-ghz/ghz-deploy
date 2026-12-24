// The server itself (GET /api/projects): how full it is, and the projects it runs. Written by the build machine: docs/deploys.md.
import { T } from '../words.js';
import { esc, n, pct, ago, tag } from '../kit.js';
import { addressOf } from '../address.js';
import { card } from '../bricks/card.js';
import { table, bindRowClicks } from '../bricks/table.js';
import { kpi, kpiGrid } from '../bricks/kpi.js';
import { domainLink, projectTags, titleOf, releaseTag, change } from './deploys.js';

const S = T.server;

/** Disk, memory and load: { label, share (0 to 1, or null), text }. */
const figures = (s) => [
  { label: S.disk, share: s.disk, text: pct(s.disk) },
  { label: S.memory, share: s.memory, text: pct(s.memory) },
  { label: S.load, share: s.load == null || !s.cpus ? null : s.load / s.cpus, text: s.load == null ? null : s.cpus ? S.loadOf(n(s.load), n(s.cpus)) : n(s.load) },
];
const written = ({ share, text }) => (text == null || (share == null && text === '–') ? `<span class="dim small">${T.notMeasured}</span>` : esc(text));
const level = (share) => (share > 0.9 ? 'red' : share > 0.75 ? 'amber' : '');
const meter = (share) => (share == null ? '' : `<div class="meter ${level(share)}"><i style="width:${Math.min(100, share * 100)}%"></i></div>`);

/** One line, on the list of projects. */
export const serverLine = {
  id: 'server-line',
  view: ({ server: s }) => (!s ? '' : `<a class="card server-line" href="#server"><b>${esc(s.name ?? S.server)}</b>${figures(s).map((f) => `<span><span class="muted">${f.label}</span> ${written(f)}</span>`).join('')}</a>`),
};

export const usage = {
  id: 'server-usage',
  view: ({ server: s, at }) => (!s ? '' : card({
    title: esc(s.name ?? S.server),
    hint: S.written(esc(ago(at))),
    body: kpiGrid(figures(s).map((f) => kpi({ label: f.label, value: written(f), below: meter(f.share) })), 'meters'),
  })),
};

export const hosted = {
  id: 'server-projects',
  view(d) {
    if (d.at == null) return '';
    const rows = d.projects.filter((p) => p.project);
    return card({
      title: S.projects,
      body: table({
        records: true,
        rows,
        empty: S.noProjects,
        rowAttrs: (p) => `class="click" tabindex="0" data-open="${esc(p.key)}"`,
        columns: [
          { label: S.col.project, text: (p) => p.name },
          { label: S.col.domain, html: (p) => domainLink(p.domain) },
          { label: S.col.state, html: (p) => (p.status || p.building ? projectTags(p) : tag(T.projects.unknownState)) },
          { label: S.col.last, html: (p) => (p.last ? `${esc(titleOf(p.last))}<div class="small muted">${[p.last.status && releaseTag(p.last), change(p.repo, p.last)].filter(Boolean).join(' · ')}</div>` : '–') },
          { label: S.col.when, right: true, text: (p) => ago(p.last?.at) },
        ],
      }),
    });
  },
  bind: () => bindRowClicks('tr[data-open]', (tr) => (location.hash = addressOf({ project: tr.dataset.open }))),
};
