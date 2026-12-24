// "Reading": every page, its views, time on screen, how far it is read, and how people entered it (the list `pages` of the overview report, made by pagesIn()).
import { T } from '../words.js';
import { esc, n, pct, dur } from '../kit.js';
import { card } from '../bricks/card.js';
import { table, shareOf } from '../bricks/table.js';

const columns = (rows) => [
  { label: T.col.page, bar: shareOf(rows, 'views'), title: (p) => p.path, html: (p) => `${esc(p.label)}${p.label !== p.path ? ` <span class="small dim">${esc(p.path)}</span>` : ''}` },
  { label: T.col.views, right: true, text: (p) => n(p.views) },
  { label: T.col.visitors, right: true, text: (p) => n(p.visitors) },
  { label: T.col.time, right: true, text: (p) => dur(p.avgTime) },
  { label: T.col.depth, right: true, text: (p) => pct(p.avgDepth == null ? null : p.avgDepth / 100) },
  { label: T.col.readThrough, right: true, text: (p) => pct(p.readThrough) },
  { label: T.col.entries, right: true, text: (p) => n(p.entries) },
  { label: T.col.fromSearch, right: true, text: (p) => n(p.fromSearch) },
  { label: T.col.fromAi, right: true, text: (p) => n(p.fromAi) },
];

export const allPages = {
  id: 'all-pages',
  view: (d) => card({ title: T.pages, hint: T.pagesHint, body: table({ records: true, rows: d, empty: T.none, columns: columns(d) }) }),
};
