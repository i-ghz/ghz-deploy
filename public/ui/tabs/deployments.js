// "Deployments": the previews, then every version of the project. A row opens its build log. Redeploy and Roll back leave a
// request for the engine, which writes everything shown here: docs/deploys.md. Last, the versions another host made before
// this server.
import { T } from '../words.js';
import { part } from '../bricks/layout.js';
import { freshness, building, releases, deploysPath } from '../blocks/deploys.js';
import { previews } from '../blocks/previews.js';
import { pace } from '../blocks/actions.js';

export default {
  key: 'deployments',
  label: T.tabs.deployments,
  needs: 'versions',
  period: false,
  data: (site) => ({ deploys: deploysPath(site), ...(site.id ? { past: `${deploysPath(site)}/past` } : {}) }),
  live: (site) => ({ deploys: deploysPath(site) }),
  // Often while something goes on or the state cannot be read, else every 30 seconds to notice a new build.
  refresh: ({ deploys: d }) => pace(d),
  blocks: [part('deploys', freshness), part('deploys', building), part('deploys', previews), releases],
};
