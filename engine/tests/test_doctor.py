"""`sites doctor`: each thing that can be wrong is said, with what to type, and nothing is changed."""
import errno
import json
import os
import pathlib
import socket
import ssl
import subprocess
import threading
import time
import unittest
from unittest import mock

from support import SHOP, Case
from sites import backup, check, cli, config as settings, doctor, github, proxy, store
from sites.shell import CommandFailed

HERE, ELSEWHERE = '203.0.113.7', '198.51.100.9'
SECRET = 'a-value-nobody-may-see'


class Docker:
    """What `docker inspect` says of a server where everything runs."""

    def __init__(self):
        self.down, self.stops = set(), None
        self.networks = {'edge': {}, 'site-shop': {}}

    def places(self):
        if self.stops:
            raise CommandFailed(['docker', 'info'], self.stops)
        return ['/']

    def room(self):
        return 1 << 40

    def inspect(self, name):
        return None if name in self.down else {'State': {'Running': True}, 'NetworkSettings': {'Networks': self.networks}}

    def container(self, site):
        return {'release': '20260101T000000', 'status': 'down' if site.container in self.down else 'online'}


class Doctor(Case):
    """A server where all is well, then one thing wrong at a time."""

    def setUp(self):
        super().setUp()
        self.docker, self.stopped, self.dns, self.answers = Docker(), set(), {}, {}
        self.use('direct')
        os.chmod(self.config.folder, 0o700)
        for target, value in {'active': lambda unit: unit not in self.stopped, 'resolve': lambda domain: self.dns.get(domain, {HERE}), 'public_addresses': lambda: {HERE},
                              'certificate_problem': lambda domain: None, 'memory': lambda: 1 << 33, 'TUNNEL': str(self.tmp / 'opt/tunnel')}.items():
            self.patch(doctor, target, value)
        self.patch(check.Visitor, 'get', lambda visitor, host, path, tries=4: self.answers.get(host, check.Answer(200, {}, b'')))

    def patch(self, *args):
        patch = mock.patch.object(*args)
        patch.start()
        self.addCleanup(patch.stop)

    def use(self, mode):
        self.config = self.configure({'shop': SHOP}, proxy={'mode': mode})
        self.config.file.chmod(0o600)
        self.site = self.config.site('shop')
        store.State(self.site).update(trusted='f' * 40)
        proxy.put(self.config, self.site)
        self.site.runtime_env.write_text(f'KEY={SECRET}\n')

    def tree(self):
        return {str(p): (p.lstat().st_mode, p.lstat().st_mtime_ns, p.read_bytes() if p.is_file() else None) for p in self.tmp.rglob('*')}

    def ask(self):
        """The problems, as (what, do), once it is sure that nothing was changed and that no value was said."""
        before = self.tree()
        problems, self.skipped = doctor.examine(self.docker, self.config.file)
        self.assertEqual(self.tree(), before)
        self.assertNotIn(SECRET, doctor.text(problems, self.skipped))
        return problems

    def assertSays(self, what, do):
        """One problem, this one."""
        problems = self.ask()
        self.assertEqual(len(problems), 1, problems)
        self.assertRegex(problems[0].what, what)
        self.assertIn(do, problems[0].do)

    def test_all_is_well(self):
        for mode in ('direct', 'tunnel', 'existing'):
            with self.subTest(mode):
                self.use(mode)
                self.answers = {d: check.Answer(200, {'cf-ray': 'x'}, b'') for d in ('www.example.com', 'example.com')}
                self.assertEqual((self.ask(), self.skipped), ([], []))
        self.assertIn('Nothing wrong', doctor.text([], []))

    def test_docker(self):
        """Nothing else is said of what needs it: one cause, one line."""
        self.docker.stops = 'Cannot connect to the Docker daemon'
        self.assertSays('Docker does not answer: Cannot connect', 'systemctl start docker')
        self.assertIn('they need Docker', self.skipped[0])
        self.docker.stops = 'docker is not installed'
        self.assertSays('not installed', 'install.sh')

    def test_the_proxy(self):
        self.docker.down, compose = {'traefik'}, self.tmp / 'opt/proxy/compose.yml'
        self.assertSays('no site can be reached', 'install.sh again: it did not reach its end')
        compose.write_text('')
        self.assertSays('no site can be reached', f'docker compose -p proxy -f {self.tmp}/opt/proxy/compose.yml up -d --wait')
        self.docker.down = set()
        self.answers['sites-doctor.invalid'] = check.Answer(0, {}, b'refused')
        self.assertSays('does not answer on 127.0.0.1:8080', 'docker logs')
        self.answers.clear()
        self.stopped = {'sites-firewall.service'}
        self.assertSays('may be open to the Internet', 'systemctl restart sites-firewall')
        self.use('existing')
        self.assertEqual(self.ask(), [], 'that firewall is not ours')

    def test_the_tunnel(self):
        self.use('tunnel')
        self.docker.down = {'cloudflared'}
        self.assertSays('the tunnel has no token', 'install.sh')
        env = self.tmp / 'opt/tunnel/tunnel.env'
        env.parent.mkdir()
        env.write_text(f'TUNNEL_TOKEN={SECRET}\n')
        env.chmod(0o600)
        self.assertSays('the tunnel .* does not exist', 'docker compose -p tunnel')

    def test_a_site(self):
        self.docker.down, self.answers['www.example.com'] = {'site-shop'}, check.Answer(502, {}, b'')
        self.assertSays('shop is down', 'sites logs shop')
        self.docker.down = set()
        self.answers.clear()
        state = store.State(self.site)
        state.update(broken={'commit': None, 'reason': '/ answered 500'})
        self.assertSays('does not work: / answered 500', 'sites rollback shop')
        state.update(broken=None, blocked={'since': 1_700_000_000_000, 'reason': 'GitHub does not answer'})
        self.assertSays('no longer arrive', 'journalctl -u sites-poll')
        state.update(blocked=None)
        self.docker.networks.pop('site-shop')
        self.assertSays('no longer knows the way to shop', 'sites connect shop')

    def test_a_site_that_was_never_started(self):
        store.State(self.site).update(trusted=None)
        self.docker.down, self.dns = {'site-shop'}, {'www.example.com': set()}
        self.assertEqual(self.ask(), [])
        (self.site.folder / 'build.env').unlink()
        self.assertSays('has no build.env', 'sites new shop me/shop main www.example.com')

    def test_where_a_domain_leads(self):
        self.dns['example.com'] = set()
        self.assertSays('^example.com leads nowhere', f'make it point to {HERE}')
        self.dns['example.com'] = {ELSEWHERE}
        self.assertSays(f'example.com points to {ELSEWHERE}, and this server is {HERE}', 'make it point')
        self.answers['example.com'] = check.Answer(301, {'cf-ray': 'x'}, b'')
        self.assertEqual(self.ask(), [], 'behind Cloudflare, and it answers')
        self.dns['example.com'] = None
        self.assertSays('the DNS of this server does not answer', 'resolvectl')

    def test_a_server_that_does_not_know_its_address(self):
        self.patch(doctor, 'public_addresses', lambda: set())
        self.dns['example.com'] = {ELSEWHERE}
        self.assertEqual(self.ask(), [])
        self.assertIn('does not know its own public address', self.skipped[0])

    def test_a_domain_that_does_not_arrive_through_the_tunnel(self):
        self.use('tunnel')
        cloudflare = {'cf-ray': 'x'}
        self.answers = {'www.example.com': check.Answer(200, cloudflare, b''), 'example.com': check.Answer(200, {}, b'')}
        self.assertSays('example.com points to .*, not to your tunnel', 'http://traefik:8080')
        self.answers['example.com'] = check.Answer(530, cloudflare, b'')
        self.assertSays('https://example.com/ answers 530', 'public hostnames')

    def test_a_site_that_does_not_answer(self):
        self.answers['www.example.com'] = check.Answer(0, {}, b'timed out')
        self.assertSays('does not answer .timed out', 'sites check shop --local')
        self.answers['www.example.com'] = check.Answer(502, {}, b'')
        self.assertSays('answers 502', 'sites check shop --local')

    def test_the_backups(self):
        self.config = self.configure({'shop': SHOP}, proxy={'mode': 'direct'}, backups={'auto': True})
        self.config.file.chmod(0o600)
        self.assertSays('backups are turned on, and have no key', 'engine/README.md')
        self.config.backup_key.write_text('a key')
        backup.remember(self.config, last={'at': 1, 'file': 'x'}, failed={'at': 2, 'reason': 'the disk is full'})
        self.patch(backup, 'about_key', lambda file: ('F' * 40, 'backups', None))
        self.stopped = {'sites-backup.timer'}
        said = [p.what for p in self.ask()]
        for part in ('sites-backup.timer is stopped: no backup is made', 'did not end well: the disk is full', 'the last good backup was made'):
            self.assertTrue(any(part in what for what in said), (part, said))
        self.stopped = set()
        backup.remember(self.config, last={'at': int(time.time() * 1000), 'file': 'x', 'look': ['shop writes in /srv']}, failed=None)
        self.assertSays('the last backup: shop writes in /srv', 'nano')
        self.config.backups_folder.mkdir(mode=0o755)
        backup.remember(self.config, last={'at': int(time.time() * 1000), 'file': 'x'})
        self.assertSays('others than root can open it', f'chmod go= {self.config.backups_folder}')

    def test_the_timers(self):
        self.stopped = {'sites-poll.timer'}
        self.assertSays('merged pull requests are not deployed', 'systemctl enable --now sites-poll.timer')

    def test_the_github_app(self):
        data = json.loads(self.config.file.read_text())
        self.config.file.write_text(json.dumps({**data, 'github': {'app': '123'}}))
        key = self.config.folder / github.KEY
        key.write_text('x')
        key.chmod(0o600)
        with mock.patch.object(github.App, 'about', side_effect=github.Refused('/app', 401, 'Bad credentials')):
            self.assertSays('GitHub refuses the key', 'sites github connect 123 < the-key.pem')
        with mock.patch.object(github.App, 'about', side_effect=CommandFailed(['GitHub', '/app'], 'no answer: timed out')):
            self.assertSays('cannot be asked: no answer', 'curl')
        store.State(self.site).update(blocked={'since': 1, 'reason': 'x'})
        with mock.patch.object(github.App, 'about', lambda app: {'html_url': 'https://github.com/apps/x'}), mock.patch.object(github.App, 'reads', lambda app, repo: False):
            said = [p for p in self.ask() if 'was not given me/shop' in p.what]
        self.assertIn('https://github.com/apps/x/installations/new', said[0].do)

    def test_room(self):
        self.docker.room = lambda: 1 << 30
        self.assertSays('1.0 GB free on the disk', 'docker builder prune')
        self.docker.room = lambda: 1 << 40
        self.patch(doctor, 'memory', lambda: 1 << 29)
        self.assertSays('0.5 GB of memory left', 'swapon')

    def test_rights(self):
        for f, mode in ((self.site.runtime_env, 0o644), (self.config.file, 0o640), (self.config.folder, 0o755), (self.site.folder / 'compose.yml', 0o666)):
            with self.subTest(f.name):
                before = f.stat().st_mode
                f.chmod(mode)
                self.assertSays('others than root can', f'chmod {"go-w" if mode == 0o666 else "go="} {f}')
                f.chmod(before)

    def test_the_command_it_gives_is_enough(self):
        self.site.runtime_env.chmod(0o666)
        subprocess.run(self.ask()[0].do, shell=True, check=True)
        self.assertEqual(self.ask(), [])

    def test_variables_that_wait(self):
        self.site.build_env.write_text(f'# Read while the app is built.\n# VITE_NAME=\n# API=\nAPI={SECRET}\n# OLD={SECRET}\n')
        self.assertSays('shop waits for the value of VITE_NAME$', 'sites env shop edit')

    def test_a_config_that_does_not_load(self):
        """What does not need it is still looked at."""
        self.stopped = {'sites-report.timer'}
        for text, reason in (('{', 'is not valid JSON'), ('{"sitess": {}}', 'unknown setting: sitess'), ('[]', 'must be an object')):
            self.config.file.write_text(text)
            first, second = self.ask()
            self.assertIn(reason, first.what)
            self.assertEqual(first.do, f'nano {self.config.file}')
            self.assertIn('sites-report.timer', second.what)
            self.assertIn('they are named in the config', self.skipped[0])
        self.config.file.unlink()
        self.assertIn('run engine/install.sh first', self.ask()[0].what)

    def test_a_check_that_breaks_does_not_stop_the_others(self):
        self.docker.inspect = mock.Mock(side_effect=OSError('strange'))
        self.stopped = {'sites-poll.timer'}
        said = ' '.join(p.what for p in self.ask())
        self.assertIn('the proxy could not be looked at: OSError: strange', said)
        self.assertIn('sites-poll.timer is stopped', said)

    def test_the_order(self):
        self.docker.down, self.stopped = {'traefik'}, {'sites-poll.timer'}
        self.site.runtime_env.chmod(0o644)
        self.assertEqual([next(w for w in ('proxy', 'timer', 'open it') if w in p.what) for p in self.ask()], ['proxy', 'timer', 'open it'])

    def test_the_command(self):
        """Its exit code, and that it answers when nothing else does."""
        for text, code in ((self.config.file.read_text(), 0), ('{', 1)):
            self.config.file.write_text(text)
            with self.quiet() as out, mock.patch.dict(os.environ, {'SITES_CONFIG': str(self.config.file)}), mock.patch.object(cli, 'Docker', lambda: self.docker), \
                    mock.patch('os.geteuid', lambda: 0), mock.patch.object(doctor, 'right_problems', lambda config: []):
                self.assertEqual(cli.main(['doctor']), code, out.getvalue())
        self.assertIn('1 thing to correct', out.getvalue())
        self.assertIn('is not valid JSON', out.getvalue())
        self.assertNotIn('sudo', doctor.text([], []))
        for user, says in (('root', False), ('ann', True)):
            with mock.patch.dict(os.environ, {'SUDO_USER': user}):
                self.assertEqual('write sudo in front' in doctor.text([doctor.Problem('x', 'y')], []), says)


class Outside(Case):
    """The parts that ask the system, with a system that is only this computer."""

    def test_addresses(self):
        public = '.'.join('9999')  # not one of the addresses kept for examples: those are not public
        said = (f'2: eth0    inet {public}/24 brd {public} scope global eth0\\       valid_lft forever\n2: eth0    inet6 2606:4700::1/64 scope global \\  valid_lft forever\n'
                '3: docker0    inet 172.17.0.1/16 scope global docker0\\  valid_lft forever\n')
        with mock.patch.object(doctor, 'run', lambda *args, **kw: said):
            self.assertEqual(doctor.public_addresses(), {public, '2606:4700::1'})
        with mock.patch.object(doctor, 'run', mock.Mock(side_effect=CommandFailed(['ip'], 'ip is not installed'))):
            self.assertEqual(doctor.public_addresses(), set())

    def test_a_dns_that_does_not_answer_says_nothing_of_the_domain(self):
        for error, found in ((socket.EAI_AGAIN, None), (socket.EAI_NONAME, set())):
            with mock.patch('socket.getaddrinfo', mock.Mock(side_effect=socket.gaierror(error, 'x'))):
                self.assertEqual(doctor.resolve('www.example.com'), found)
        with mock.patch('socket.getaddrinfo', lambda *args, **kw: [(2, 1, 6, '', (HERE, 443))]):
            self.assertEqual(doctor.resolve('www.example.com'), {HERE})

    def serve(self, days):
        """A server on this computer that shows a certificate for www.example.com, good for that many days."""
        cert, key = self.tmp / f'{days}.crt', self.tmp / f'{days}.pem'
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', str(key), '-out', str(cert), '-days', str(days), '-subj', '/CN=www.example.com',
                        '-addext', 'subjectAltName=DNS:www.example.com'], check=True, capture_output=True)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        listening = socket.create_server(('127.0.0.1', 0))
        self.addCleanup(listening.close)

        def answer():
            while True:
                try:
                    client, _ = listening.accept()
                except OSError as e:
                    if e.errno in (errno.EBADF, errno.EINVAL, errno.ECONNABORTED):
                        return
                    raise
                try:
                    context.wrap_socket(client, server_side=True).close()
                except OSError:
                    client.close()
        threading.Thread(target=answer, daemon=True).start()
        return listening.getsockname(), cert

    def certificate(self, days, trusted=True, domain='www.example.com'):
        address, cert = self.serve(days)
        real = ssl.create_default_context
        with mock.patch('ssl.create_default_context', lambda: real(cafile=str(cert) if trusted else None)):
            return doctor.certificate_problem(domain, address)

    def test_certificates(self):
        self.assertIsNone(self.certificate(60))
        self.assertRegex(self.certificate(5), r'ends in [45] days and was not renewed')
        self.assertIn('browsers refuse its certificate', self.certificate(60, trusted=False))
        self.assertIn('browsers refuse its certificate', self.certificate(60, domain='example.com'))
        with socket.create_server(('127.0.0.1', 0)) as s:
            address = s.getsockname()
        self.assertIn('shows no certificate', doctor.certificate_problem('www.example.com', address))


if __name__ == '__main__':
    unittest.main()
