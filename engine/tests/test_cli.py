"""The `sites` command, as a person types it."""
import json
import os
import subprocess
import unittest
from unittest import mock

from support import ENGINE, SHOP, Case, Shop, commits
from sites import cli, newsite
from sites.shell import CommandFailed


class Command(Case):
    def setUp(self):
        super().setUp()
        self.use(Shop(self, letters='ab'))
        for target, value in (('sites.cli.Branch', lambda config, deployer, site: self.shop.branch), ('sites.branch.refusal', lambda *args: None),
                              ('sites.check.internet', lambda: self.internet)):
            patch = mock.patch(target, value)
            patch.start()
            self.addCleanup(patch.stop)
        # systemctl is only asked whether the timers run.
        self.timers = 0
        real = subprocess.run
        patch = mock.patch.object(cli.subprocess, 'run', lambda args, **kw: mock.Mock(returncode=self.timers) if args[0] == 'systemctl' else real(args, **kw))
        patch.start()
        self.addCleanup(patch.stop)

    def use(self, shop):
        self.shop = shop
        self.tools = cli.Tools(shop.config, shop.docker)
        self.tools.deployer = shop.deployer

    def run_it(self, *args, code=0):
        with self.quiet() as out:
            self.assertEqual(cli.main(args, self.tools), code, out.getvalue())
        return out.getvalue()

    def test_a_day(self):
        self.assertIn('not started', self.run_it('status'))
        self.assertIn('Merged pull requests are now deployed by themselves', self.run_it('start', 'shop'))
        self.assertIn('Nothing to report', self.run_it())
        self.assertIn('Building. The site stays online', self.run_it('redeploy', 'shop'))
        self.assertIn('is back in service', self.run_it('rollback', 'shop'))
        lines = self.run_it('deploys', 'shop').splitlines()
        self.assertEqual(len(lines), 3)
        self.assertIn('restored', lines[0])
        self.assertIn('<- in service', lines[0])
        self.assertIn('== build', self.run_it('build', 'shop'))
        first = self.shop.state.history()[0]['id']
        self.assertIn(f'--- {first}', self.run_it('build', 'shop', first))
        self.assertIn('route and network are in place', self.run_it('connect'))
        self.run_it('poll')
        self.run_it('report')

    def test_status_as_json_is_the_contract(self):
        self.run_it('start', 'shop')
        from support import contract_errors
        self.assertEqual(contract_errors(json.loads(self.run_it('status', '--json'))), [])

    def test_a_stopped_timer_is_said(self):
        self.timers = 3
        self.assertIn('sites-poll.timer is stopped', self.run_it('status'))

    def test_failures_have_an_exit_code(self):
        self.shop.docker.broken = {'build': True}
        self.assertIn('Why: sites build shop', self.run_it('start', 'shop', code=1))
        self.shop.docker.broken = {}
        self.run_it('start', 'shop')
        self.assertIn('no older release', self.run_it('rollback', 'shop', code=1))

    def test_what_is_typed_is_checked(self):
        self.assertIn('no site named blog', self.run_it('logs', 'blog', code=1))
        self.assertIn('was never started', self.run_it('logs', 'shop', code=1))
        self.assertIn('was never started', self.run_it('connect', 'shop', code=1))
        self.assertIn('was never started', self.run_it('rollback', 'shop', code=1))
        self.assertIn('was never started', self.run_it('redeploy', 'shop', code=1))
        self.run_it('start', 'shop')
        self.assertIn('no log for that release', self.run_it('build', 'shop', '../../../etc/passwd', code=1))
        self.assertIn('is not a release', self.run_it('rollback', 'shop', '../x', code=1))

    def test_a_proxy_that_does_not_run(self):
        self.shop.docker.proxy_runs = False
        self.assertIn('the proxy (traefik) does not run', self.run_it('start', 'shop', code=1))
        self.assertIsNone(self.shop.docker.running)

    def test_take_over(self):
        old = self.tmp / 'opt/proxy/routes/old.yml'
        old.write_text('rule: "Host(`www.example.com`)"\n')
        self.assertIn('--take-over', self.run_it('start', 'shop', code=1))
        self.assertEqual(self.shop.docker.calls, [])
        self.run_it('start', 'shop', '--take-over')
        self.assertFalse(old.exists())

    def test_adopt(self):
        self.shop.docker.images = [self.shop.docker.running] = ['20260101T000000']
        old = self.tmp / 'opt/proxy/routes/old.yml'
        old.write_text('rule: "Host(`www.example.com`)"\n')
        said = self.run_it('adopt', 'shop', commits('b')[0][:7])
        self.assertIn('Its container was not touched', said)
        self.assertIn(f'{old}.before-sites', said)
        self.assertIn('Nothing to report', self.run_it())

    def test_nothing_touches_a_container_before_it_is_adopted(self):
        """The site is in the config, its env files are being filled, and another tool still runs it."""
        self.shop.docker.images = [self.shop.docker.running] = ['20260101T000000']
        (self.tmp / 'opt/proxy/routes/old.yml').write_text('rule: "Host(`www.example.com`)"\n')
        before = self.routes()
        with mock.patch.dict(os.environ, {'EDITOR': 'cp /dev/null'}):
            self.assertIn('Saved', self.run_it('env', 'shop', 'edit'))
        for command in (['status'], ['report'], ['poll'], ['connect'], ['check', 'shop', '--local']):
            with mock.patch('sites.check.problems_of', lambda *args: ([], {'pages': 1, 'files': 0, 'redirects': 0})):
                self.run_it(*command)
        for command in (['connect', 'shop'], ['redeploy', 'shop'], ['rollback', 'shop']):
            self.run_it(*command, code=1)
        self.assertEqual((self.shop.docker.calls, self.shop.docker.running, self.routes()), ([], '20260101T000000', before))

    def test_the_proxy_finds_the_sites_again(self):
        """Its container was made again: the timer puts it back in their networks."""
        self.run_it('start', 'shop')
        self.shop.docker.calls.clear()
        self.run_it('report')
        self.assertEqual(self.shop.docker.calls, [('join', 'shop')])
        self.shop.docker.calls.clear()
        self.shop.docker.networks = {self.shop.site.network}
        self.run_it('report')
        self.assertEqual(self.shop.docker.calls, [], 'it is in: nothing more is asked')

    def test_the_proxy_is_looked_at_once_for_all_the_sites(self):
        """Each question to Docker is a process, and this runs every minute."""
        config = self.configure({name: {**SHOP, 'domain': f'{name}.example.com', 'aliases': []} for name in ('aaa', 'bbb', 'ccc')})
        tools, asked = cli.Tools(config), []
        networks = {config.sites['aaa'].network: {}, config.sites['bbb'].network: {}}

        def docker(args, **kw):
            asked.append(' '.join(args[1:]))
            return json.dumps([{'State': {'Running': True}, 'Config': {'Image': 'x:1'}, 'Image': 'x', 'NetworkSettings': {'Networks': networks}}])
        with mock.patch('sites.docker.run', docker), mock.patch('sites.cli.managed', lambda site: True), mock.patch('sites.dashboard.write'):
            self.assertEqual(cli.main(['report'], tools), 0)
        proxy, left = config.proxy_container, config.sites['ccc'].network
        self.assertEqual(asked, [f'container inspect {proxy}', f'network inspect {left}', f'container inspect {proxy}', f'network connect {left} {proxy}'])

    def test_one_site_with_a_problem_does_not_stop_the_others(self):
        self.use(Shop(self))
        config = self.configure({'aaa': {**SHOP, 'domain': 'a.example.com', 'aliases': []}, 'shop': SHOP})
        polled = []

        class Branch:
            def __init__(self, config, deployer, site):
                self.site = site

            def poll(self):
                polled.append(self.site.name)
                if self.site.name == 'aaa':
                    raise CommandFailed(['git', 'fetch'], 'no route to host')
        with mock.patch('sites.cli.Branch', Branch):
            self.tools = cli.Tools(config, self.shop.docker)
            self.assertIn('no route to host', self.run_it('poll', code=1))
        self.assertEqual(polled, ['aaa', 'shop'])

    def test_env(self):
        self.shop.site.runtime_env.write_text('KEY=old-value\n')
        self.run_it('start', 'shop')
        said = self.run_it('env', 'shop')
        self.assertIn('runtime.env): KEY', said)
        self.assertNotIn('old-value', said)
        editor = self.tmp / 'editor'
        editor.write_text('#!/bin/sh\ncase "$1" in *runtime.env) echo "KEY=new-value" > "$1";; esac\n')
        editor.chmod(0o755)
        with mock.patch.dict(os.environ, {'EDITOR': str(editor)}):
            self.shop.visitors.finds = lambda where, release: None if 'old' in self.shop.docker.env else '/ answered 500'
            self.assertIn('the old ones are back', self.run_it('env', 'shop', 'edit', code=1))
            self.assertEqual(self.shop.docker.env, 'KEY=old-value\n')
            self.shop.visitors.finds = lambda where, release: None
            self.assertIn('The new values are in service', self.run_it('env', 'shop', 'edit'))
            self.assertEqual(self.shop.docker.env, 'KEY=new-value\n')
            self.assertIn('Nothing changed', self.run_it('env', 'shop', 'edit'))

    def test_new(self):
        with mock.patch.object(newsite, 'deploy_key', lambda site: 'ssh-ed25519 AAAA'):
            said = self.run_it('new', 'blog', 'git@github.com:me/blog.git', 'main', 'blog.example.com')
        for word in ('sites env blog edit', 'github.com/me/blog/settings/keys', 'ssh-ed25519 AAAA', 'sites start blog'):
            self.assertIn(word, said)

    def test_new_looks_at_the_repo(self):
        """Without a branch nor a template: GitHub says the first, the files of the repo say the second."""
        files = {'package.json': '{"devDependencies": {"vite": "7"}, "scripts": {"build": "vite build"}}', '.env.example': 'VITE_NAME=me\n'}
        with mock.patch.object(newsite, 'look', lambda config, site: files), mock.patch.object(newsite, 'main_branch', lambda repo: 'trunk'):
            said = self.run_it('new', 'blog', 'https://github.com/me/blog.git', 'blog.example.com', 'b.example.com')
            for words in ('me/blog, branch trunk: Vite: its build makes files', '(template static, port 8080)', 'and no sitemap', '1. There is no lock file', '1 named by .env.example',
                          'blog.example.com and b.example.com: in Cloudflare', 'Then: sites start blog'):
                self.assertIn(words, said)
            self.assertNotIn('settings/keys', said)
            self.assertIn('--template decides: node', self.run_it('new', 'api', 'https://github.com/me/api.git', 'main', 'api.example.com', '--template', 'node'))
            self.assertIn('which domain?', self.run_it('new', 'other', 'me/other', 'main', code=1))

    def test_new_with_an_address(self):
        for word in ('https://blog.example.com', 'http://blog.example.com/', 'blog.example.com/', 'https://blog.example.com/en'):
            with self.subTest(word):
                self.assertIn('write the domain alone, blog.example.com\n', self.run_it('new', 'blog', 'me/blog', word, code=1))
        self.assertIn('which domain?', self.run_it('new', 'blog', 'me/blog', code=1))
        self.assertIn('which domain?', self.run_it('new', 'blog', 'me/blog', 'feature/x.y', code=1))

    def test_the_domain_of_the_dashboard(self):
        """Refused before anything is written, and --take-over is neither proposed nor obeyed."""
        route = self.tmp / 'opt/proxy/routes/_dashboard.yml'
        route.write_text('rule: "Host(`www.example.com`)"\n')
        self.assertIn('the dashboard answers at www.example.com', self.run_it('new', 'blog', 'me/blog', 'www.example.com', code=1))
        for more in ((), ('--take-over',)):
            said = self.run_it('start', 'shop', *more, code=1)
            self.assertIn('the dashboard answers at www.example.com', said)
            self.assertNotIn('--take-over', said)
        self.assertTrue(route.exists())

    def test_new_over_the_files_of_another_site(self):
        folder = self.tmp / 'opt/sites/blog'
        with mock.patch.object(newsite, 'look', lambda config, site: {'index.html': ''}):
            new = 'new', 'blog', 'https://github.com/me/blog.git', 'main', 'blog.example.com'
            self.run_it(*new)
            self.assertNotIn('Its files are not', self.run_it(*new))
            (folder / 'Dockerfile').write_text('FROM something-else\n')
            self.assertIn('Its files are not those of the template html', self.run_it(*new))

    def test_new_before_the_repo_can_be_read(self):
        with mock.patch.object(newsite, 'deploy_key', lambda site: 'ssh-ed25519 AAAA'):
            said = self.run_it('new', 'blog', 'git@github.com:me/blog.git', 'blog.example.com')
        self.assertIn('it cannot be read yet (its deploy key was just made). A Next.js app is assumed', said)
        self.assertIn('1. Look at the name: me/blog is private, or it does not exist', said)
        self.assertLess(said.index('settings/keys'), said.index('Then the same command again: it looks at the repo'))

    def test_not_root(self):
        if os.geteuid() == 0:
            self.skipTest('run as root')
        done = subprocess.run([str(ENGINE / 'bin/sites')], capture_output=True, text=True, env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
        self.assertEqual((done.returncode, done.stderr), (1, 'sites: run it as root: sudo sites ...\n'))


if __name__ == '__main__':
    unittest.main()
