// Dashboard login: GitHub, or one admin password (10 wrong tries per address per 15 minutes). Then a signed cookie for 30 days,
// that closes after 7 days without use. The password can ask for a second factor (lib/second-factor.mjs), set here too.
import { route } from '../lib/http.mjs';
import { secure } from '../lib/auth.mjs';
import { W } from '../lib/words.mjs';

const WINDOW = 15 * 60_000;

export default ({ db, session, factor, github, deploys, limited, ownPages, admin }) => {
  /**
   * What someone types to prove who they are, at the login or in Settings. `prove(body, c)` returns what to send, or nothing when it
   * is wrong. All wrong tries of an address count together, whatever was wrong and wherever it was typed.
   */
  const proof = (status, prove, wrong) => async (c) => {
    const body = (await c.json(2_000)) ?? {};
    // Counted after the body has arrived: from here to the answer nothing else runs, so tries sent together are all counted.
    const ip = c.req.network;
    if (db.get('SELECT COUNT(*) AS n FROM login_failures WHERE ip = ? AND ts > ?', ip, Date.now() - WINDOW).n >= 10) return c.send(429, { error: W.tooManyTries });
    // Written before the answer is known, and taken back when it is right: with a full disk nothing can be written, so nothing can be tried.
    const { lastInsertRowid: tried } = db.run('INSERT INTO login_failures (ip, ts) VALUES (?, ?)', ip, Date.now());
    const slow = new Promise((r) => setTimeout(r, 400)); // from now, so the time of a refusal does not tell what was wrong
    const answer = prove(body, c);
    if (answer) {
      db.run('DELETE FROM login_failures WHERE rowid = ?', tried);
      return c.send(...answer);
    }
    db.run('DELETE FROM login_failures WHERE ts < ?', Date.now() - WINDOW);
    await slow;
    return c.send(status, wrong());
  };

  /** The password, then the code when one is asked. A code is only looked at, counted and spent once the password is right. */
  const knows = (body) => session.checkPassword(body.password) && (!factor.on() || factor.check(body.code));
  /**
   * One answer for both, or it would tell that a password is right. It does not say either when codes are refused after too many wrong
   * ones: only the right password leads there. `field` tells a page opened before that a code is asked now.
   */
  const notKnown = () => {
    const { on, readable } = factor.state();
    return on ? { error: readable ? W.factor.wrong : W.factor.unreadable, field: 'code' } : { error: W.wrongPassword };
  };
  const login = proof(401, (body, { req }) => knows(body) && [200, { ok: true }, { 'Set-Cookie': session.cookie(req) }], notKnown);

  /** In Settings the password is typed again each time: with a stolen session, nobody can set a second factor or take it away. */
  const withPassword = (handle) => admin((c) => (session.password ? handle(c) : c.send(404, { error: 'ADMIN_PASSWORD is not set' })));
  const settings = (prove, wrong) => withPassword(proof(403, prove, wrong)); // 403: for the page, a 401 is the end of the session

  return [
    route('POST', '/api/login', ownPages((c) => (session.password ? login(c) : c.send(500, { error: 'ADMIN_PASSWORD and SESSION_SECRET are not set' })))),
    route('GET', '/api/second-factor', withPassword(({ send }) => send(200, factor.state()))),
    // Turn it on: the password gives a key, and the first code made with it turns it on. Until then nothing changes at the login.
    route('POST', '/api/second-factor/start', settings(
      (body) => (factor.on() ? [409, { error: W.factor.isOn }] : session.checkPassword(body.password) && [200, { key: factor.start() }]),
      () => ({ error: W.wrongPassword }),
    )),
    route('POST', '/api/second-factor/on', settings((body, { req }) => {
      if (factor.on()) return [409, { error: W.factor.isOn }];
      if (!factor.isStarted()) return [409, { error: W.factor.startAgain }];
      const codes = session.checkPassword(body.password) && factor.confirm(body.code);
      return codes && [200, { codes }, { 'Set-Cookie': session.renew(req) }];
    }, () => ({ error: W.factor.wrongFirst }))),
    route('POST', '/api/second-factor/off', settings((body, { req }) => {
      if (!factor.on()) return [409, { error: W.factor.isOff }];
      if (!knows(body)) return null;
      factor.turnOff();
      return [200, { ok: true }, { 'Set-Cookie': session.renew(req) }];
    }, notKnown)),
    route('GET', '/api/login/github', ({ req, send }) => {
      if (!session.github) return send(404, { error: 'GitHub sign-in is not set' });
      const { url, cookie } = github.leave(secure(req));
      return send(302, null, { Location: url, 'Set-Cookie': cookie, 'Cache-Control': 'no-store' });
    }),
    // GitHub sends the browser back here. The page reads ?login= to say what went wrong.
    route('GET', '/api/login/github/callback', async ({ req, query, send }) => {
      const back = (answer, ...cookies) => send(302, null, { Location: answer ? `/?login=${answer}` : '/', 'Set-Cookie': [github.forget, ...cookies], 'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer' });
      if (!session.github) return send(404, { error: 'GitHub sign-in is not set' });
      const verifier = github.verifier(req, query.state);
      if (!verifier || !query.code || limited(`github:${req.network}`, 20, 600_000)) return back('failed');
      try {
        const account = await github.account(query.code, verifier);
        if (github.allows(account)) return back('', session.cookie(req, account));
        console.warn(`[auth] GitHub account refused: ${account.login} (${account.id})`);
        return back('refused');
      } catch (e) {
        console.error('[auth] GitHub sign-in failed:', e.message);
        return back('failed');
      }
    }),
    route('POST', '/api/logout', ownPages(({ req, send }) => {
      session.end(req);
      return send(200, { ok: true }, { 'Set-Cookie': session.clearCookie });
    })),
    route('POST', '/api/logout/everywhere', admin(({ send }) => {
      session.endAll();
      return send(200, { ok: true }, { 'Set-Cookie': session.clearCookie });
    })),
    // deploys: whether this server has deployments to show. login: the ways in, for the login screen,
    // with `code` when the password asks for one.
    route('*', '/api/me', ({ req, send }) => {
      const loggedIn = session.loggedIn(req);
      return send(200, { loggedIn, deploys: loggedIn && deploys.enabled(), login: { github: session.github, password: session.password, ...(session.password && factor.on() && { code: true }) } });
    }),
  ];
};
