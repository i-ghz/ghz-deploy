// Vercel Web Analytics -> history rows (lib/history.mjs), in the words this server uses for its own data.
// Input: the files written by `node scripts/vercel.mjs export`, one JSON array per dimension:
//   days.json [{ timestamp, visitors, pageviews }], requestPath.json [{ timestamp, visitors, pageviews, requestPath }], ...
//   and, when it could be read, bounces.json [{ timestamp, bounces }]: the visitors of a day who left after one page.
// Its deployments too: deployments.json, some fields of each deployment as Vercel gives them -> lib/past-deploys.mjs.
import { sourceFromHost } from '../sources.mjs';

export const FILES = { days: 'total', requestPath: 'page', referrerHostname: 'source', country: 'country', deviceType: 'device', browserName: 'browser', osName: 'os' };

const BROWSERS = [
  [/instagram/i, 'Instagram'], [/facebook/i, 'Facebook'], [/tiktok/i, 'TikTok'], [/telegram/i, 'Telegram'],
  [/edge/i, 'Edge'], [/opera/i, 'Opera'], [/samsung/i, 'Samsung'], [/firefox/i, 'Firefox'],
  [/chrom/i, 'Chrome'], [/safari|webkit/i, 'Safari'],
];
const SYSTEMS = [[/^ios$|ipad|iphone/i, 'iOS'], [/android/i, 'Android'], [/mac/i, 'macOS'], [/windows/i, 'Windows'], [/chrome ?os/i, 'ChromeOS'], [/linux|ubuntu|fedora/i, 'Linux']];
const pick = (list, v) => list.find(([re]) => re.test(v))?.[1] ?? 'other';

/** One Vercel value as this server would have written it. `self` is the site's own domain. */
export function normalize(dim, value, self = '') {
  const v = String(value ?? '').trim();
  if (v === 'Others') return 'other'; // Vercel groups what is past its 100 values under "Others"
  if (dim === 'page') return v || '/';
  if (dim === 'source') {
    const host = v.toLowerCase().replace(/^www\./, '');
    if (!host || host === self.replace(/^www\./, '') || host.endsWith(`.${self}`)) return 'direct';
    return sourceFromHost(host) || 'direct';
  }
  if (!v) return null;
  if (dim === 'country') return v.toUpperCase();
  if (dim === 'device') return (['desktop', 'mobile', 'tablet'].includes(v.toLowerCase()) ? v.toLowerCase() : 'other');
  if (dim === 'browser') return pick(BROWSERS, v);
  if (dim === 'os') return pick(SYSTEMS, v);
  return v;
}

/** files: { days: [...], requestPath: [...], ..., bounces?: [...] } -> [{ day, dim, key, visitors, pageviews, bounces? }] */
export function vercelRows(files, self = '') {
  const rows = [], bounces = new Map((files.bounces ?? []).map((r) => [String(r.timestamp).slice(0, 10), r.bounces]));
  for (const [file, dim] of Object.entries(FILES)) {
    for (const r of files[file] ?? []) {
      if (!r?.timestamp || !(r.visitors || r.pageviews)) continue;
      const key = dim === 'total' ? '' : normalize(dim, r[file], self);
      if (key == null) continue;
      const day = r.timestamp.slice(0, 10);
      rows.push({ day, dim, key, visitors: r.visitors, pageviews: r.pageviews, ...(dim === 'total' && bounces.has(day) ? { bounces: bounces.get(day) } : {}) });
    }
  }
  return rows;
}

const STATUS = { READY: 'ready', ERROR: 'failed', CANCELED: 'canceled', BLOCKED: 'blocked' };
const HOSTS = ['github', 'gitlab', 'bitbucket'];
const words = (v, max = 300) => (typeof v === 'string' && v.trim() ? v.trim().slice(0, max) : null);

/** [{ uid, state, target, created, buildingAt, ready, creator, meta }] -> rows of lib/past-deploys.mjs. One that was still going on is left out. */
export function vercelDeploys(list) {
  return list.filter((d) => words(d?.uid) && Number.isFinite(d.created) && STATUS[d.state]).map((d) => {
    const git = (key) => HOSTS.map((host) => words(d.meta?.[host + key], 2000)).find(Boolean) ?? null;
    const [first, ...rest] = (git('CommitMessage') ?? '').split('\n').map((line) => line.trim()).filter(Boolean);
    const merge = /^Merge pull request #(\d+) from /.exec(first ?? '');
    const built = d.state === 'READY' || d.state === 'ERROR', seconds = (d.ready - d.buildingAt) / 1000;
    return {
      id: d.uid, at: d.created, status: STATUS[d.state],
      seconds: built && d.buildingAt && d.ready && seconds >= 0 ? Math.round(seconds) : null,
      environment: d.target === 'production' ? 'production' : 'preview',
      branch: words(git('CommitRef'), 200),
      commit: words(git('CommitSha')?.slice(0, 7)),
      title: words(merge && rest.length ? rest[0] : first), // the title of a pull request is under "Merge pull request #24 from ..."
      pr: Number(merge?.[1] ?? /\(#(\d+)\)$/.exec(first ?? '')?.[1] ?? git('PrId')) || null,
      author: words(git('CommitAuthorLogin') ?? git('CommitAuthorName') ?? d.creator?.username, 100),
    };
  });
}
