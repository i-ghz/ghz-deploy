// Dashboard (logged in): what is asked of the engine (lib/requests.mjs), and the repos a project can be made from.
// Off (404) without REQUESTS_DIR, or when the engine does not take that kind of request.
import { route } from '../lib/http.mjs';
import { named } from '../lib/deploys.mjs';
import { W } from '../lib/words.mjs';

export default ({ deploys, requests, session, admin }) => [
  // repos is null when the engine has no GitHub App.
  route('GET', '/api/repos', admin(({ send }) => (requests.allowed().includes('new')
    ? send(200, deploys.repos() ?? { at: null, repos: null, install: null })
    : send(404, { error: W.requests.off })))),

  // With its project as the server sees it now: a new one is listed as soon as it is prepared.
  route('GET', '/api/requests/:id', admin(({ params, send }) => {
    const request = requests.find(params.id);
    return request ? send(200, { request, ...deploys.view(named(request.project)) }) : send(404, { error: W.requests.unknown });
  })),

  route('POST', '/api/requests', admin(async ({ req, send, json }) => {
    const asked = await json(8_000);
    try {
      return send(202, requests.send(asked, session.who(req)));
    } catch (e) {
      if (!e.refused) throw e;
      return send(e.status, { error: e.message, field: e.field });
    }
  })),
];
