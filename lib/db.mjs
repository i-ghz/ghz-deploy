// The database: one SQLite file (node:sqlite, built into Node 22.13+). A change of the tables is a new step at the end of STEPS:
// each one is applied once, at start-up. A step is SQL, or a function that receives the database.
import { DatabaseSync } from 'node:sqlite';
import { mkdirSync, statfsSync } from 'node:fs';
import { getHeapSpaceStatistics } from 'node:v8';
import { dirname } from 'node:path';

const STEPS = [
  `
  CREATE TABLE sites (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    domain TEXT NOT NULL,
    timezone TEXT NOT NULL DEFAULT 'UTC',
    config TEXT NOT NULL DEFAULT '{}',    -- page names, excluded pages (lib/config.mjs)
    keep_days INTEGER NOT NULL DEFAULT 0, -- how long its visits are kept: 0 is for ever (lib/keep.mjs)
    created_at INTEGER NOT NULL
  );

  -- A visit (30 minutes without activity ends it), with where it came from. visitor: an id of the browser with consent, else a
  -- hash that changes every day.
  CREATE TABLE visits (
    site TEXT NOT NULL, id TEXT NOT NULL, visitor TEXT NOT NULL,
    started_at INTEGER NOT NULL, last_at INTEGER NOT NULL,
    pages INTEGER NOT NULL DEFAULT 0, duration INTEGER NOT NULL DEFAULT 0,
    entry TEXT, exit TEXT,
    source TEXT NOT NULL DEFAULT 'direct', channel TEXT NOT NULL DEFAULT 'direct', medium TEXT, campaign TEXT, referrer TEXT,
    country TEXT, region TEXT, city TEXT, device TEXT, browser TEXT, os TEXT,
    PRIMARY KEY (site, id)
  );
  CREATE INDEX visits_time ON visits (site, started_at);
  -- The visit going on of a visitor who sends no id is found by who they are. visits_last holds the visitor too, or SQLite would
  -- count who is online on visits_of, that has every visit of the site.
  CREATE INDEX visits_last ON visits (site, last_at, visitor);
  CREATE INDEX visits_of ON visits (site, visitor, last_at);

  -- What happened: view (with time and reading depth), click (link and its text), goal.
  CREATE TABLE events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site TEXT NOT NULL, ts INTEGER NOT NULL, visitor TEXT NOT NULL, visit TEXT NOT NULL,
    kind TEXT NOT NULL, path TEXT NOT NULL, ref TEXT, text TEXT,
    ms INTEGER, depth INTEGER, data TEXT
  );
  CREATE INDEX events_time ON events (site, ts);
  CREATE INDEX events_visit ON events (site, visit);
  -- The pages of a period are read from this index alone, without the table.
  CREATE INDEX events_views ON events (site, ts, path, visitor, ms, depth) WHERE kind = 'view';

  -- Speed measured in real browsers.
  CREATE TABLE vitals (
    site TEXT NOT NULL, ts INTEGER NOT NULL, path TEXT NOT NULL, device TEXT,
    lcp REAL, inp REAL, cls REAL, fcp REAL, ttfb REAL
  );
  CREATE INDEX vitals_time ON vitals (site, ts);

  -- Visitors without consent are a hash with the salt of the day; old salts are deleted.
  CREATE TABLE salts (day TEXT PRIMARY KEY, value TEXT NOT NULL);

  -- The hits that were not counted, and why (lib/collect/left-out.mjs).
  CREATE TABLE left_out (
    site TEXT NOT NULL, day INTEGER NOT NULL, why TEXT NOT NULL, n INTEGER NOT NULL, last_at INTEGER NOT NULL,
    PRIMARY KEY (site, day, why)
  );

  -- Numbers imported from another tool (Vercel Web Analytics...), one row per day and value. ts is noon UTC of the day, so the day
  -- stays the same in any time zone. dim: total, page, source, country, device, browser, os. bounces: how many visitors of the day
  -- left after one page, NULL when the other tool did not say.
  CREATE TABLE history (
    site TEXT NOT NULL, ts INTEGER NOT NULL, dim TEXT NOT NULL, key TEXT NOT NULL,
    visitors INTEGER NOT NULL DEFAULT 0, pageviews INTEGER NOT NULL DEFAULT 0, bounces INTEGER, origin TEXT NOT NULL,
    PRIMARY KEY (site, dim, ts, key)
  );

  -- The deployments another host made before this server (lib/past-deploys.mjs).
  CREATE TABLE past_deploys (
    site TEXT NOT NULL, id TEXT NOT NULL, at INTEGER NOT NULL, status TEXT, seconds INTEGER, environment TEXT, branch TEXT,
    commit_id TEXT, title TEXT, pr INTEGER, author TEXT, origin TEXT NOT NULL, PRIMARY KEY (site, id)
  );

  -- The icon of each site (lib/icons.mjs). mark: a name made from what it holds. All three are null for a site that has none.
  CREATE TABLE icons (domain TEXT PRIMARY KEY, at INTEGER NOT NULL, mark TEXT, type TEXT, body BLOB);
  CREATE INDEX icons_mark ON icons (mark);

  -- The login. ended_sessions: the ones someone logged out of, until the day their cookie would have ended. seen_sessions: when each
  -- one was last used, to the hour: one that nobody uses closes before its cookie ends.
  CREATE TABLE login_failures (ip TEXT NOT NULL, ts INTEGER NOT NULL);
  CREATE INDEX login_failures_ip ON login_failures (ip, ts);
  CREATE TABLE ended_sessions (id TEXT PRIMARY KEY, until INTEGER NOT NULL);
  CREATE TABLE seen_sessions (id TEXT PRIMARY KEY, at INTEGER NOT NULL, until INTEGER NOT NULL);

  -- The second factor of the password (lib/second-factor.mjs). No line in it: it is off. key is encrypted, step is the time of the
  -- last code accepted, in steps of 30 seconds. wrong_codes: the ones that came with the right password, and a mark of it.
  CREATE TABLE second_factor (id INTEGER PRIMARY KEY CHECK (id = 1), key TEXT NOT NULL, made_at INTEGER NOT NULL, step INTEGER NOT NULL);
  CREATE TABLE recovery_codes (mark TEXT PRIMARY KEY);
  CREATE TABLE wrong_codes (at INTEGER NOT NULL, password TEXT NOT NULL);
  `,
];

/** The bytes in use in the database. Its file never gets smaller: what was erased is room inside it, that the next visits fill first. */
export const bytesUsed = (db) => db.get('SELECT (page_count - freelist_count) * page_size AS used FROM pragma_page_count, pragma_freelist_count, pragma_page_size').used;

/**
 * () => is there room for more visits? Looked at twice a minute. Anyone can send hits, and the sites share the disk: visits stop
 * being counted when less than `least` bytes are free on it, or when the database has `most`.
 */
export function roomLeft(file, { least = 500 * 1024 ** 2, most = Infinity, stat = statfsSync, size = () => 0 } = {}) {
  let ok = true, next = 0; // on performance.now(): the clock can be put back
  return () => {
    if (file === ':memory:' || performance.now() < next) return ok;
    next = performance.now() + 30_000;
    const { bavail, bsize } = stat(dirname(file));
    const free = bavail * bsize > least, now = free && size() < most;
    if (ok && !now) console.error(`[db] ${free ? 'the database has reached DATABASE_MAX_GB' : 'less than 500 MB free on the disk'}: visits are not counted until there is room`);
    return (ok = now);
  };
}

export function openDb(file) {
  if (file !== ':memory:') {
    mkdirSync(dirname(file), { recursive: true });
    process.env.SQLITE_TMPDIR ??= dirname(file); // for big reports (openToRead). In a container, /tmp is often memory. Read when the first database opens
  }
  const db = new DatabaseSync(file);
  db.exec('PRAGMA journal_mode = WAL; PRAGMA synchronous = NORMAL; PRAGMA busy_timeout = 5000; PRAGMA temp_store = MEMORY;'); // sorting needs no folder to write in
  db.exec('CREATE TABLE IF NOT EXISTS schema_steps (n INTEGER PRIMARY KEY, at INTEGER NOT NULL)');
  const done = new Set(db.prepare('SELECT n FROM schema_steps').all().map((r) => r.n));
  STEPS.forEach((step, i) => {
    if (done.has(i + 1)) return;
    db.exec('BEGIN');
    try {
      if (typeof step === 'function') step(ways(db));
      else db.exec(step);
      db.prepare('INSERT INTO schema_steps (n, at) VALUES (?, ?)').run(i + 1, Date.now());
      db.exec('COMMIT');
    } catch (e) {
      db.exec('ROLLBACK');
      throw e;
    }
  });
  db.exec('PRAGMA secure_delete = ON'); // what is erased is written over in the file, or it could still be read there
  if (done.size < STEPS.length) db.exec('PRAGMA wal_checkpoint(TRUNCATE)'); // what a step erased leaves the file now, not at some later write
  return ways(db);
}

/**
 * The same database for a second thread, that only reads. openDb() has made it and brought it up to date.
 * `most`: bytes of JavaScript memory. Rows are read one by one, and past it the report stops with an error. The limit Node puts on a
 * thread is not enough: one big allocation on top of it, like the list of a million rows, ends the whole server.
 */
export function openToRead(file, most = Infinity) {
  const db = new DatabaseSync(file, { readOnly: true });
  db.exec('PRAGMA busy_timeout = 5000; PRAGMA temp_store = FILE; PRAGMA cache_size = -16384;');
  const read = ways(db);
  const kept = () => getHeapSpaceStatistics().reduce((sum, s) => sum + (/^(old|large_object)_space$/.test(s.space_name) ? s.space_used_size : 0), 0); // without what was just made, and goes soon
  function* each(sql, ...p) {
    let n = 0;
    for (const row of read.each(sql, ...p)) {
      if (++n % 1000 === 0 && kept() > most) throw new Error('this report needs too much memory');
      yield row;
    }
  }
  return { ...read, each, all: (sql, ...p) => [...each(sql, ...p)] };
}

/** How the rest of the code asks: get, all, each, run, tx. */
function ways(db) {
  const cache = new Map();
  const st = (sql) => {
    let s = cache.get(sql);
    if (!s) cache.set(sql, (s = db.prepare(sql)));
    return s;
  };
  return {
    raw: db,
    get: (sql, ...p) => st(sql).get(...p),
    all: (sql, ...p) => st(sql).all(...p),
    /** Row by row, for a query that returns many: they are never all in memory. */
    each: (sql, ...p) => st(sql).iterate(...p),
    run: (sql, ...p) => st(sql).run(...p),
    tx(fn) {
      db.exec('BEGIN');
      try {
        const out = fn();
        db.exec('COMMIT');
        return out;
      } catch (e) {
        db.exec('ROLLBACK');
        throw e;
      }
    },
    close: () => db.close(),
  };
}
