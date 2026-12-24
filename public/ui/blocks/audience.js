// Who visits and what they do, as ranked lists (overview report): pages, where people come from, where they are, with what, and the
// goals they reach.
import { T } from '../words.js';
import { esc, n, pct, country, flag, channelLabel, api } from '../kit.js';
import { ranking } from '../bricks/ranking.js';
import { periodQuery } from '../period.js';

/** What Analytics and Reading ask: one report with the pages in it, so the server computes it once for both. */
export const visitsPath = (site, q) => `/api/sites/${site.id}/overview?${q}&pages=200`;
/** The same report with its lists whole, for "Show all". */
const all = (site) => api(`/api/sites/${site.id}/overview?${periodQuery()}&full=1`);

/** As a share of all the visitors of the period. */
const share = (d, x) => {
  const part = d.current.visitors ? x.visitors / d.current.visitors : 0;
  return part > 0 && part < 0.005 ? T.lessThan(pct(0.01)) : pct(Math.min(1, part));
};
const columns = () => [{ label: T.col.visitors }, { label: T.col.share }];
/** A row: its name (HTML you built), its visitors and their share. */
const row = (d, html, x, title = '') => ({
  html, value: x.visitors, shown: [n(x.visitors), share(d, x)],
  title: [title, T.shareOfVisitors(share(d, x)), x.views != null && `${n(x.views)} ${T.kpi.pageviews}`].filter(Boolean).join(' · '),
});
const path = (x, key) => (x.label === key ? esc(key) : `${esc(x.label)} <small>${esc(key)}</small>`);
const named = (key, label) => ({ key, label, columns, rows: (d) => d[key].map((x) => row(d, esc(x.label ?? T.unknown), x)) });
const visitPages = (key, label) => ({ key, label, columns, rows: (d) => d[key].map((x) => row(d, path(x, x.key), x, x.key)) });

export const pages = ranking({
  id: 'pages', size: 7, label: T.pages, unit: T.col.visitors, all,
  tabs: [
    { key: 'pages', label: T.pages, columns, rows: (d) => d.pages.map((p) => row(d, path(p, p.path), p, p.path)) },
    visitPages('entries', T.lists.entries),
    visitPages('exits', T.lists.exits),
    {
      key: 'links', label: T.lists.links, empty: T.lists.noLinks, columns: () => [{ label: T.col.visitors }, { label: T.col.clicks }],
      rows: (d) => d.links.map((x) => ({ html: `${esc(x.label)}${x.text ? ` <small>${esc(x.text)}</small>` : ''}`, value: x.visitors, title: x.href, shown: [n(x.visitors), n(x.clicks)] })),
    },
  ],
});

export const referrers = ranking({
  id: 'referrers', size: 7, label: T.sources, unit: T.col.visitors, all,
  tabs: [
    { key: 'referrers', label: T.sources, columns, rows: (d) => d.sources.map((x) => row(d, `${esc(x.label)}${x.channel === 'direct' ? '' : ` <small>${esc(channelLabel(x.channel))}</small>`}`, x)) },
    { key: 'channels', label: T.channels, columns, rows: (d) => d.channels.map((x) => row(d, esc(channelLabel(x.channel)), x)) },
    { key: 'utm', label: T.lists.campaigns, empty: T.noUtm, columns, rows: (d) => d.utm.map((x) => row(d, `<small>utm_${esc(x.name)}</small> ${esc(x.value)}`, x)) },
  ],
});

const flagged = (code, html) => `<span class="flag" aria-hidden="true">${flag(code)}</span>${html}`;
/** 'US~Illinois~Springfield': the city, then where it is, because several towns have the same name. */
const place = (x) => {
  const [code, ...parts] = x.key.split('~');
  const around = [...parts.slice(0, -1).filter(Boolean), code && country(code)].filter(Boolean).join(', ');
  return flagged(code, `${esc(x.label)}${around ? ` <small>${esc(around)}</small>` : ''}`);
};
export const countries = ranking({
  id: 'countries', size: 7, label: T.countries, unit: T.col.visitors, all,
  tabs: [
    { key: 'countries', label: T.countries, columns, note: (d) => (d.measures.regions || d.measures.cities ? '' : T.lists.noPlaces), rows: (d) => d.countries.map((x) => row(d, flagged(x.label, esc(x.label ? country(x.label) : T.unknown)), x)) },
    { key: 'regions', label: T.lists.regions, hide: (d) => !d.measures.regions, columns, rows: (d) => d.regions.map((x) => row(d, place(x), x)) },
    { key: 'cities', label: T.lists.cities, hide: (d) => !d.measures.cities, columns, rows: (d) => d.cities.map((x) => row(d, place(x), x)) },
  ],
});

export const devices = ranking({
  id: 'devices', size: 7, label: T.devices, unit: T.col.visitors, all,
  tabs: [named('devices', T.devices), named('browsers', T.browsers), named('systems', T.lists.systems)],
});

/** Each goal with the sources that brought the most people to it. */
const from = (goal) => goal.sources.slice(0, 3).map((s) => `${s.label} ${n(s.visitors)}`).join(' · ');
export const goals = ranking({
  id: 'goals', size: 7, unit: T.col.visitors, all,
  tabs: [{
    key: 'goals', label: T.lists.goals, empty: T.lists.noGoals, columns: () => [{ label: T.col.visitors }, { label: T.col.reached }, { label: T.col.share }],
    rows: (d) => d.goals.map((x) => ({ html: `${esc(x.name)}${x.sources.length ? ` <small>${esc(from(x))}</small>` : ''}`, value: x.visitors, shown: [n(x.visitors), n(x.count), share(d, x)], title: x.name })),
  }],
});
