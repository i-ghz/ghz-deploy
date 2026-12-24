// The second factor of the password: with it, the login also asks for the code of an authenticator app (TOTP, RFC 6238), or for one
// of ten recovery codes. There is one admin, so one key. GitHub has a second factor of its own: nothing here concerns that login.
//
// The database holds the key encrypted, and a mark of each recovery code. Both need SESSION_SECRET, so a copy of the file alone makes
// no code. With another SESSION_SECRET none of it can be read: the password then opens nothing, instead of opening alone.
// Everything is read in the database each time: `node scripts/second-factor.mjs off` works on a server that is running.
import { createCipheriv, createDecipheriv, createHmac, hkdfSync, randomBytes, randomInt } from 'node:crypto';
import { same } from './auth.mjs';

const STEP = 30_000; // a code lasts 30 seconds
const AROUND = [-1, 0, 1]; // accepted with the code of now: the one before and the one after, for a phone up to 30 seconds late or early
const RECOVERY = 10;
const TO_CONFIRM = 10 * 60_000; // between the QR code and its first code
/**
 * Wrong codes that came with the right password, from every address together: who knows the password can use many addresses, and three
 * codes in a million are good at any moment. At 30 a day, someone who tries for a whole year has 3 chances in 100. Past them only a
 * recovery code is accepted, since nobody can guess one: the owner still gets in.
 */
export const WRONG = { most: 30, during: 86_400_000 };

const LETTERS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
/** The same bits, cut in groups of another length. */
const regroup = (values, from, to) => (values.map((v) => v.toString(2).padStart(from, '0')).join('').match(new RegExp(`.{${to}}`, 'g')) ?? []).map((bits) => parseInt(bits, 2));
/** 20 bytes are exactly 32 letters: no "=" at the end. */
export const toBase32 = (bytes) => regroup([...bytes], 8, 5).map((v) => LETTERS[v]).join('');
export const fromBase32 = (text) => Buffer.from(regroup([...text].map((c) => LETTERS.indexOf(c)), 5, 8));

export const stepOf = (time) => Math.floor(time / STEP);
/** The code of a key during one step of 30 seconds. SHA-1 and 6 digits: the only choice that every app reads. */
export function codeAt(key, step, digits = 6) {
  const count = Buffer.alloc(8);
  count.writeBigUInt64BE(BigInt(step));
  const mac = createHmac('sha1', key).update(count).digest();
  return String((mac.readUInt32BE(mac[19] & 15) & 0x7fffffff) % 10 ** digits).padStart(digits, '0');
}
/** The step a code belongs to, among the ones accepted now and never used, or null. */
const stepFor = (key, code, used = 0) => AROUND.map((n) => stepOf(Date.now()) + n).find((step) => step > used && same(codeAt(key, step), code)) ?? null;

/** Off, whatever the state it is in. Also used by scripts/second-factor.mjs, which has no SESSION_SECRET. */
export const turnOff = (db) => db.tx(() => {
  db.run('DELETE FROM recovery_codes');
  db.run('DELETE FROM wrong_codes');
  return db.run('DELETE FROM second_factor').changes === 1; // was it on?
});

export function secondFactor({ db, password, secret }) {
  const derive = (use) => Buffer.from(hkdfSync('sha256', secret, '', `second factor: ${use}`, 32));
  const sealing = derive('key'), marking = derive('marks');
  const mark = (text) => createHmac('sha256', marking).update(text).digest('base64url');
  const forPassword = mark(`password ${password}`); // a new password starts with no wrong code
  const seal = (bytes) => {
    const iv = randomBytes(12), cipher = createCipheriv('aes-256-gcm', sealing, iv);
    const text = Buffer.concat([cipher.update(bytes), cipher.final()]);
    return Buffer.concat([iv, cipher.getAuthTag(), text]).toString('base64url');
  };
  /** The key, or null when it was sealed with another SESSION_SECRET. */
  const unseal = (sealed) => {
    try {
      const all = Buffer.from(sealed, 'base64url');
      const plain = createDecipheriv('aes-256-gcm', sealing, all.subarray(0, 12), { authTagLength: 16 }).setAuthTag(all.subarray(12, 28));
      return Buffer.concat([plain.update(all.subarray(28)), plain.final()]);
    } catch {
      return null;
    }
  };
  const line = () => db.get('SELECT key, made_at, step FROM second_factor');
  const wrongCodes = () => db.get('SELECT COUNT(*) AS n FROM wrong_codes WHERE password = ? AND at > ?', forPassword, Date.now() - WRONG.during).n;
  let started = null; // the key of the QR code on screen: { key, until }. In memory only, it serves nowhere before its first code

  return {
    on: () => !!line(),
    /** `held`: too many wrong codes, only a recovery code is accepted. `readable`: false when SESSION_SECRET has changed. */
    state() {
      const now = line();
      if (!now) return { on: false };
      const wrong = wrongCodes();
      return { on: true, since: now.made_at, left: db.get('SELECT COUNT(*) AS n FROM recovery_codes').n, wrong, held: wrong >= WRONG.most, readable: !!unseal(now.key) };
    },
    /** A new key, for the QR code. It takes the place of the one that was not confirmed. */
    start() {
      started = { key: randomBytes(20), until: Date.now() + TO_CONFIRM };
      return toBase32(started.key);
    },
    isStarted: () => started?.until > Date.now(),
    /** The first right code turns it on, and is spent. Returns the recovery codes: the only time they can be read. Null: wrong code. */
    confirm(code) {
      const { key } = started, step = stepFor(key, spaceless(code));
      if (step === null) return null;
      const codes = Array.from({ length: RECOVERY }, () => Array.from({ length: 4 }, () => String(randomInt(10_000)).padStart(4, '0')).join('-'));
      db.tx(() => {
        db.run('INSERT INTO second_factor (id, key, made_at, step) VALUES (1, ?, ?, ?)', seal(key), Date.now(), step);
        for (const c of codes) db.run('INSERT INTO recovery_codes (mark) VALUES (?)', mark(`recovery ${spaceless(c)}`));
      });
      started = null;
      return codes;
    },
    /**
     * Is this a right code? It is spent by the same statement that finds it unspent: two requests that bring it at the same instant,
     * even to two servers on this database, cannot both be right. Only to be asked once the password was right.
     */
    check(given) {
      const code = spaceless(given);
      if (/^\d{16}$/.test(code)) return db.run('DELETE FROM recovery_codes WHERE mark = ?', mark(`recovery ${code}`)).changes === 1;
      const now = line();
      if (!now || !/^\d{6}$/.test(code) || wrongCodes() >= WRONG.most) return false;
      const key = unseal(now.key), step = key && stepFor(key, code, now.step);
      if (step && db.run('UPDATE second_factor SET step = ? WHERE step < ?', step, step).changes === 1) return true;
      db.run('DELETE FROM wrong_codes WHERE at < ?', Date.now() - WRONG.during);
      db.run('INSERT INTO wrong_codes (at, password) VALUES (?, ?)', Date.now(), forPassword);
      console.warn(`[auth] the right password came with a wrong code, ${wrongCodes()} in 24 hours (${WRONG.most} at most). If this was not you, change ADMIN_PASSWORD`);
      return false;
    },
    turnOff: () => turnOff(db),
  };
}

/** A code as it was typed: apps show "123 456", recovery codes have dashes. */
const spaceless = (code) => (typeof code === 'string' ? code.replace(/[\s-]/g, '') : '');
