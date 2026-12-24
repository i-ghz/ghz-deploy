"""install-dashboard: Docker is a list of what was asked, everything else is real files in a temporary folder."""
import importlib.machinery
import importlib.util
import json
import re
import stat
import subprocess
import unittest
from unittest import mock

from support import ENGINE, Case
from sites import cli, config as settings
from sites.errors import StepFailed, UserError
from sites.shell import CommandFailed

loader = importlib.machinery.SourceFileLoader('install_dashboard', str(ENGINE / 'install-dashboard'))
script = importlib.util.module_from_spec(importlib.util.spec_from_loader('install_dashboard', loader))
loader.exec_module(script)
DOMAIN = 'deploy.example.com'
load = settings.load


class Installed(Case):
    def setUp(self):
        super().setUp()
        self.home, self.routes = self.tmp / 'dashboard', self.tmp / 'routes'
        self.routes.mkdir()
        self.asked, self.images, self.builds, self.breaks, self.refuses, self.meanwhile = [], {}, 0, 0, None, lambda: None
        docker = mock.Mock()
        docker.return_value.inspect.return_value = None
        docker.return_value.logs.return_value = 'why it stopped\x1b[2J'
        docker.return_value.connect.return_value = True
        self.docker = docker.return_value
        for target, value in ((script, dict(HOME=self.home, run=self.run_, Docker=docker, answers=lambda *args: None)), (script.os, dict(geteuid=lambda: 0, chown=lambda *args: None)),
                              (script.settings, dict(load=lambda: load(self.file)))):
            patch = mock.patch.multiple(target, **value)
            patch.start()
            self.addCleanup(patch.stop)
        self.configure('tunnel')

    def configure(self, mode, shared=True, **more):
        self.file = self.tmp / 'config.json'
        self.file.write_text(json.dumps({'proxy': {'mode': mode}, 'paths': {'routes': str(self.routes), 'state': str(self.tmp / 'state')}, **more}))
        (self.routes / '_shared.yml').write_text((ENGINE / 'proxy/tunnel/_shared.yml').read_text() if shared else 'http:\n  middlewares:\n    compress:\n      compress: {}\n')

    def run_(self, args, timeout=0):
        words = args[2:] if args[1] != 'compose' else args[6:]
        said = ' '.join([args[1] if args[1] != 'compose' else 'compose', *words])
        self.asked.append(said)
        if said.startswith('image inspect'):
            if args[-1] not in self.images:
                raise CommandFailed(args, 'No such image')
            return self.images[args[-1]]
        if args[1] == 'tag':
            self.images[args[3]] = self.images.get(args[2], args[2])
        if args[1] == 'build':
            self.builds += 1
            self.images[script.NAME] = f'image-{self.builds}'
            self.meanwhile()
        if said.startswith('compose up') and self.images[script.NAME] == self.breaks:
            raise CommandFailed(args, 'container ghz-dashboard is unhealthy')
        if self.refuses and self.refuses in said:
            raise CommandFailed(args, 'cp: write error: No space left on device')
        return ''

    def install(self, *args):
        self.asked.clear()
        with self.quiet() as said:
            script.main(list(args))
        return said.getvalue()

    def steps(self):
        """What changed something, without the images that were only looked at."""
        return [a for a in self.asked if not a.startswith('image inspect')]


class First(Installed):
    def test_everything_is_in_place(self):
        said = self.install(DOMAIN)
        env = dict(line.split('=', 1) for line in (self.home / '.env').read_text().splitlines() if '=' in line)
        self.assertEqual(env['TRUST_PROXY'], '2')
        self.assertGreaterEqual(len(env['SESSION_SECRET']), 64)
        self.assertGreaterEqual(len(env['ADMIN_PASSWORD']), 32)
        self.assertFalse(any(env[name] in said for name in ('SESSION_SECRET', 'ADMIN_PASSWORD')))
        self.assertEqual([stat.S_IMODE((self.home / name).stat().st_mode) for name in ('.env', 'data')], [0o600, 0o700])
        route = (self.routes / script.ROUTE).read_text()
        self.assertIn(f'Host(`{DOMAIN}`)', route)
        self.assertIn('[ratelimit@file, headers@file, compress@file, wait@file]', route)
        self.assertNotIn('{{', route + (self.home / 'compose.yml').read_text())
        config = load(self.file)
        self.assertEqual(config.proxy_networks, [script.NAME])
        self.assertEqual((config.backups['also'], config.backups['without']), ([str(self.home)], [f'{self.home}/data/before']))
        self.assertIn(f'https://{DOMAIN}/', said)
        self.assertIn('http://traefik:8080', said)

    def test_the_container_can_do_little(self):
        text = (ENGINE / 'dashboard/compose.yml').read_text()
        for line in ('read_only: true', 'cap_drop: [ALL]', 'no-new-privileges:true', '/deploys:ro', 'mem_limit', 'pids_limit'):
            self.assertIn(line, text)
        self.assertNotIn('ports:', text)
        self.assertNotIn('docker.sock', text)

    def test_what_is_in_front(self):
        for mode, trust in (('direct', 'proxy'), ('tunnel', '2')):
            with self.subTest(mode):
                self.home = script.HOME = self.tmp / mode
                self.configure(mode)
                with mock.patch.object(script.doctor, 'wait_for_certificates', return_value={}) as asked:
                    self.install(DOMAIN)
                self.assertIn(f'TRUST_PROXY={trust}\n', (self.home / '.env').read_text())
                self.assertEqual(asked.called, mode == 'direct')

    def test_a_server_with_its_own_proxy(self):
        self.configure('existing', shared=False)
        with self.assertRaisesRegex(UserError, 'what is in front'):
            self.install(DOMAIN)
        self.assertFalse(self.home.exists())
        said = self.install(DOMAIN, '--trust', 'cloudflare')
        self.assertIn('TRUST_PROXY=cloudflare\n', (self.home / '.env').read_text())
        self.assertIn('middlewares: [compress@file]', (self.routes / script.ROUTE).read_text())
        self.assertIn('do not define ratelimit, headers, wait', said)

    def test_refused_before_anything_changes(self):
        (self.routes / 'other.yml').write_text('rule: "Host(`taken.example.com`)"')
        (self.routes / 'more').mkdir()
        (self.routes / 'more/one.toml').write_text('rule = "Host(`deeper.example.com`)"')
        self.configure('tunnel', sites={'shop': {'repo': 'git@github.com:me/shop.git', 'domain': 'www.example.com', 'aliases': ['example.com']}}, previews={'domain': 'example.dev'})
        for domain, why in ((None, 'say where'), ('Deploy', 'not a domain'), ('example.com', 'site shop'), ('a.example.dev', 'previews'), ('taken.example.com', 'other.yml'), ('deeper.example.com', 'one.toml')):
            with self.subTest(domain), self.assertRaisesRegex(UserError, why):
                self.install(*[domain] if domain else [])
        self.docker.inspect.return_value = {'Name': '/ghz-dashboard'}
        with self.assertRaisesRegex(UserError, 'already here'):
            self.install(DOMAIN)
        self.assertFalse(self.home.exists())
        self.assertEqual(self.steps(), [])

    def test_a_config_that_changes_during_the_build(self):
        """A build lasts minutes: a site that someone adds meanwhile stays in the config, and keeps its domain."""
        def added(domain):
            sites = {'blog': {'repo': 'git@github.com:me/blog.git', 'domain': domain}}
            self.file.write_text(json.dumps({**json.loads(self.file.read_text()), 'sites': sites}))
            return sites
        self.meanwhile = lambda: added('blog.example.com')
        self.install(DOMAIN)
        data = json.loads(self.file.read_text())
        self.assertEqual((list(data.get('sites', {})), data['proxy']['networks']), (['blog'], [script.NAME]))
        (self.routes / script.ROUTE).unlink()
        self.meanwhile = lambda: added(DOMAIN)
        added('blog.example.com')
        with self.assertRaisesRegex(UserError, 'site blog'):
            self.install(DOMAIN)
        self.assertFalse((self.routes / script.ROUTE).exists())

    def test_one_that_does_not_start_leaves_nothing_running(self):
        self.breaks = 'image-1'
        with self.assertRaisesRegex(StepFailed, 'did not start. What it wrote:\nwhy it stopped$'):
            self.install(DOMAIN)
        self.assertEqual(self.steps()[-1], 'compose down')
        self.assertFalse((self.routes / script.ROUTE).exists())


class Update(Installed):
    def setUp(self):
        super().setUp()
        self.install(DOMAIN)
        (self.home / 'data/analytics.db').write_text('x')

    def test_the_database_is_copied_while_nothing_writes(self):
        files = {f: f.read_bytes() for f in (self.home / '.env', self.home / 'compose.yml', self.file)}
        self.install()
        steps = [re.split(r' (?:-|dashboard|/)', s)[0] for s in self.steps()]
        self.assertEqual(steps, ['tag ghz-dashboard ghz-dashboard:before', 'build', 'compose stop', 'compose run', 'compose up'])
        self.assertIn(script.COPY, self.steps()[3])
        self.assertEqual({f: f.read_bytes() for f in files}, files)
        self.install()
        self.assertEqual(self.steps()[-1], 'image rm image-1')  # nothing uses it any more

    def test_the_one_before_comes_back_with_its_database(self):
        self.breaks = 'image-2'
        with self.assertRaisesRegex(StepFailed, 'the one before is back'):
            self.install()
        after = self.steps()[self.steps().index('compose up -d --wait --wait-timeout 90') + 1:]
        self.assertEqual([re.split(r' (?:--rm|-d)', s)[0] for s in after], ['tag ghz-dashboard:before ghz-dashboard', 'compose down', 'image rm image-2', 'compose run', 'compose up'])
        self.assertIn(script.COPY_BACK, after[3])
        self.assertEqual(self.images[script.NAME], 'image-1')

    def test_a_copy_that_fails(self):
        """The dashboard is stopped then: the previous version must run again, with its database as it is, never with half of a copy."""
        self.refuses = '/data/before'
        with self.assertRaisesRegex(StepFailed, 'could not be copied.*the previous version runs again.*No space left'):
            self.install()
        self.assertEqual(self.images[script.NAME], 'image-1')
        self.assertEqual(self.steps()[-1], 'compose up -d --wait --wait-timeout 90')
        self.assertEqual(len([s for s in self.steps() if s.startswith('compose run')]), 1, 'nothing is copied back')

    def test_a_database_that_is_elsewhere(self):
        """compose.yml is the person's: the data may be in a volume. The previous version comes back all the same."""
        (self.home / 'data/analytics.db').unlink()
        self.docker.inspect.return_value = {'Image': 'image-1'}
        self.breaks = 'image-2'
        with self.assertRaisesRegex(StepFailed, 'the one before is back'):
            self.install()
        self.assertEqual((self.images[script.NAME], self.steps()[-1]), ('image-1', 'compose up -d --wait --wait-timeout 90'))

    def test_an_update_that_was_cut(self):
        """Ctrl+C during a long copy, then the command again: the previous version is the one that ran, not the new one that nobody tried."""
        self.docker.inspect.return_value = {'Image': 'image-1'}
        self.images[script.NAME] = 'image-2'
        self.builds, self.breaks = 2, 'image-3'
        with self.assertRaisesRegex(StepFailed, 'the one before is back'):
            self.install()
        self.assertEqual(self.images[script.NAME], 'image-1')

    def test_what_the_container_leaves_next_to_its_database(self):
        """The folder is its own: a folder named like a file of the database must not stop the updates, nor the way back."""
        data = self.home / 'data'

        def sh(line):
            return subprocess.run(['sh', '-c', line.replace('/data', str(data))], capture_output=True, text=True, timeout=30)
        (data / 'analytics.db-wal').write_text('wal')
        (data / 'analytics.db-x').mkdir()
        (data / 'before/old').mkdir(parents=True)
        done = sh(script.COPY)
        self.assertEqual((done.returncode, sorted(f.name for f in (data / 'before').iterdir())), (0, ['analytics.db', 'analytics.db-wal']), done.stderr)
        (data / 'analytics.db').write_text('changed by the new version')
        (data / 'analytics.db-shm').write_text('of the new version')
        done = sh(script.COPY_BACK)
        self.assertEqual((done.returncode, (data / 'analytics.db').read_text(), sorted(f.name for f in data.iterdir())), (0, 'x', ['analytics.db', 'analytics.db-wal', 'before']), done.stderr)

    def test_settings_that_others_could_read(self):
        (self.home / '.env').chmod(0o644)
        self.install()
        self.assertEqual(stat.S_IMODE((self.home / '.env').stat().st_mode), 0o600)

    def test_no_room_for_the_copy(self):
        with mock.patch.object(script.shutil, 'disk_usage', return_value=mock.Mock(free=1 << 20)), self.assertRaisesRegex(UserError, 'no room'):
            self.install()
        self.assertEqual(self.steps(), [])

    def test_another_address(self):
        self.install('panel.example.com')
        self.assertIn('Host(`panel.example.com`)', (self.routes / script.ROUTE).read_text())
        with self.assertRaisesRegex(UserError, 'change TRUST_PROXY'):
            self.install('--trust', '3')


class Networks(Installed):
    def test_one_site_that_cannot_be_joined(self):
        """The proxy was made again, and Docker has no address left for a new network: the sites after that one are joined all the same."""
        self.configure('tunnel', sites={name: {'repo': f'git@github.com:me/{name}.git', 'domain': f'{name}.example.com'} for name in ('blog', 'shop')})
        tools = mock.Mock(config=load(self.file))
        tools.docker.joined.return_value = set()
        tools.docker.join.side_effect = lambda site, proxy: (_ for _ in ()).throw(CommandFailed(['docker', 'network'], 'all predefined address pools have been fully subnetted')) if site.name == 'blog' else True
        with mock.patch.multiple(cli, dashboard=mock.DEFAULT, alerts=mock.DEFAULT, managed=lambda site: True), self.assertRaisesRegex(CommandFailed, 'address pools'):
            cli.cmd_report(tools, None)
        self.assertEqual([call.args[0].name for call in tools.docker.join.call_args_list], ['blog', 'shop'])

    def test_a_proxy_that_was_made_again(self):
        """The timer puts it back in the network of the dashboard, and one that is gone stops nothing."""
        self.configure('tunnel', proxy={'mode': 'tunnel', 'networks': ['gone', 'ghz-dashboard']})
        tools = mock.Mock(config=load(self.file))
        tools.docker.joined.return_value = {'edge'}
        tools.docker.connect.side_effect = [CommandFailed(['docker', 'network'], 'network gone not found'), True]
        with mock.patch.multiple(cli, dashboard=mock.DEFAULT, alerts=mock.DEFAULT), self.quiet() as said:
            cli.cmd_report(tools, None)
        self.assertEqual([call.args for call in tools.docker.connect.call_args_list], [('gone', 'traefik'), ('ghz-dashboard', 'traefik')])
        self.assertIn('network gone not found', said.getvalue())
        tools.docker.joined.return_value = {'edge', 'gone', 'ghz-dashboard'}
        with mock.patch.multiple(cli, dashboard=mock.DEFAULT, alerts=mock.DEFAULT):
            cli.cmd_report(tools, None)
        self.assertEqual(tools.docker.connect.call_count, 2, 'it is in: nothing more is asked')
        self.configure('tunnel', proxy={'networks': ['--help']})
        with self.assertRaisesRegex(UserError, 'proxy.networks'):
            load(self.file)


if __name__ == '__main__':
    unittest.main()
