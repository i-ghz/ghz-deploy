// The site's config (lib/config.mjs) as a form: page names, excluded pages.
//
//   configEditor(config) -> HTML       bindConfig(root)       readConfig(root) -> config
import { T } from '../words.js';
import { esc } from '../kit.js';
import { rows, bindRows, readRows } from '../bricks/rows.js';
import { chips, bindChips, readChips } from '../bricks/chips.js';

const section = (title, hint, body) => `<section class="config-part"><header><h3>${esc(title)}</h3><p class="small muted">${esc(hint)}</p></header>${body}</section>`;

export function configEditor(config) {
  const w = T.config;
  return `<div class="config">
    ${section(w.pages, w.pagesHint, rows({
      id: 'pages',
      items: Object.entries(config.pages).map(([path, name]) => ({ path, name })),
      columns: [
        { key: 'path', label: w.page, placeholder: '/blog/*' },
        { key: 'name', label: w.shownAs, placeholder: w.pageNameExample },
      ],
      add: w.addPage,
      empty: w.none,
    }))}
    ${section(w.exclude, w.excludeHint, chips({ id: 'exclude', values: config.exclude, placeholder: '/admin', label: w.exclude }))}
  </div>`;
}

export function bindConfig(root) {
  bindRows(root, 'pages');
  bindChips(root);
}

export const readConfig = (root) => ({
  pages: Object.fromEntries(readRows(root, 'pages').filter((r) => r.path && r.name).map((r) => [r.path, r.name])),
  exclude: readChips(root, 'exclude'),
});
