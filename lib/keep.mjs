// How long visits are kept. Each site chooses in its Settings; 0, the default, keeps them for ever. What is older goes for good:
// pages seen, visits, speed measures. The days imported from another tool stay: they name nobody. Looked at once an hour, a few
// hundred rows at a time, so the hits that come in meanwhile do not wait.
import { forgetMeasuredDays, trackedSince } from './history.mjs';

const DAY = 86_400_000;

/** The choices, in days. Anything else is refused: a typo must not erase a year. */
export const KEEP = [0, 90, 180, 395, 760];

const OLD = {
  events: 'DELETE FROM events WHERE id IN (SELECT id FROM events WHERE site = ? AND ts < ? LIMIT ?)',
  visits: 'DELETE FROM visits WHERE rowid IN (SELECT rowid FROM visits WHERE site = ? AND started_at < ? LIMIT ?)',
  vitals: 'DELETE FROM vitals WHERE rowid IN (SELECT rowid FROM vitals WHERE site = ? AND ts < ? LIMIT ?)',
};
const turn = () => new Promise((r) => setImmediate(r));

/** Erase what is too old. Returns how many rows went. `go()` false stops it between two batches. */
export async function eraseOld(db, { now = Date.now(), batch = 500, go = () => true } = {}) {
  let gone = 0;
  db.run('DELETE FROM salts WHERE day < ?', new Date(now).toISOString().slice(0, 10)); // the first visitor of the day does it too, but maybe nobody came
  for (const { id, keep_days } of db.all('SELECT id, keep_days FROM sites WHERE keep_days > 0')) {
    const before = now - keep_days * DAY;
    if (trackedSince(db, id) < before) forgetMeasuredDays(db, id);
    for (const sql of Object.values(OLD)) {
      for (let changes = batch; changes === batch && go(); await turn()) {
        ({ changes } = db.run(sql, id, before, batch));
        gone += changes;
      }
    }
  }
  return gone;
}

/** Every hour, and a minute after the start. Returns how to stop it. */
export function keepClean(db) {
  let going = false, stopped = false;
  const look = async () => {
    if (going || stopped) return;
    going = true;
    try {
      const gone = await eraseOld(db, { go: () => !stopped });
      // The journal next to the file still has the old pages: emptied now, unless a report is reading (then in an hour).
      if (!stopped) db.raw.exec('PRAGMA busy_timeout = 0; PRAGMA wal_checkpoint(TRUNCATE); PRAGMA busy_timeout = 5000');
      if (gone) console.log(`[keep] ${gone} rows older than what their site keeps were erased`);
    } catch (e) {
      if (!stopped) console.error('[keep]', e.message);
    } finally {
      going = false;
    }
  };
  const timers = [setTimeout(look, 60_000), setInterval(look, 3_600_000)];
  timers.forEach((t) => t.unref());
  return () => ((stopped = true), timers.forEach(clearInterval));
}
