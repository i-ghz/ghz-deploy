// "Server usage": how full the server is, and what runs on it. The same page in a project (its tab) and out of one (#server).
import { T } from '../words.js';
import { freshness } from '../blocks/projects.js';
import { usage, hosted } from '../blocks/server.js';

export default {
  key: 'server',
  label: T.tabs.server,
  needs: 'server',
  period: false,
  data: () => '/api/projects',
  refresh: () => 30_000,
  blocks: [freshness, usage, hosted],
};
