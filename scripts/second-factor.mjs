// The second factor of the password, from the server: for someone who lost their phone and their recovery codes.
//
//   node scripts/second-factor.mjs off [database]    turn it off, and end every open session (database: $DATABASE or data/analytics.db)
//   node scripts/second-factor.mjs code <key>        what an app would show now for this key. To try the demo without a phone
//
// The dashboard can stay on, and does not have to start again: the password alone opens it from now on.
import { existsSync } from 'node:fs';
import { openDb, openToRead } from '../lib/db.mjs';
import { sessions } from '../lib/auth.mjs';
import { codeAt, fromBase32, stepOf, turnOff } from '../lib/second-factor.mjs';

const [command, given] = process.argv.slice(2);

function off(file) {
  // Opening would make an empty database, and say that everything is off.
  if (!existsSync(file)) throw new Error(`There is no database at ${file}. Set DATABASE to the one of the dashboard, or give its path: node scripts/second-factor.mjs off <database>`);
  // So would opening the file of another program: it would get all the tables of the dashboard. Looked at first, without writing.
  const look = openToRead(file), known = look.get("SELECT 1 FROM sqlite_master WHERE name = 'second_factor'");
  look.close();
  if (!known) throw new Error(`${file} is not the database of a dashboard that has a second factor. Nothing was changed in it. Set DATABASE to the right one, or give its path`);
  const db = openDb(file);
  const was = turnOff(db);
  sessions({ db }).endAll();
  db.close();
  console.log(was
    ? `Off, in ${file}. Every session is closed: log in with the password alone, then turn it on again in the dashboard.`
    : `It was not on in ${file}. Every session is closed. If the dashboard still asks for a code, it uses another database: set DATABASE to it.`);
}

try {
  if (command === 'off') off(given || process.env.DATABASE || 'data/analytics.db');
  else if (command === 'code' && /^[A-Z2-7]{32}$/.test(given)) console.log(codeAt(fromBase32(given), stepOf(Date.now())));
  else throw new Error('node scripts/second-factor.mjs off [database]\nnode scripts/second-factor.mjs code <key of 32 letters and digits>');
} catch (e) {
  console.error(e.message);
  process.exitCode = 1;
}
