// The hits that were not counted, by site, by day and by reason. The browser is told nothing (it could not do anything about
// it), so without this a site that stops being measured would only look quiet. No address and no page is kept, only numbers.
// They are added up in memory and written once a minute: a flood of hits is not a flood of writes.
const DAY = 86_400_000;
const KEPT = 90; // days

// Why, most serious first. The words are in public/ui/words.js.
export const REASONS = [
  'disk', //     less than 500 MB left on the disk of the database, or the database has DATABASE_MAX_GB
  'server', //   too many hits in a minute, all sites together
  'site', //     too many hits in a minute for this site
  'address', //  too many hits in a minute from one address
  'origin', //   sent by a page of another domain
  'bot', //      a known robot
  'excluded', // a page left out in the settings of the site
];
/** The ones that stop real visits, whoever they come from: said on the first page. */
const PAUSED = ['disk', 'server', 'site'];

export function leftOut(db, every = 60_000) {
  let waiting = new Map(); // "site day why" -> [site, day, why, how many, last time]
  const write = () => {
    if (!waiting.size) return;
    const rows = [...waiting.values()];
    waiting = new Map();
    try {
      db.tx(() => {
        for (const row of rows) db.run('INSERT INTO left_out (site, day, why, n, last_at) VALUES (?, ?, ?, ?, ?) ON CONFLICT (site, day, why) DO UPDATE SET n = n + excluded.n, last_at = excluded.last_at', ...row);
        db.run('DELETE FROM left_out WHERE day < ?', Math.floor(Date.now() / DAY) - KEPT);
      });
    } catch (e) {
      console.error('[left out]', e.message); // a full disk: the counters are not worth stopping for
    }
  };
  const timer = setInterval(write, every);
  timer.unref();
  return {
    /** `site` is the id of a site that exists. */
    add(site, why, now = Date.now()) {
      const day = Math.floor(now / DAY), key = `${site} ${day} ${why}`;
      const row = waiting.get(key);
      if (row) (row[3]++, (row[4] = now));
      else waiting.set(key, [site, day, why, 1, now]);
    },
    /** [{ why, n, last_at }] for the last 7 days (UTC), most serious first. */
    of(site, now = Date.now()) {
      write();
      return db.all('SELECT why, SUM(n) AS n, MAX(last_at) AS last_at FROM left_out WHERE site = ? AND day > ? GROUP BY why', site, Math.floor(now / DAY) - 7)
        .sort((a, b) => REASONS.indexOf(a.why) - REASONS.indexOf(b.why));
    },
    /** Why visits of this site were lost in the last hour: 'disk', 'server', 'site', or null. */
    paused(site, now = Date.now()) {
      write();
      const recent = db.all('SELECT why FROM left_out WHERE site = ? AND day >= ? AND last_at > ?', site, Math.floor(now / DAY) - 1, now - 3_600_000).map((r) => r.why);
      return PAUSED.find((why) => recent.includes(why)) ?? null;
    },
    stop() {
      clearInterval(timer);
      write();
    },
  };
}
