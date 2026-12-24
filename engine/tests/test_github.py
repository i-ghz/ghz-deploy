"""The GitHub App: a local server plays GitHub's API and checks each signature, and git says which header it would send."""
import base64
import http.server
import io
import json
import os
import pathlib
import shutil
import stat
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

from support import SHOP, Case, Shop
from sites import cli, config as settings, github, newsite, shell, source
from sites.branch import Branch
from sites.errors import UserError
from sites.shell import CommandFailed

TOKEN = 'ghs_' + 'TheTokenNobodyMaySee'  # in two parts: `npm run check:public` looks for the real ones
HTTPS, SSH = 'https://github.com/me/shop.git', 'git@github.com:me/shop.git'


class Api(http.server.BaseHTTPRequestHandler):
    """What the engine asks of api.github.com."""

    def do_GET(self):
        self.server.asked.append((self.command, self.path))
        status, answer = self.server.breaks or self.answer()
        body = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
        self.send_response(status)
        if status == 302:
            self.send_header('Location', f'http://127.0.0.1:{self.server.server_port}/stolen')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_POST = do_GET

    def answer(self):
        secret, path = self.headers['Authorization'].removeprefix('Bearer '), self.path.split('?')[0]
        if path == '/installation/repositories':
            if secret != TOKEN:
                return 401, {'message': 'Bad credentials'}
            page, names = int(self.path.rsplit('=', 1)[1]), self.server.repos
            return 200, {'total_count': len(names), 'repositories': [{'full_name': n} for n in names[(page - 1) * 100:page * 100]]}
        if not self.server.signed(secret):
            return 401, {'message': 'A JSON web token could not be decoded'}
        if path == '/app':
            return 200, {'slug': 'my-server', 'html_url': 'https://github.com/apps/my-server', 'permissions': self.server.permissions}
        if path == '/app/installations':
            return 200, [{'id': 7, 'account': {'login': 'Me'}}, {'id': 8, 'account': None}]
        if path == '/app/installations/7/access_tokens':
            self.server.wanted = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            return 201, {'token': TOKEN, 'expires_at': '2030-01-01T00:00:00Z'}
        if path.removeprefix('/repos/').removesuffix('/installation') in self.server.repos:
            return 200, {'id': 7}
        return 404, {'message': 'Not Found'}

    def log_message(self, *args):
        pass


class WithApi(Case):
    @classmethod
    def setUpClass(cls):
        cls.folder = pathlib.Path(tempfile.mkdtemp(prefix='app-'))
        cls.addClassCleanup(shutil.rmtree, cls.folder, ignore_errors=True)
        for name in ('mine', 'other'):
            subprocess.run(['openssl', 'genrsa', '-out', str(cls.folder / name), '2048'], check=True, capture_output=True)
        subprocess.run(['openssl', 'rsa', '-in', str(cls.folder / 'mine'), '-pubout', '-out', str(cls.folder / 'public')], check=True, capture_output=True)

    def setUp(self):
        super().setUp()
        self.api = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Api)
        self.api.asked, self.api.repos, self.api.breaks, self.api.wanted = [], ['me/shop', 'me/blog'], None, None
        self.api.permissions, self.api.signed = {'contents': 'read', 'metadata': 'read'}, self.signed
        threading.Thread(target=self.api.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (self.api.shutdown(), self.api.server_close()))
        patch = mock.patch.object(github, 'API', f'http://127.0.0.1:{self.api.server_port}')
        patch.start()
        self.addCleanup(patch.stop)

    def signed(self, token):
        """Checks a JSON Web Token as GitHub does: the signature, the app, the times."""
        try:
            head, body, signature = token.split('.')
            padded = lambda t: base64.urlsafe_b64decode(t + '=' * (-len(t) % 4))  # noqa: E731
            said, now = json.loads(padded(body)), time.time()
            (self.tmp / 'signature').write_bytes(padded(signature))
        except ValueError:
            return False
        good = subprocess.run(['openssl', 'dgst', '-sha256', '-verify', str(self.folder / 'public'), '-signature', str(self.tmp / 'signature')],
                              input=f'{head}.{body}'.encode(), capture_output=True).returncode == 0
        return good and json.loads(padded(head))['alg'] == 'RS256' and said['iss'] == '123' and said['iat'] <= now < said['exp'] <= now + 600

    def app(self, key='mine'):
        return github.App('123', self.folder / key)

    def connected(self, sites=None):
        """A config with the app in it."""
        config = self.configure(sites)
        github.connect(config, '123', (self.folder / 'mine').read_text())
        return settings.load(config.file)


class Token(WithApi):
    def test_a_token_that_only_reads_asked_once(self):
        app = self.app()
        self.assertEqual([app.token('me'), app.token('ME'), app.token('me')], [TOKEN] * 3)
        self.assertEqual(self.api.wanted, {'permissions': {'contents': 'read', 'metadata': 'read'}})
        self.assertEqual(sum(method == 'POST' for method, _ in self.api.asked), 1)
        app.tokens['me'] = ('old', time.monotonic() - 1)
        self.assertEqual(app.token('me'), TOKEN)

    def test_an_account_without_the_app(self):
        """A public repo of someone else is read without a token, and ours never goes there."""
        self.assertEqual(self.app().git_env('someone/public'), {})

    def test_every_page_of_repos(self):
        self.api.repos = [f'me/site-{n:03}' for n in range(205)]
        self.assertEqual(self.app().repos(), self.api.repos)

    def test_what_is_known_of_each_repo(self):
        app, answer = self.app(), {'repositories': [{'full_name': 'me/shop', 'default_branch': 'trunk', 'private': False, 'clone_url': 'x'}, {'full_name': 'Me/blog'}]}
        app.installations, app.token = lambda: [('me', 7)], lambda account: TOKEN
        with mock.patch.object(github, 'ask', lambda path, secret: answer):
            self.assertEqual(app.listed(), [{'name': 'Me/blog', 'branch': None, 'private': None}, {'name': 'me/shop', 'branch': 'trunk', 'private': False}])

    def test_the_repos_it_was_given(self):
        self.assertEqual([self.app().reads('me/shop'), self.app().reads('me/secret')], [True, False])

    def test_github_does_not_answer(self):
        """Nothing is known then: an error goes up, never "no such repo"."""
        for breaks in ((500, b'<html>Unicorn!</html>'), (403, {'message': 'API rate limit exceeded'}), (200, b'not json'), (401, [])):
            self.api.breaks = breaks
            for asked in (lambda: self.app().token('me'), lambda: self.app().reads('me/shop'), lambda: self.app().repos()):
                with self.subTest(breaks), self.assertRaises(CommandFailed):
                    asked()
        with mock.patch.object(github, 'API', 'http://127.0.0.1:1'), self.assertRaisesRegex(CommandFailed, 'no answer'):
            self.app().token('me')

    def test_a_redirect_is_not_followed(self):
        self.api.breaks = 302, b''
        with self.assertRaisesRegex(CommandFailed, 'answered 302'):
            self.app().about()
        self.assertEqual([path for _, path in self.api.asked], ['/app'])


class Git(WithApi):
    def seen_by_git(self, address):
        """The header git sends to this address."""
        env = {**os.environ, 'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_CONFIG_SYSTEM': '/dev/null', **self.app().git_env('me/shop')}
        return subprocess.run(['git', 'config', '--get-urlmatch', 'http.extraHeader', address], capture_output=True, text=True, env=env, cwd=self.tmp).stdout.strip()

    def test_only_github_gets_the_token(self):
        kind, basic = self.seen_by_git(HTTPS).removeprefix('Authorization: ').split()
        self.assertEqual((kind, base64.b64decode(basic).decode()), ('Basic', f'x-access-token:{TOKEN}'))
        for other in ('https://gitlab.com/me/shop.git', 'http://github.com/me/shop.git', 'https://github.com.example.com/me/shop.git'):
            self.assertEqual(self.seen_by_git(other), '', other)

    def calls(self, repo_url, app=True):
        """(arguments, environment) of each git command of a fetch and of a look at a pull request."""
        config = (self.connected if app else self.configure)({'shop': {**SHOP, 'repo': repo_url}})
        seen = []

        def run(args, **kw):
            seen.append((args, kw.get('env') or {}))
            return 'f' * 40
        with mock.patch.object(source, 'run', run):
            repo = source.Repo.of(config, config.site('shop'))
            repo.fetch()
            repo.fetch_pull_request(4)
            repo.title('f' * 40)
        return seen

    def test_the_token_is_only_where_it_is_needed(self):
        for args, env in self.calls(HTTPS):
            asks_github = bool({'fetch', 'ls-remote'} & set(args))
            self.assertEqual('GIT_CONFIG_VALUE_0' in env, asks_github, args)
            self.assertNotIn(TOKEN, ' '.join(args))
            self.assertNotIn('GIT_SSH_COMMAND', env)

    def test_a_deploy_key_goes_on_as_before(self):
        for app in (True, False):
            self.api.asked.clear()
            for args, env in self.calls(SSH, app):
                self.assertNotIn('GIT_CONFIG_VALUE_0', env)
                self.assertIn('/keys/shop', env['GIT_SSH_COMMAND'])
            self.assertNotIn('POST', [method for method, _ in self.api.asked])

    def test_https_without_an_app(self):
        for _, env in self.calls(HTTPS, app=False):
            self.assertNotIn('GIT_CONFIG_VALUE_0', env)

    def test_when_github_says_no(self):
        """The site stays as it is, the reason is said, and the token is nowhere: not in the error, not in what is published."""
        shop = Shop(self).started()
        running = shop.docker.running
        github.connect(shop.config, '123', (self.folder / 'mine').read_text())
        real = shell.run

        def run(args, **kw):
            if 'fetch' in args:
                raise CommandFailed(args, "remote: Repository not found.\nfatal: repository 'https://github.com/me/shop.git/' not found")
            return real(args, **kw)
        for breaks, reason in ((None, 'does not let this server read the repo: remote: Repository not found'),
                               ((500, {'message': 'Server Error'}), 'GitHub: answered 500: Server Error'), ((401, {'message': 'Bad credentials'}), 'answered 401')):
            self.api.breaks = breaks
            config = settings.load(shop.config.file)  # each minute is a new command: it has no token yet
            branch = Branch(config, shop.deployer, config.site('shop'))
            with self.subTest(reason), mock.patch.object(source, 'run', run), self.assertRaises(CommandFailed) as failed:
                shop.do(branch.poll)
            blocked = shop.state.get('blocked')
            self.assertIn(reason, blocked['reason'])
            self.assertIsNone(shop.state.get('alert'), 'an answer that did not come is not a refusal')
            self.assertEqual(shop.docker.running, running)
            for text in (str(failed.exception), json.dumps(blocked), (config.deploys_folder / 'state.json').read_text()):
                self.assertNotIn(TOKEN, text)
                self.assertNotIn(base64.b64encode(f'x-access-token:{TOKEN}'.encode()).decode(), text)


class Connect(WithApi):
    def setUp(self):
        """No repo can be read here, and nothing goes on the network: what `sites new` reads is in test_newsite.py."""
        super().setUp()
        patch = mock.patch.object(newsite, 'run', mock.Mock(side_effect=CommandFailed(['git'], 'not in this test')))
        patch.start()
        self.addCleanup(patch.stop)
        patch = mock.patch.object(newsite, 'look', mock.Mock(side_effect=CommandFailed(['git'], 'not in this test')))
        patch.start()
        self.addCleanup(patch.stop)

    def run_it(self, config, *args, key='', code=0):
        with self.quiet() as out, mock.patch('sys.stdin', io.StringIO(key)):
            self.assertEqual(cli.main(args, cli.Tools(config, mock.Mock())), code, out.getvalue())
        return out.getvalue()

    def test_connect(self):
        config = self.configure({'shop': SHOP, 'blog': {**SHOP, 'repo': 'git@github.com:me/blog.git', 'domain': 'blog.example.com', 'aliases': []}})
        key = (self.folder / 'mine').read_text()
        said = self.run_it(config, 'github', 'connect', '123', key=key)
        self.assertIn('Connected to the app my-server', said)
        self.assertIn('reads 2 repos', said)
        self.assertRegex(said, r'me/shop   shop\n')
        self.assertIn('blog (still with its deploy key)', said)
        self.assertNotIn('may do more than read', said)
        self.assertNotIn(key.split('\n')[1], said)
        kept = config.folder / 'github-app.pem'
        self.assertEqual((kept.read_text(), stat.S_IMODE(kept.stat().st_mode), stat.S_IMODE(config.file.stat().st_mode)), (key, 0o600, 0o600))
        written = json.loads(config.file.read_text())
        self.assertEqual((written['github'], list(written['sites'])), ({'app': '123'}, ['shop', 'blog']))

    def test_what_a_person_saves_while_github_answers(self):
        config, about = self.configure({'shop': SHOP}), github.App.about

        def meanwhile(app):
            config.file.write_text(json.dumps({**json.loads(config.file.read_text()), 'server': {'name': 'renamed'}}))
            return about(app)
        with mock.patch.object(github.App, 'about', meanwhile):
            github.connect(config, '123', (self.folder / 'mine').read_text())
        written = json.loads(config.file.read_text())
        self.assertEqual((written['server']['name'], written['github'], list(written['sites'])), ('renamed', {'app': '123'}, ['shop']))

    def test_an_app_that_may_write_is_said(self):
        self.api.permissions = {'contents': 'write', 'metadata': 'read', 'issues': 'write'}
        said = self.run_it(self.configure(), 'github', 'connect', '123', key=(self.folder / 'mine').read_text())
        self.assertIn('may do more than read (contents, issues)', said)

    def test_a_wrong_app_changes_nothing(self):
        config = self.connected()
        before, kept = config.file.read_text(), (config.folder / 'github-app.pem').read_text()
        for id, key, reason in (('123', (self.folder / 'other').read_text(), 'does not know this id with this key'), ('124', kept, 'does not know this id'),
                                ('../x', kept, 'is not the id of an app'), ('123', 'ssh-ed25519 AAAA', 'that is not a private key')):
            with self.subTest(reason), self.assertRaisesRegex(UserError, reason):
                github.connect(config, id, key)
        with self.assertRaises(CommandFailed):
            github.connect(config, '123', '-----BEGIN RSA PRIVATE' ' KEY-----\nbroken\n-----END RSA PRIVATE KEY-----\n')
        self.assertEqual((config.file.read_text(), (config.folder / 'github-app.pem').read_text()), (before, kept))
        self.assertEqual([f.name for f in config.folder.iterdir() if 'pem' in f.name], ['github-app.pem'])

    def test_not_connected(self):
        self.assertIn('no GitHub App yet', self.run_it(self.configure(), 'github', code=1))
        self.assertIn('which app?', self.run_it(self.configure(), 'github', 'connect', code=1))

    def test_a_new_site_without_a_key_to_add(self):
        said = self.run_it(self.connected(), 'new', 'shop', 'me/shop', 'main', 'www.example.com')
        self.assertNotIn('settings/keys', said)
        self.assertNotIn('was not given', said)
        config = self.connected()
        said = self.run_it(config, 'new', 'other', 'me/other', 'main', 'other.example.com')
        self.assertIn('was not given me/other. Add it, unless the repo is public: https://github.com/apps/my-server/installations/new', said)
        self.assertEqual(json.loads(config.file.read_text())['sites']['other']['repo'], 'https://github.com/me/other.git')
        self.assertFalse((config.folder / 'keys').exists())

    def test_a_new_site_without_the_app(self):
        config = self.configure()
        (config.folder / 'keys').mkdir()
        for name in ('shop', 'shop.pub'):
            (config.folder / 'keys' / name).write_text('ssh-ed25519 AAAA')
        said = self.run_it(config, 'new', 'shop', 'me/shop', 'main', 'www.example.com')
        self.assertIn('github.com/me/shop/settings/keys', said)
        self.assertEqual(json.loads(config.file.read_text())['sites']['shop']['repo'], 'git@github.com:me/shop.git')

    def test_short_names(self):
        for good in ('me/shop', 'me-2/my.shop_1'):
            self.assertTrue(newsite.SHORT.fullmatch(good), good)
        for bad in ('shop', 'me/shop/x', '-x/shop', 'me/shop --upload-pack=sh', '../etc', 'https://github.com/me/shop'):
            self.assertFalse(newsite.SHORT.fullmatch(bad), bad)


if __name__ == '__main__':
    unittest.main()
