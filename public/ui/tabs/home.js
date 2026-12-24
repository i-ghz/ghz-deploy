// The first page: every project of this server and of analytics. It belongs to no project, but is built like a tab.
import { T } from '../words.js';
import { freshness, cards } from '../blocks/projects.js';
import { serverLine } from '../blocks/server.js';

export default {
  key: 'home',
  label: T.projects.title,
  period: false,
  data: () => '/api/projects',
  // Every 4 seconds while something is being built or the server's state cannot be read, else every 30.
  refresh: (d) => (d.projects.some((p) => p.building) || (d.deploys && d.at == null) ? 4000 : 30_000),
  blocks: [freshness, serverLine, cards],
};
