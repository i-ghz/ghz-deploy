// "Overview" of a project of this server: what runs in production, its previews, its last 7 days, its last versions.
import { T } from '../words.js';
import { part } from '../bricks/layout.js';
import { freshness, production, recent, measure, deploysPath } from '../blocks/deploys.js';
import { previewsShort } from '../blocks/previews.js';
import { pace } from '../blocks/actions.js';
import { lastWeek } from '../blocks/kpis.js';

export default {
  key: 'overview',
  label: T.tabs.overview,
  needs: 'deploys',
  period: false,
  data: (site, query, p) => ({ deploys: deploysPath(site), ...(p.has.visits ? { week: `/api/sites/${site.id}/overview?period=7d` } : {}) }),
  live: (site) => ({ deploys: deploysPath(site) }), // while a version is built, only this moves
  refresh: ({ deploys: d }) => pace(d),
  blocks: [part('deploys', freshness), part('deploys', production), part('deploys', previewsShort), part('week', lastWeek), part('deploys', recent), part('deploys', measure)],
};
