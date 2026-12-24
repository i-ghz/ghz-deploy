// "Continue with GitHub": GitHub says who is at the door, GITHUB_USERS says who may come in. GitHub's web flow, with
// a state and PKCE. No permission is asked, so the token only reads the public profile. It is used once, never stored.
import { createHash, randomBytes } from 'node:crypto';
import { cookiesOf, same } from './auth.mjs';

const TRIP = 'ghza_github'; // the cookie of one trip to GitHub and back
const PATH = '/api/login/github';
const random = () => randomBytes(32).toString('base64url');

export function github({ clientId = '', clientSecret = '', users = '', web = 'https://github.com', api = 'https://api.github.com' } = {}) {
  const allowed = new Set(String(users).toLowerCase().split(/[\s,]+/).filter(Boolean));
  const settings = { GITHUB_CLIENT_ID: clientId, GITHUB_CLIENT_SECRET: clientSecret, GITHUB_USERS: allowed.size };
  const missing = Object.keys(settings).filter((name) => !settings[name]);
  const enabled = !missing.length;

  /** Digits are an account number, anything else a user name: an account named "42" is not the account number 42. */
  const allows = ({ id, login }) => {
    const name = String(login).toLowerCase();
    return enabled && (allowed.has(String(id)) || (!/^\d+$/.test(name) && allowed.has(name)));
  };

  async function ask(url, options) {
    const res = await fetch(url, { ...options, redirect: 'error', signal: AbortSignal.timeout(8000) });
    if (!res.ok) throw new Error(`${new URL(url).pathname} answered ${res.status}`);
    return res.json();
  }

  return {
    enabled,
    /** The settings still to give, when some are there and others not. */
    missing: enabled || missing.length === 3 ? [] : missing,
    allows,

    /** Where to send the browser, and the cookie that recognizes it when it comes back. */
    leave(secure) {
      const state = random(), verifier = random();
      const query = new URLSearchParams({
        client_id: clientId, state, allow_signup: 'false',
        code_challenge: createHash('sha256').update(verifier).digest('base64url'), code_challenge_method: 'S256',
      }); // no redirect_uri: GitHub then uses the one address registered with the app, whatever Host this request had
      return { url: `${web}/login/oauth/authorize?${query}`, cookie: `${TRIP}=${state}.${verifier}; Path=${PATH}; HttpOnly; SameSite=Lax; Max-Age=600${secure}` };
    },
    forget: `${TRIP}=; Path=${PATH}; HttpOnly; SameSite=Lax; Max-Age=0`,

    /** Did this browser start this trip? Then its secret half, else null. */
    verifier(req, state) {
      const trip = cookiesOf(req, TRIP).map((c) => /^([\w-]{43})\.([\w-]{43})$/.exec(c)).find((m) => m && same(m[1], state ?? ''));
      return trip?.[2] ?? null;
    },

    /** The account behind the code GitHub gave: { id, login }. */
    async account(code, verifier) {
      const body = new URLSearchParams({ client_id: clientId, client_secret: clientSecret, code, code_verifier: verifier });
      const { access_token: token, error } = await ask(`${web}/login/oauth/access_token`, { method: 'POST', headers: { accept: 'application/json' }, body });
      if (!token) throw new Error(`no token: ${String(error).slice(0, 60)}`);
      const { id, login } = await ask(`${api}/user`, { headers: { authorization: `Bearer ${token}`, accept: 'application/vnd.github+json', 'user-agent': 'dashboard-login' } });
      if (!Number.isSafeInteger(id) || !/^[\w-]+$/.test(login)) throw new Error('the profile has no usable id and login');
      return { id, login };
    },
  };
}
