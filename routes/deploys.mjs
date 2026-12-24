// Dashboard (logged in): the deployments of one project and the build log of one release, read from DEPLOYS_DIR (lib/deploys.mjs).
// Next to them, what can be asked of the engine about this project (lib/requests.mjs).
// The log of a preview is asked with its name: .../log?preview=pr-25. With any other value, even empty, there is no log.
// What the app writes (.../app-log) is only there while a page asks for it, with POST /api/requests.
// A project is found by its analytics site, or by its name when it has none. Mounted before reports.mjs, whose
// /api/sites/:id/:report would also match. Off (404) without DEPLOYS_DIR.
import { route, unlessSame } from '../lib/http.mjs';
import { ofSite, named } from '../lib/deploys.mjs';
import { pastDeploys } from '../lib/past-deploys.mjs';
import { W } from '../lib/words.mjs';

export default ({ db, deploys, requests, admin, withSite }) => {
  const whenOn = (handle) => (c) => (deploys.enabled() ? handle(c) : c.send(404, { error: 'not found' }));
  const routes = (path, wrap, which) => [
    route('GET', `${path}/deploys`, admin(wrap(whenOn((c) => {
      const view = deploys.view(which(c));
      return c.send(200, { ...view, requests: requests.of(view.project) });
    })))),
    // A page that follows a log asks every two seconds: nothing is sent when nothing was written.
    route('GET', `${path}/deploys/:release/log`, admin(wrap(whenOn((c) => {
      const log = deploys.log(which(c), c.params.release, c.query.preview);
      return log ? unlessSame(c, log.text, log.tag) : c.send(404, { error: 'not found' });
    })))),
    route('GET', `${path}/app-log`, admin(wrap(whenOn((c) => {
      const found = requests.reads() ? deploys.appLog(which(c), c.query.preview) : null;
      if (found) requests.looks(found.project, c.query.preview);
      return found ? unlessSame(c, found.log, found.tag) : c.send(404, { error: requests.reads() ? W.requests.noApp : W.requests.off });
    })))),
  ];

  return [
    // The ones another host made before this server, imported once: they never change.
    route('GET', '/api/sites/:id/deploys/past', admin(withSite(whenOn((c) => c.send(200, { releases: pastDeploys(db, c.site.id) }))))),
    ...routes('/api/sites/:id', withSite, (c) => ofSite(c.site)),
    ...routes('/api/projects/:name', (handle) => handle, (c) => named(c.params.name)),
  ];
};
