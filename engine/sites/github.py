"""The GitHub App: one connection to GitHub for every repo, instead of one deploy key per repo.

The app belongs to the person: registered on their account, allowed to read the content of the repos they choose, nothing else. This
server holds its private key, and only this file uses it: the key signs a question, GitHub answers with a token that reads
these repos for one hour, and git gets that token through its environment. It is never in a command line, an address, a file or a log.

When GitHub does not answer, CommandFailed goes up like for git: nothing is decided, the next minute tries again.
"""
import base64
import http.client
import json
import os
import re
import time
import urllib.error
import urllib.request

from .errors import UserError
from .shell import CommandFailed, run
from .store import read_json, write_json, write_text

API = 'https://api.github.com'
KEY = 'github-app.pem'  # next to config.json
ID = re.compile(r'[0-9]{1,20}|Iv[A-Za-z0-9.]{8,60}', re.A)  # the App ID, or the Client ID
READ = {'contents': 'read', 'metadata': 'read'}  # asked again for each token: an app that may write never does it from here
KEPT = 50 * 60  # seconds. GitHub ends a token after one hour


class Refused(CommandFailed):
    """GitHub answered, and said no."""

    def __init__(self, path, status, said):
        super().__init__(['GitHub', path], f'answered {status}: {said}')
        self.status = status


class Stay(urllib.request.HTTPRedirectHandler):
    """A redirect is never followed: the token would go with it."""

    def redirect_request(self, *args):
        return None


opener = urllib.request.build_opener(Stay)


def ask(path, secret, body=None):
    """One question to GitHub's API. With a body it is a POST."""
    question = urllib.request.Request(API + path, data=None if body is None else json.dumps(body).encode(), headers={
        'Accept': 'application/vnd.github+json', 'Authorization': f'Bearer {secret}', 'User-Agent': 'sites', 'X-GitHub-Api-Version': '2026-03-10'})
    try:
        with opener.open(question, timeout=20) as answer:
            return json.load(answer)
    except urllib.error.HTTPError as e:
        try:
            said = str(json.loads(e.read(10_000))['message'])
        except (ValueError, KeyError, TypeError, OSError, http.client.HTTPException):
            said = e.reason
        raise Refused(path, e.code, said) from None
    except (OSError, ValueError, http.client.HTTPException) as e:
        raise CommandFailed(['GitHub', path], f'no answer: {e}') from None


def text64(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode()


class App:
    def __init__(self, id, key):
        self.id, self.key, self.tokens = id, key, {}

    def _signed(self):
        """The proof that this server holds the key, good for a few minutes (a JSON Web Token). Python alone cannot sign with RSA."""
        now = int(time.time())
        parts = {'alg': 'RS256', 'typ': 'JWT'}, {'iat': now - 60, 'exp': now + 540, 'iss': self.id}
        text = '.'.join(text64(json.dumps(p).encode()) for p in parts)
        said = run(['openssl', 'dgst', '-sha256', '-hex', '-passin', 'pass:', '-sign', str(self.key)], stdin=text, timeout=20)
        return f'{text}.{text64(bytes.fromhex(said.rsplit("=", 1)[-1].strip()))}'

    def about(self):
        """What GitHub says of the app: its name, its page, what it may do."""
        return ask('/app', self._signed())

    def installations(self):
        """[(account, number)]: where the app is installed."""
        found = ask('/app/installations?per_page=100', self._signed())
        return [(i['account']['login'], int(i['id'])) for i in found if (i.get('account') or {}).get('login')]

    def token(self, account):
        """What reads the repos of this account, or None when the app is not installed there. Asked once per command: the
        timer looks at every site with the same one."""
        account = account.lower()
        token, until = self.tokens.get(account, (None, 0))
        if time.monotonic() >= until:
            number = next((n for login, n in self.installations() if login.lower() == account), None)
            token = number and ask(f'/app/installations/{number}/access_tokens', self._signed(), {'permissions': READ})['token']
            self.tokens[account] = token, time.monotonic() + KEPT
        return token

    def git_env(self, repo_name):
        """What git needs to read this repo, for github.com only. Nothing for an account without the app: a public repo needs no token."""
        token = self.token(repo_name.split('/')[0])
        if not token:
            return {}
        return {'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'http.https://github.com/.extraHeader',
                'GIT_CONFIG_VALUE_0': f'Authorization: Basic {base64.b64encode(f"x-access-token:{token}".encode()).decode()}'}

    def reads(self, repo_name):
        """Was the app allowed on this repo?"""
        try:
            ask(f'/repos/{repo_name}/installation', self._signed())
            return True
        except Refused as e:
            if e.status == 404:
                return False
            raise

    def repos(self):
        """The names of every repo the app may read."""
        return [r['name'] for r in self.listed()]

    def listed(self):
        """Every repo the app may read: {name, branch, private}. `branch` is the main one. What GitHub does not say is None."""
        out = []
        for account, _ in self.installations():
            page = 1
            while page:
                found = ask(f'/installation/repositories?per_page=100&page={page}', self.token(account))['repositories']
                out += [{'name': r['full_name'], 'branch': r.get('default_branch'), 'private': r.get('private')} for r in found]
                page = page + 1 if len(found) == 100 else 0
        return sorted(out, key=lambda r: r['name'].lower())


def connect(config, id, key):
    """Keeps the app in the config and its key next to it, once GitHub has recognised them. Returns (app, what GitHub says of it).
    With a wrong id or key nothing changes, so an app that works is not lost."""
    if not ID.fullmatch(id):
        raise UserError(f'{id!r} is not the id of an app: it is the number after "App ID" on its page')
    if 'PRIVATE KEY-----' not in key:
        raise UserError('that is not a private key: give the .pem file GitHub made with "Generate a private key"')
    place = config.folder / KEY
    aside = place.with_name(f'{KEY}.new')
    write_text(aside, key)
    try:
        about = App(id, aside).about()
        os.replace(aside, place)
    except Refused as e:
        if e.status in (401, 404):
            raise UserError(f'GitHub does not know this id with this key ({e.output}). Nothing was changed') from None
        raise
    finally:
        aside.unlink(missing_ok=True)
    data = read_json(config.file, config.data)  # as it is now: GitHub took its time, and what a person saved meanwhile must stay
    write_json(config.file, {**data, 'github': {**data.get('github', {}), 'app': id}})
    return App(id, place), about
