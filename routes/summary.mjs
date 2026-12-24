// For another program of yours (a control panel, a status page), with SUMMARY_TOKEN: a read-only summary of every site.
import { route, bearer, JSON_TYPE } from '../lib/http.mjs';
import { same } from '../lib/auth.mjs';

export default ({ report, summaryToken }) => {
  const handle = async ({ req, query, send }) => {
    if (!summaryToken || !same(bearer(req), summaryToken)) return send(401, { error: 'unauthorized' });
    const sites = await report(null, 'summary', { days: Math.max(1, Math.min(90, Number(query.days) || 7)) });
    return send(200, `{"generatedAt":${Date.now()},"sites":${sites}}`, JSON_TYPE);
  };
  return [
    route('GET', '/api/summary', handle),
  ];
};
