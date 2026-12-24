// The deployments another host made before this server: a list to read. They have no log here, and none can be put back.
const MOST = 2000; // per site, the newest ones

/** Replace what was imported from `origin`. rows: [{ id, at, status, seconds, environment, branch, commit, title, pr, author }], unknown is null. */
export function importDeploys(db, site, origin, rows) {
  const kept = [...rows].sort((a, b) => b.at - a.at).slice(0, MOST);
  db.tx(() => {
    db.run('DELETE FROM past_deploys WHERE site = ? AND origin = ?', site, origin);
    for (const r of kept) {
      db.run('INSERT OR REPLACE INTO past_deploys (site, id, at, status, seconds, environment, branch, commit_id, title, pr, author, origin) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        site, r.id, r.at, r.status, r.seconds, r.environment, r.branch, r.commit, r.title, r.pr, r.author, origin);
    }
  });
  return kept.length;
}

/** Newest first, with the fields of a release of docs/deploys.md, and `origin`. */
export const pastDeploys = (db, site) =>
  db.all('SELECT id, at, status, seconds, environment, branch, commit_id AS "commit", title, pr, author, origin FROM past_deploys WHERE site = ? ORDER BY at DESC, id', site).map((r) => ({ ...r, log: false }));
