// Dashboard (logged in): GET /api/sites/:id/<report>?period=..., one report per file in lib/reports/.
import { route, JSON_TYPE } from '../lib/http.mjs';

export default ({ report, admin, withSite }) => [
  route('GET', '/api/sites/:id/:report', admin(withSite(async ({ site, params, query, send }) => {
    const data = await report(site, params.report, query);
    return data == null ? send(404, { error: 'not found' }) : send(200, data, JSON_TYPE);
  }))),
];
