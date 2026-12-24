"""install.sh, run for real in a temporary folder. Commands of the system (docker, systemctl, apt-get) are replaced: the
script only says the ones that change something, and the stubs note the ones that look."""
import json
import os
import pathlib
import pty
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import unittest

from support import ENGINE, Case
from sites import store

STUBS = {
    'docker': 'case "$1" in ps) printf "%s" "$STUB_CONTAINERS";; esac; exit ${STUB_CODE:-0}',
    'systemctl': 'exit 0',
    'apt-get': 'exit 0',
    # STUB_LINES: that many connections of other programs, after the ones of STUB_PORTS.
    'ss': 'printf "%s" "$STUB_PORTS"; awk -v n="${STUB_LINES:-0}" \'BEGIN { while (n-- > 0) print "LISTEN 0 4096 127.0.0.1:" 20000 + n " 0.0.0.0:*" }\'; exit ${STUB_SS:-0}',
    **{name: 'exit 0' for name in ('gpg', 'ssh-keygen', 'nano', 'curl', 'iptables', 'git')},
}
SYSTEM = '/usr/bin:/bin:/usr/sbin:/sbin'
LIVE = 'traefik (traefik:v3, running)\nshop-web-1 (shop-web:latest, running)\n'


def setUpModule():
    """Made once: macOS takes its time the first time it runs a new file."""
    global stubs
    stubs = pathlib.Path(tempfile.mkdtemp(prefix='stubs-')).resolve()
    unittest.addModuleCleanup(shutil.rmtree, stubs, ignore_errors=True)
    for name, body in STUBS.items():
        (stubs / name).mkdir()  # each in a folder of its own, so a test can leave one out
        (stubs / name / name).write_text(f'#!/bin/sh\necho "{name} $*" >> "$STUB_CALLS"\n{body}\n')
        (stubs / name / name).chmod(0o755)


class Install(Case):
    def setUp(self):
        super().setUp()
        self.root, self.calls = self.tmp / 'root', self.tmp / 'calls'
        self.root.mkdir()

    def install(self, *args, code=0, containers='', ports='', docker=0, without=(), stdin=subprocess.DEVNULL, user='root', **stub):
        path = ':'.join([*(str(stubs / name) for name in STUBS if name not in without), SYSTEM])
        done = subprocess.run(
            ['bash', str(ENGINE / 'install.sh'), *args, '--files-only', str(self.root)], capture_output=True, text=True, stdin=stdin,
            env={'PATH': path, 'STUB_CALLS': str(self.calls), 'HOME': str(self.tmp), 'SUDO_USER': user, 'STUB_CONTAINERS': containers, 'STUB_PORTS': ports, 'STUB_CODE': str(docker),
                 **{f'STUB_{k.upper()}': str(v) for k, v in stub.items()}})
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def tree(self):
        """Everything under the root: names, contents, rights."""
        return {str(p.relative_to(self.root)): (stat.S_IMODE(p.lstat().st_mode), os.readlink(p) if p.is_symlink() else p.read_bytes() if p.is_file() else None)
                for p in sorted(self.root.rglob('*'))}

    def put(self, path, text='theirs\n'):
        f = self.root / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
        return f

    def commands(self, output):
        return [line[len('would run: '):] for line in output.splitlines() if line.startswith('would run: ')]

    def assertOnlyLooked(self):
        """Every command that really ran only reads."""
        for call in self.calls.read_text().splitlines() if self.calls.exists() else []:
            self.assertRegex(call, r'^(docker (ps|compose version)|ss )', 'this changes the system')

    # A new server.

    def test_new_server(self):
        for mode in ('tunnel', 'direct'):
            with self.subTest(mode):
                self.root = self.tmp / mode
                self.root.mkdir()
                commands = self.commands(self.install(mode))
                self.assertIn('systemctl restart docker', commands)
                self.assertIn('systemctl stop sites-requests@logs', commands, 'it would go on for 45 minutes with the code before')
                self.assertIn(f'docker compose -p proxy -f {self.root}/opt/proxy/compose.yml up -d --wait', commands)
                self.assertIn('systemctl enable --now sites-poll.timer sites-report.timer sites-previews.timer', commands)
                config = json.loads((self.root / 'etc/sites/config.json').read_text())
                self.assertEqual(config['proxy']['mode'], mode)
                self.assertEqual((self.root / 'opt/proxy/certificates').exists(), mode == 'direct')
                self.assertIn(f'install -d -m 700 -o 1000 -g 1000 {self.root}/var/lib/sites-requests', commands, 'the dashboard writes there, nobody else')
        self.assertOnlyLooked()

    def test_a_port_taken_on_a_busy_server(self):
        """The list of a real server is long: the port is seen wherever its line is, in IPv4 and IPv6."""
        for lines in (0, 12000):
            for address in ('0.0.0.0:443', '[::]:443', '*:443'):
                with self.subTest(lines=lines, address=address):
                    said = self.install('tunnel', code=1, ports=f'LISTEN 0 4096 {address} 0.0.0.0:*\n', lines=lines)
                    self.assertIn('port 443    something listens on it', said)
                    self.assertNotIn('port 80 ', said)
                    self.assertEqual(self.tree(), {})
        self.assertNotIn('something listens', self.install('tunnel', ports='LISTEN 0 4096 127.0.0.1:18080 0.0.0.0:*\n', lines=12000))

    def test_who_has_the_port(self):
        """Without Docker, "existing" would refuse too: it is not proposed."""
        # Any user of the server may listen on 8080, and chooses the name of the program: 15 bytes, codes for the terminal of root included.
        self.assertNotIn('\x1b', self.install('direct', ports='LISTEN 0 511 0.0.0.0:8080 0.0.0.0:* users:(("a\x1b]0;x\x07\x1b[8m",pid=9,fd=5))\n', code=1))
        port = 'LISTEN 0 511 0.0.0.0:8080 0.0.0.0:* users:(("java",pid=9,fd=5))\nLISTEN 0 511 *:80 *:* users:(("apache2",pid=7,fd=4),("apache2",pid=8,fd=4))\n'
        said = self.install('direct', code=1, ports=port)
        self.assertIn('port 80    apache2 listens on it', said)
        self.assertIn('port 8080    java listens on it', said)
        self.assertIn('existing --dry-run', said)
        if not shutil.which('docker', path=SYSTEM):
            self.assertNotIn('existing', self.install('direct', code=1, ports=port, without=['docker']))

    def test_not_root(self):
        if os.geteuid() == 0:
            self.skipTest('run as root')
        done = subprocess.run(['bash', str(ENGINE / 'install.sh'), 'direct', '--yes'], capture_output=True, text=True, stdin=subprocess.DEVNULL)
        self.assertEqual((done.returncode, done.stderr), (1, f'install.sh: run it as root: sudo {ENGINE}/install.sh direct --yes\n'))

    def test_the_lock_of_the_updates(self):
        """Ubuntu looks for updates when a new server starts: the script waits for the end of it, and for nothing else."""
        text = (ENGINE / 'install.sh').read_text()
        update = text[text.index('apt_update() {'):text.index('install_docker() {')]
        for said, tries, code in (('E: Could not get lock /var/lib/apt/lists/lock.', 3, 0), ('E: No network', 1, 1)):
            count = self.tmp / f'tries{code}'
            fake = f'apt-get() {{ echo x >>"{count}"; [[ $(wc -l <"{count}") -gt 2 ]] && return; echo "{said}"; return 100; }}; sleep() {{ :; }}'
            done = subprocess.run(['bash', '-c', f'set -euo pipefail\n{fake}\n{update}\napt_update'], capture_output=True, text=True)
            self.assertEqual((len(count.read_text().split()), done.returncode), (tries, code), done.stderr)
            self.assertEqual(said in done.stderr, bool(code))

    def test_ports_nobody_can_check(self):
        """A new server stops there. Next to something that already runs, no port is taken: it does not matter."""
        missing = () if shutil.which('ss', path=SYSTEM) else (dict(without=('ss',)),)  # Ubuntu always has one
        for broken in (*missing, dict(ss=1)):
            with self.subTest(broken):
                self.assertIn('nobody knows if ports 80, 443 and 8080 are free', self.install('direct', code=1, **broken))
                self.assertEqual(self.tree(), {})
        self.install('existing', ss=1)

    def test_rights_of_what_holds_secrets(self):
        self.install('tunnel')
        for path, mode in {'etc/sites': 0o700, 'etc/sites/keys': 0o700, 'etc/sites/gnupg': 0o700, 'etc/sites/config.json': 0o600,
                           'opt/tunnel/tunnel.env': 0o600, 'var/lib/sites/deploys': 0o755}.items():
            self.assertEqual(stat.S_IMODE((self.root / path).stat().st_mode), mode, path)

    def test_the_installed_command_runs(self):
        self.install('tunnel')
        done = subprocess.run(['python3', str(self.root / 'usr/local/lib/sites/bin/sites'), '--help'], capture_output=True, text=True,
                              env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
        self.assertIn('GHZ Deploy', done.stdout, done.stderr)

    def test_twice(self):
        """The second time, everything the first one made is there: containers, settings of Docker, a proxy, ports."""
        self.install('tunnel')
        for path in ('etc/sites/config.json', 'opt/proxy/traefik.yml', 'opt/proxy/compose.yml', 'opt/tunnel/tunnel.env', 'etc/docker/daemon.json'):
            with open(self.root / path, 'a') as f:
                f.write(' ')  # the person changed them
        before = self.tree()
        output = self.install(containers=LIVE, ports='LISTEN 0 4096 127.0.0.1:8080 0.0.0.0:*\n')
        self.assertEqual(self.tree(), before)
        self.assertNotIn('systemctl restart docker', self.commands(output))

    def test_settings_removed_later_do_not_restart_docker(self):
        self.install('tunnel')
        (self.root / 'etc/docker/daemon.json').unlink()
        output = self.install(containers=LIVE)
        self.assertNotIn('systemctl restart docker', self.commands(output))
        self.assertFalse((self.root / 'etc/docker/daemon.json').exists())

    def test_a_first_run_that_stopped_halfway_can_go_on(self):
        (self.root / 'etc/sites').mkdir(parents=True)
        (self.root / 'etc/sites/installed').write_text('tunnel\n')
        self.put('opt/proxy/compose.yml', (ENGINE / 'proxy/tunnel/compose.yml').read_text())
        self.install()
        self.assertTrue((self.root / 'opt/proxy/routes/_shared.yml').exists())

    def test_a_config_this_version_cannot_read(self):
        """Going back to an older version, which does not know a setting: the code in place stays, and goes on deploying."""
        self.install('direct', '--yes')
        file = self.root / 'etc/sites/config.json'
        file.write_text(json.dumps({**json.loads(file.read_text()), 'tomorrow': {}}))
        before = self.tree()
        self.assertIn('unknown setting: tomorrow', self.install('--yes', code=1))
        self.assertEqual(self.tree(), before)

    def test_the_config_is_tried_with_our_code_only(self):
        """Root may type the command in a folder of someone else: Python looks there first for `json`, and would run it."""
        self.install('tunnel')
        here = self.tmp / 'here'
        here.mkdir()
        for name in ('json.py', 're.py', 'copy.py'):
            (here / name).write_text(f'open({str(self.tmp / "ran")!r}, "w")\n')
        before = os.getcwd()
        os.chdir(here)
        try:
            self.install()
        finally:
            os.chdir(before)
        self.assertFalse((self.tmp / 'ran').exists(), 'root ran the file of someone else')

    def test_units_that_left(self):
        """They fail every minute once their command is gone. Those of someone else stay, whatever the list says."""
        self.install('direct', '--yes')
        units, listed = self.root / 'etc/systemd/system', self.root / 'usr/local/lib/sites/units'
        self.assertEqual(sorted(listed.read_text().split()), sorted(f.name for f in (ENGINE / 'system').iterdir() if f.suffix != '.json'))
        for name in ('sites-old.timer', 'sites-old@.service', 'ssh.service', 'sites-mine.timer'):
            (units / name).write_text('x')
        with listed.open('a') as f:
            f.write('sites-old.timer\nsites-old@.service\nssh.service\n../../sites-x.timer\nsites-gone.timer\n')
        self.assertIn('would remove', self.install('--dry-run'))
        self.assertTrue((units / 'sites-old.timer').exists())
        said = self.install('--yes')
        self.assertEqual(re.findall(r'would run: systemctl disable --now (\S+)', said), ['sites-old.timer'])
        self.assertEqual([(units / name).exists() for name in ('sites-old.timer', 'sites-old@.service', 'ssh.service', 'sites-mine.timer')], [False, False, True, True])

    def test_the_version(self):
        self.install('direct', '--yes')
        version = json.loads((ENGINE.parent / 'package.json').read_text())['version']
        done = subprocess.run(['python3', str(self.root / 'usr/local/lib/sites/bin/sites'), '--version'], capture_output=True, text=True)
        self.assertEqual(done.stdout, f'GHZ Deploy {version}\n', done.stderr)

    def test_the_mode_cannot_change_by_accident(self):
        self.install('tunnel')
        before = self.tree()
        self.assertIn('"tunnel" mode', self.install('direct', code=1))
        self.assertEqual(self.tree(), before)

    def test_no_mode(self):
        self.assertIn('say what this server is', self.install(code=1))
        self.assertEqual(self.tree(), {})

    # What it says at the end.

    def said_next(self, *args, **kw):
        """The numbered steps, without their numbers."""
        return re.findall(r'^\d\. (.*)$', self.install(*args, **kw).split('== done')[1], re.M)

    def test_what_is_left_to_type(self):
        self.assertEqual([s.split()[0] for s in self.said_next('direct')], ['Let', 'Your'])
        config = self.root / 'etc/sites/config.json'
        written = {'proxy': {'mode': 'direct'}, 'github': {'app': '123'}, 'sites': {}}  # as `sites github connect` leaves it
        store.write_json(config, written)
        self.assertEqual([s.split()[0] for s in self.said_next()], ['Your'])
        store.write_json(config, {**written, 'sites': {'shop': {'repo': 'git@github.com:me/shop.git', 'domain': 'www.example.com'}}})
        said = self.install()
        self.assertIn('Up to date', said)
        self.assertIn('sites doctor', said)

    def test_every_command_it_says_exists(self):
        from sites.cli import parser
        for line in re.findall(r'(?:sudo |SERVER )sites (.*)', self.install('tunnel')):
            line = line.split(' <')[0]
            if line not in ('doctor', ''):
                self.assertTrue(parser().parse_args(line.split()).run, line)
        self.assertIn('ssh root@SERVER sites github connect', self.install())
        self.assertIn('ssh me@SERVER sudo sites github connect', self.install(user='me'))
        self.assertRegex(self.install(), r'github connect APP_ID < the-key\.pem\n +Then delete that file')
        self.assertEqual(len(re.findall(r'https://github.com/settings/apps/new\?name=sites-[A-Za-z0-9-]{1,20}-[0-9a-f]{4}&', self.install())), 1)

    # The token of the tunnel.

    TOKEN = 'eyJ' + 'hIjoiZXhhbXBsZSJ9' * 4

    def paste(self, text):
        """Runs it in a terminal where a person pastes this."""
        person, terminal = pty.openpty()

        def screen():  # a terminal nobody looks at blocks the program: bash waits for it before it hides what is typed
            try:
                while os.read(person, 1024):
                    pass
            except OSError:  # Linux says so when the other end is closed
                pass
        looking = threading.Thread(target=screen, daemon=True)
        looking.start()
        os.write(person, text.encode() + b'\n')
        try:
            return self.install('tunnel', stdin=terminal)
        finally:
            os.close(terminal)
            looking.join(5)
            os.close(person)

    def test_the_token_is_asked_for_once(self):
        said = self.paste(f'docker run cloudflare/cloudflared:latest tunnel --no-autoupdate run --token {self.TOKEN}')
        env = self.root / 'opt/tunnel/tunnel.env'
        self.assertEqual((env.read_text(), stat.S_IMODE(env.stat().st_mode)), (f'TUNNEL_TOKEN={self.TOKEN}\n', 0o600))
        self.assertNotIn(self.TOKEN, said + self.calls.read_text())
        self.assertIn(f'docker compose -p tunnel -f {self.root}/opt/tunnel/compose.yml up -d', self.commands(said))
        self.assertNotIn('Give the token', said)
        again = self.paste('nothing is asked')
        self.assertNotIn('The token of your tunnel', again)
        self.assertEqual(env.read_text(), f'TUNNEL_TOKEN={self.TOKEN}\n')

    def test_no_token_yet(self):
        for text in ('', 'my password'):
            said = self.paste(text)
            self.assertEqual((self.root / 'opt/tunnel/tunnel.env').read_text(), '')
            self.assertIn('1. Give the token of your Cloudflare tunnel', said)
            self.assertEqual('No token was found' in said, bool(text))
            self.assertNotIn('my password', said)

    # A server where something already runs.

    def assertStops(self, reason, mode='tunnel', **live):
        before = self.tree()
        output = self.install(mode, code=1, **live)
        self.assertIn(reason, output)
        self.assertIn('Nothing was changed', output)
        self.assertIn('existing --dry-run', output)
        self.assertEqual(self.commands(output), [])
        self.assertEqual(self.tree(), before)
        self.assertOnlyLooked()

    def test_stops_on_containers(self):
        self.assertStops('container    traefik (traefik:v3, running)', containers=LIVE)

    def test_stops_on_a_stopped_container(self):
        self.assertStops('old (nginx, exited)', containers='old (nginx, exited)\n')

    def test_stops_on_settings_of_docker(self):
        self.put('etc/docker/daemon.json', '{"live-restore": true}')
        self.assertStops('daemon.json')

    def test_stops_on_a_proxy_whatever_its_files_are_called(self):
        self.put('opt/proxy/docker-compose.yml')
        self.assertStops('opt/proxy')

    def test_stops_on_a_tunnel(self):
        for path in ('opt/cloudflared/docker-compose.yml', 'etc/cloudflared/config.yml', 'etc/systemd/system/cloudflared.service'):
            with self.subTest(path):
                self.root = self.tmp / path.replace('/', '-')
                self.root.mkdir()
                self.put(path)
                self.assertStops('cloudflared', mode='direct')

    def test_stops_on_a_web_server_without_docker(self):
        self.assertStops('port 80', mode='direct', ports='LISTEN 0 511 0.0.0.0:80 0.0.0.0:*\n')
        self.assertStops('port 443', mode='direct', ports='LISTEN 0 511 [::]:443 [::]:*\n')

    def test_a_port_that_only_looks_like_one_of_ours(self):
        self.install('direct', ports='LISTEN 0 511 0.0.0.0:18080 0.0.0.0:*\nLISTEN 0 511 127.0.0.1:8443 0.0.0.0:*\n')

    def test_stops_when_docker_does_not_answer(self):
        self.assertStops('its containers are unknown', docker=1)

    def test_stops_on_another_command_with_our_name(self):
        self.put('usr/local/bin/sites')
        before = self.tree()
        self.assertIn('another program', self.install('existing', code=1))
        self.assertEqual(self.tree(), before)

    # --dry-run

    def test_dry_run_changes_nothing(self):
        for mode, live in (('tunnel', ''), ('direct', ''), ('existing', LIVE), ('tunnel', LIVE)):
            with self.subTest(mode=mode, live=bool(live)):
                output = self.install(mode, '--dry-run', containers=live)
                self.assertEqual(self.tree(), {})
                self.assertIn('Nothing was changed' if live and mode != 'existing' else 'nothing was changed', output)
        self.assertOnlyLooked()

    def test_dry_run_says_what_the_real_run_does(self):
        for mode, live in (('tunnel', ''), ('direct', ''), ('existing', LIVE)):
            with self.subTest(mode):
                self.root = self.tmp / f'dry-{mode}'
                self.root.mkdir()
                said = self.install(mode, '--dry-run', containers=live)
                self.assertEqual(self.commands(self.install(mode, containers=live)), self.commands(said))
                for path, (_, content) in self.tree().items():
                    if content is not None and not path.startswith('usr/local/') and path != 'etc/sites/installed':
                        self.assertIn(f'would write: {self.root / path}', said)

    # "existing": next to what runs.

    def theirs(self):
        self.put('etc/docker/daemon.json', '{"live-restore": true}')
        self.put('opt/proxy/docker-compose.yml')
        self.put('opt/proxy/traefik.yml')
        self.put('opt/proxy/routes/shop.yml')
        self.put('opt/cloudflared/docker-compose.yml')
        self.put('opt/shop/runtime.env')
        return self.tree()

    def test_existing_keeps_everything(self):
        before = self.theirs()
        output = self.install('existing', containers=LIVE)
        after = self.tree()
        self.assertEqual({path: after[path] for path in before}, before)
        ours = {pathlib.PurePath(*pathlib.PurePath(p).parts[:3]).as_posix() for p, (_, content) in after.items() if p not in before and content is not None}
        self.assertEqual(ours, {'etc/sites/config.json', 'etc/sites/installed', 'etc/sites/known_hosts', 'etc/sites/web-flow.gpg',
                                'etc/systemd/system', 'usr/local/bin', 'usr/local/lib'})
        self.assertFalse((self.root / 'etc/systemd/system/sites-firewall.service').exists())
        for unit in ('sitesbuild.slice', 'sitesbuild-previews.slice', 'sitespreviews.slice'):
            self.assertTrue((self.root / 'etc/systemd/system' / unit).exists(), 'builds and previews are limited in every mode')
        self.assertOnlyLooked()
        commands = self.commands(output)
        self.assertEqual(commands[-4:], ['systemctl daemon-reload', 'systemctl enable --now sites-poll.timer sites-report.timer sites-previews.timer',
                                         'systemctl enable --now sites-backup.timer', 'systemctl enable --now sites-requests.timer sites-requests.path'])
        for command in commands:
            self.assertNotRegex(command, r'docker|restart|iptables|firewall|chown')

    def test_existing_twice(self):
        self.theirs()
        self.install('existing', containers=LIVE)
        (self.root / 'etc/sites/config.json').write_text('{"proxy": {"mode": "existing"}}')
        before = self.tree()
        for command in self.commands(self.install(containers=LIVE)):
            self.assertNotRegex(command, r'docker|restart|iptables|firewall')
        self.assertEqual(self.tree(), before)

    def test_existing_never_updates_a_package_that_is_there(self):
        self.assertFalse([c for c in self.commands(self.install('existing', containers=LIVE)) if 'apt-get' in c])
        if not shutil.which('nano', path=SYSTEM):
            self.assertIn('apt-get install -q -y -o DPkg::Lock::Timeout=600 nano', self.commands(self.install(containers=LIVE, without=['nano'])))

    def test_existing_needs_docker(self):
        if shutil.which('docker', path=SYSTEM):
            self.skipTest('Docker is one of the programs of this system')
        self.assertIn('needs a server with Docker', self.install('existing', code=1, without=['docker']))
        self.assertEqual(self.tree(), {})

    def test_every_config_is_valid(self):
        from sites import config as settings
        for mode in ('tunnel', 'direct', 'existing'):
            loaded = settings.load(ENGINE / f'system/config.{mode}.json')
            self.assertEqual(loaded.data['proxy']['mode'], mode)


if __name__ == '__main__':
    unittest.main()
