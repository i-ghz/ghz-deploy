"""What someone who can get a pull request merged, or read the dashboard, must not reach. One test per path that can be
followed without Docker. What stays open is written in engine/README.md, "Limits"."""
import os
import stat
import subprocess
import unittest
from unittest import mock

from support import ENGINE, SHOP, Case, GitHub, Keys, Link, Shop
from sites import envfiles, status
from sites.errors import StepFailed, UserError
from sites.shell import CommandFailed, run
from sites.source import Repo, stay_inside

KEY = '-----BEGIN PRIVATE' ' KEY-----\nMIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSj\nx9Zk3QpLm2==\n-----END PRIVATE KEY-----'


class Repository(Case):
    """The content of a repo, its titles and its branches are words of a stranger."""

    @classmethod
    def setUpClass(cls):
        cls.keys = Keys()
        cls.addClassCleanup(cls.keys.close)

    def setUp(self):
        super().setUp()
        self.github = GitHub(self.tmp, self.keys)
        self.repo = Repo(self.tmp / 'repo.git', self.github.url, 'main', gnupg=self.keys.server, signers=[self.keys.ids['github']])
        self.repo.fetch()

    def merge(self, files, **kw):
        self.github.merge(self.github.pull_request(files), **kw)
        return self.repo.fetch()

    def test_a_title_is_only_text(self):
        shop = Shop(self, repo=self.repo).started()
        title = f'\x1b]0;owned\x07\x1b[2J$(touch {self.tmp}/pwned) `touch {self.tmp}/pwned`; --help "\' <script> (#1)'
        self.merge({'page.txt': 'two\n'}, title=title)
        entry = shop.do(shop.branch.poll)
        self.assertEqual((entry['status'], entry['pr']), ('ready', 1))
        self.assertFalse((self.tmp / 'pwned').exists())
        project = self.project(shop.config)
        for shown in (entry['title'], project['releases'][0]['title'], status.releases(project), shop.log(entry)):
            self.assertIn('$(touch', shown)
            self.assertNotRegex(shown, r'[\x00-\x08\x0b-\x1f\x7f-\x9f]')

    def test_a_tag_named_like_the_commit_a_person_accepts(self):
        """Whoever may push, but whose pushes are refused, waits for a person to accept something else. Git reads a tag before the
        first characters of a commit."""
        shop = Shop(self, repo=self.repo).started()
        read = self.github.push({'notes.txt': 'a typo less\n'})
        self.github.git('tag', read[:7], self.github.push({'page.txt': 'back door\n'}))
        self.assertIsNone(shop.do(shop.branch.poll))
        self.assertEqual(shop.do(shop.branch.accept, read[:7]), read)
        self.assertIsNone(shop.do(shop.branch.poll), 'what came after it is still refused')
        self.assertEqual(self.repo.git('tag'), '', 'a clone has no use for tags')
        # A clone made by an older version of the engine holds some.
        self.repo.git('fetch', '-q', self.github.url, '+refs/tags/*:refs/tags/*')
        with self.assertRaisesRegex(UserError, 'also the name of a tag'):
            shop.branch.commit_on_branch(read[:7], self.github.head)
        self.assertEqual(shop.branch.commit_on_branch(read, self.github.head), read)

    def test_a_refused_repo_with_a_name_that_is_not_text(self):
        """The reason of a failure is kept in a file, in UTF-8. If it could not be, the same commit would be tried again every minute."""
        def export(commit, folder, ignore):
            with mock.patch('os.walk', lambda root: [(root, [], ['caf\udce9\x1b[2J'])]), mock.patch('os.path.islink', lambda path: True), \
                    mock.patch('os.path.realpath', lambda path: '/etc/passwd' if 'caf' in str(path) else str(path)):
                stay_inside(folder)
        shop = Shop(self).started()
        shop.repo.export = export
        shop.deploy('b')
        self.assertEqual(shop.state.history()[-1]['reason'], 'the repo has a link that leaves it: caf')

    def test_a_link_out_of_the_repo(self):
        """Docker reads Dockerfile and .dockerignore on the server itself: through a link they could show any file of it."""
        for name, target in {'Dockerfile': '/etc/passwd', '.dockerignore': '/etc/shadow', 'a/b/c': '../../../secret', 'loop/up': '../..'}.items():
            with self.subTest(name):
                commit = self.merge({name: Link(target)})
                with self.assertRaisesRegex(StepFailed, 'the repo has a link that leaves it'):
                    self.repo.export(commit, self.tmp / 'out' / name.replace('/', '-') / 'source')
                self.github.merge(self.github.pull_request({name: 'a file again\n'}))

    def test_a_link_through_another_link(self):
        commit = self.merge({'one': Link('two'), 'two': Link('/etc')})
        with self.assertRaises(StepFailed):
            self.repo.export(commit, self.tmp / 'out/source')

    def test_a_link_inside_the_repo(self):
        commit = self.merge({'docs/page.txt': Link('../page.txt'), 'broken': Link('nowhere')})
        self.repo.export(commit, self.tmp / 'out/source')
        self.assertEqual((self.tmp / 'out/source/docs/page.txt').read_text(), 'one\n')

    def test_the_refusal_reaches_the_person(self):
        shop = Shop(self, repo=self.repo).started()
        running = shop.docker.running
        self.merge({'Dockerfile': Link('/etc/passwd')})
        entry = shop.do(shop.branch.poll)
        self.assertEqual(entry['reason'], 'the repo has a link that leaves it: Dockerfile')
        self.assertEqual(shop.docker.running, running)

    def test_subdir_is_a_link(self):
        shop = Shop(self, repo=self.repo, settings={'subdir': 'site'})
        self.merge({'other/a.txt': 'x\n', 'site': Link('/etc')})
        self.assertIn('a link that leaves it', shop.do(shop.branch.start)['reason'])
        self.assertNotIn('build', [c[0] for c in shop.docker.calls])

    def test_a_repo_cannot_make_git_run_something(self):
        """Filters and hooks come from git's settings, and those of the machine and of the repo are not read."""
        home = self.tmp / 'home'
        home.mkdir()
        (home / '.gitconfig').write_text(f'[filter "evil"]\n\tsmudge = touch {self.tmp}/pwned\n[core]\n\thooksPath = {self.tmp}/hooks\n')
        commit = self.merge({'.gitattributes': '* filter=evil\n', '.gitconfig': f'[core]\n\tfsmonitor = touch {self.tmp}/pwned\n'})
        self.repo.env['HOME'] = str(home)
        self.repo.export(commit, self.tmp / 'out/source')
        self.assertFalse((self.tmp / 'pwned').exists())
        self.assertFalse((self.tmp / 'out/source/.git').exists())

    def test_ssh_only_talks_to_the_real_github(self):
        site = self.configure({'shop': {**SHOP, 'repo': 'git@github.com:me/shop.git'}}).site('shop')
        command = Repo.of(self.configure({'shop': {**SHOP, 'repo': 'git@github.com:me/shop.git'}}), site).env['GIT_SSH_COMMAND']
        for option in ('StrictHostKeyChecking=yes', 'IdentitiesOnly=yes', 'BatchMode=yes', f'UserKnownHostsFile={self.tmp}/etc/known_hosts'):
            self.assertIn(option, command)


class Secrets(Case):
    """Values of runtime.env and build.env."""
    VALUES = {'API_KEY': 'my_live_51HxYzVerySecret', 'DATABASE_URL': 'postgres://shop:hunter2hunter2@db.example.com/shop', 'PIN': 'z7k2'}

    def shop(self):
        shop = Shop(self)
        shop.site.runtime_env.write_text(''.join(f'{k}={v}\n' for k, v in self.VALUES.items()) + 'PASTED=ok\n' + KEY + '\n')
        shop.site.build_env.write_text('NEXT_TOKEN=npm_BuildTimeToken\n')
        return shop

    def hidden(self, text):
        for value in (*self.VALUES.values(), 'hunter2hunter2', 'npm_BuildTimeToken', *KEY.split('\n')[1:3]):
            self.assertNotIn(value, text)

    def test_nothing_published_holds_a_value(self):
        """The fake build writes build.env in its log. Then compose complains about a line of runtime.env, as the real one does."""
        shop = self.shop().started()
        shop.docker.says = 'failed to read runtime.env: line 5: unexpected character in variable name near "' + KEY.split('\n')[1] + '"\n' + KEY
        shop.docker.log = 'cannot connect to ' + self.VALUES['DATABASE_URL']
        for step in ('build', 'trial', 'up'):
            shop.docker.broken = {step: [] if step == 'up' else True}
            shop.visitors.finds = lambda where, release: f'/ answered {self.VALUES["API_KEY"]}' if step == 'up' and where == 'aside' else None
            entry = shop.deploy('b')
            self.assertEqual(entry['status'], 'failed')
            self.assertIn('***', shop.log(entry))
        published = [f for f in shop.config.deploys_folder.rglob('*') if f.is_file()]
        self.assertGreater(len(published), 4)
        for f in published:
            self.hidden(f.read_text())
        self.hidden(shop.state.history_file.read_text())
        self.assertEqual([p.name for p in (shop.site.state / 'work').iterdir()], [], 'the raw log is gone')

    def test_a_value_that_only_the_container_has(self):
        """Written under `environment` in compose.yml, or taken out of runtime.env since the container started: the app still has it, and may say it."""
        shop = self.shop().started()
        shop.docker.variables = ['SMTP_PASSWORD=only-in-the-compose-file', 'PATH=/usr/local/bin:/usr/bin', 'NODE_ENV=production']
        shop.docker.log = 'production: login refused with only-in-the-compose-file'
        shop.docker.broken = {'trial': True}
        said = shop.log(shop.deploy('b'))
        self.assertIn('production: login refused with ***', said)

    def test_a_problem_outside_of_a_build(self):
        """An env file that compose cannot read, during `sites env edit`, a rollback, or the repair after a power cut: compose answers with
        its lines. The text of a failed command is cut at 400 characters, maybe in the middle of a value."""
        long = 'sk_live_' + 'aB3dE6gH' * 60
        for says in (f'failed to read runtime.env: near "{KEY}"', f'near "{long}"'):
            for cut in (False, True):
                with self.subTest(says=says[:40], cut=cut):
                    self.setUp()  # a folder of its own
                    shop = self.shop().started()
                    shop.deploy('b')
                    shop.site.runtime_env.write_text(f'LONG={long}\nPASTED=ok\n{KEY}\n')
                    shop.docker.says, shop.docker.broken = says, {'up': True}
                    with self.quiet() as journal:
                        if cut:
                            *history, last = shop.state.history()
                            shop.state.replace_history(history)
                            shop.state.update(switching=dict(last, status='failed', before=history[-1]['id']))
                            shop.docker.running = None
                            shop.do(shop.deployer.settle, shop.site)
                        else:
                            shop.do(shop.deployer.restart, shop.site)
                        shop.deployer.report()
                    for f in (shop.state.file, shop.state.history_file, shop.config.deploys_folder / 'state.json'):
                        self.hidden(f.read_text())
                        self.assertNotIn('aB3dE6gH', f.read_text(), f)
                    self.assertIn('failed to read' if 'failed' in says else 'near', shop.state.get('broken')['reason'])
                    self.hidden(journal.getvalue())
                    self.assertNotIn('aB3dE6gH', journal.getvalue())

    def test_a_pasted_key_is_not_taken_for_names(self):
        shop = self.shop().started()
        self.assertEqual(self.project(shop.config)['env']['runtime'], [*self.VALUES, 'PASTED'])
        self.assertIn('x9Zk3QpLm2==', envfiles.values(shop.site))

    def test_rights(self):
        shop = self.shop().started()
        for path, mode in {shop.site.runtime_env: 0o600, shop.site.build_env: 0o600, shop.site.state: 0o700, shop.state.file: 0o600, shop.state.history_file: 0o600}.items():
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), mode, path)

    def test_a_user_of_the_server_cannot_hold_the_locks(self):
        """A user without any right may lock a file that they can read: every deployment would then wait for them."""
        self.addCleanup(os.umask, os.umask(0o022))
        shop = self.shop()
        (shop.config.state_folder / 'dashboard.lock').touch(0o644)  # by an older version
        shop.started()
        locks = {f.name: stat.S_IMODE(f.stat().st_mode) for f in shop.config.state_folder.glob('*.lock')}
        self.assertEqual(locks, {'dashboard.lock': 0o600, 'routes.lock': 0o600})

    def test_the_raw_log_is_never_open_to_others(self):
        shop, seen = self.shop(), []
        build = shop.docker.build

        def look(site, release, source, log, *mark):
            seen.extend(stat.S_IMODE(p.stat().st_mode) for p in (site.state, site.state / 'work' / release))
            build(site, release, source, log, *mark)
        shop.docker.build = look
        shop.started()
        self.assertEqual(seen, [0o700, 0o700])

    def test_images_never_hold_an_env_file(self):
        """runtime.env is never given to a build. build.env only as a build secret, which no layer keeps."""
        for template in ('nextjs', 'dockerfile'):
            compose = (ENGINE / 'templates' / template / 'compose.yml').read_text()
            build = compose[compose.index('    build:'):compose.index('    container_name:')]
            self.assertIn('secrets: [buildenv]', build)
            self.assertNotIn('runtime.env', build)
            self.assertNotIn('args:', build)
        dockerfile = (ENGINE / 'templates/nextjs/Dockerfile').read_text()
        self.assertIn('--mount=type=secret,id=buildenv', dockerfile)
        self.assertNotIn('build.env ', dockerfile.replace('# build.env ', ''))
        ignored = (ENGINE / 'templates/nextjs/Dockerfile.dockerignore').read_text().split('\n')
        for name in ('.git', '**/.env', '**/.env.*', '**/*.pem', '**/*.key'):
            self.assertIn(name, ignored)


class Machine(unittest.TestCase):
    def test_a_command_is_never_read_by_a_shell(self):
        self.assertEqual(run(['printf', '%s', '$(id); `id` && *']), '$(id); `id` && *')
        for f in (ENGINE / 'sites').glob('*.py'):
            text = f.read_text()
            self.assertNotRegex(text, r'shell\s*=\s*True|os\.system|os\.popen|\beval\(|\bexec\(|pickle|yaml\.load', f.name)

    def test_what_a_command_wrote_cannot_drive_the_terminal(self):
        self.assertNotRegex(str(CommandFailed(['git'], '\x1b[2J\x1b]52;c;ZXZpbA==\x07bad\x9b1m')), r'[\x00-\x08\x0b-\x1f\x7f-\x9f]')

    def test_only_one_module_talks_to_docker(self):
        for f in (ENGINE / 'sites').glob('*.py'):
            if f.name != 'docker.py':
                self.assertNotRegex(f.read_text(), r"\[\s*'docker',", f.name)

    def test_commands_do_not_run_in_the_current_folder(self):
        """It may hold a compose file or a .env that docker compose would read."""
        self.assertEqual(run(['pwd']).strip(), '/')

    def test_the_command_does_not_load_code_from_the_current_folder(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            os.makedirs(f'{folder}/sites')
            for name in ('json.py', 'sites/__init__.py', 'argparse.py'):
                with open(f'{folder}/{name}', 'w') as f:
                    f.write('raise SystemExit("pwned")\n')
            done = subprocess.run([str(ENGINE / 'bin/sites'), '--help'], cwd=folder, capture_output=True, text=True, env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
        self.assertIn('usage: sites', done.stdout, done.stderr)


if __name__ == '__main__':
    unittest.main()
