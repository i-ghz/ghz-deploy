// "Runtime logs": what the app writes, of production or of one preview, live. The preview is in the address:
// #<project>/runtime/<period>/<preview>. Only there when the server allows it ("logs", engine/README.md).
import { T } from '../words.js';
import { part } from '../bricks/layout.js';
import { deploysPath, freshness } from '../blocks/deploys.js';
import { appLog, appLogPace, followApp, following } from '../blocks/app-log.js';

export default {
  key: 'runtime',
  label: T.tabs.runtime,
  needs: 'runtime',
  period: false,
  data: (site) => ({ deploys: deploysPath(site) }),
  // The block reads its log by itself, and the list of the previews is read once a minute. Without a log on the page, all of it each time.
  get live() {
    return following() ? () => ({}) : undefined;
  },
  refresh: appLogPace,
  update: followApp,
  blocks: [part('deploys', freshness), part('deploys', appLog)],
};
