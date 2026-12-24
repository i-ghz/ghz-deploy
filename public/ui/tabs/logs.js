// "Build logs": the log of one version, live while it is being built. The version is in the address:
// #<project>/logs/<period>/<release>, or <preview>~<release> for the one of a preview.
import { T } from '../words.js';
import { freshness, deploysPath } from '../blocks/deploys.js';
import { buildLog, followBuild, logPace } from '../blocks/build-log.js';

export default {
  key: 'logs',
  label: T.tabs.logs,
  needs: 'logs',
  period: false,
  data: deploysPath,
  refresh: logPace,
  update: followBuild,
  blocks: [freshness, buildLog],
};
