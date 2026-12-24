"""The log of an app on the dashboard: who may see it, what is never in it, and what it costs. What the app writes goes through the same
cuts here as in Docker (daemon/logger/copier.go of moby)."""
import contextlib
import json
import os
import pathlib
import re
import signal
import stat
import subprocess
import sys
import time
import tracemalloc
import unittest
from unittest import mock

from support import Case, Shop, app_log_errors
from sites import applogs, cli, config as settings, requests, shell, store
from sites.config import Preview
from sites.docker import Docker
from sites.shell import CommandFailed

SECRET = 'my_live_51HxYzVerySecret'
KEY = '-----BEGIN KEY-----\nMIIEvQIBADANBg\nkqhkiG9w0BAQEF\nab=\n-----END KEY-----'
PIECE = 16 * 1024


def when(n):
    """The time of the message n: one second after the one before."""
    return f'2026-12-23T10:{n // 60:02}:{n % 60:02}.000000001Z'


def kept(written, at=0, ended=False):
    """What `docker logs --timestamps` gives for these bytes: a time before each line, and again before each piece of a long one."""
    out = b''
    *whole, rest = written.split(b'\n')
    for n, line in enumerate([*whole, rest] if rest else whole):
        end = b'\n' if n < len(whole) else b''
        pieces = [line[i:i + PIECE] for i in range(0, max(1, len(line)), PIECE)]
        if not end and len(pieces[-1]) < PIECE and not ended:
            pieces.pop()  # Docker still has it in memory
        out += b''.join(when(at + n).encode() + b' ' + piece for piece in pieces) + (end if pieces else b'')
    return out


def lines_of(out, errors=b'', values=(), sizes=None):
    found, cut = applogs.shown((out, errors), sizes or (len(out), len(errors)), applogs.shapes(values))
    return [text for _, text in found]


class Apps:
    """The part of Docker that is about what runs: {container: its state, its variables, what it wrote}."""

    def __init__(self):
        self.there, self.asked, self.breaks = {}, [], None

    def put(self, name, out=b'', errors=b'', env=(), **state):
        self.there[name] = {'State': {'Running': True, **state}, 'Config': {'Env': list(env)}}, out, errors

    def look(self, names):
        self.asked.append(tuple(names))
        if self.breaks:
            raise CommandFailed(['docker', 'container', 'inspect'], self.breaks)
        return {name: self.there[name][0] for name in names if name in self.there}

    def end_of_log(self, name, lines, limit):
        self.asked.append(name)
        _, *outputs = self.there[name]
        if isinstance(outputs[0], Exception):
            raise outputs[0]
        return tuple(o[-limit:] for o in outputs), tuple(map(len, outputs)), False


class Followed(Case):
    """A site that runs, a folder where the dashboard writes, a systemd that only remembers what it was told to start, and one page that looks
    at the log of the site."""
    settings = {}

    def setUp(self):
        super().setUp()
        shop = Shop(self, settings=self.settings)
        with self.quiet():
            shop.started()
        self.folder, self.config, self.count, self.launched, self.pauses = self.tmp / 'requests', shop.config, 0, [], []
        self.folder.mkdir(mode=0o700)
        self.tools = cli.Tools(self.config, shop.docker)
        self.tools.deployer = shop.deployer
        self.allow('logs')
        self.apps = self.tools.docker = Apps()
        self.apps.put('site-shop', kept(b'ready\n'))
        # One pass: a second one would start the process again, as nothing follows here.
        for target, value in (('launch', self.launched.append), ('PASSES', 1)):
            patch = mock.patch(f'sites.requests.{target}', value)
            patch.start()
            self.addCleanup(patch.stop)

    def allow(self, *kinds, **more):
        data = json.loads(self.config.file.read_text())
        data['requests'], data['paths']['requests'] = {'allow': list(kinds)}, str(self.folder)
        data['sites']['shop'].update(more)
        if more.get('previews'):
            data['previews'] = {'domain': 'example.dev'}
        self.config.file.write_text(json.dumps(data))
        requests.use(self.tools, settings.load(self.config.file))
        self.config = self.tools.config

    def preview(self, key='pr-12', env=''):
        self.allow('logs', previews={'pullRequests': True})
        site = self.config.site('shop')
        (site.shared.state / key).mkdir(parents=True, exist_ok=True)
        site.shared.folder.mkdir(exist_ok=True)
        site.shared.runtime_env.write_text(env)
        return Preview(self.config, site, key, '')

    def ask(self, kind, project='shop', **more):
        """Written as the dashboard does."""
        self.count += 1
        data = {'version': 1, 'id': f'{self.count:032x}', 'at': requests.now_ms(), 'by': 'me', 'kind': kind, 'project': project, **more}
        (self.folder / f'{data["id"]}.json').write_text(json.dumps({k: v for k, v in data.items() if v is not ...}))
        return data

    def look(self):
        """What systemd starts. Returns the last requests."""
        with self.quiet() as out:
            requests.watch(self.tools)
        self.said = out.getvalue()
        return store.read_json(self.config.requests_file, [])

    def watch(self, project='shop', preview=None, **more):
        """A page asks, and the server reads it."""
        self.ask('logs', project, preview=preview, **more)
        self.look()

    def nobody(self):
        applogs.list_of(self.config).write_text('{}')

    def follow(self, *steps):
        """The process that follows. Each step takes the place of one of its pauses, then nobody looks any more."""
        left = iter([*steps, self.nobody])

        def sleep(seconds):
            self.pauses.append(seconds)
            next(left)()
        with mock.patch('sites.applogs.time.sleep', sleep), self.quiet():
            applogs.follow(self.tools)

    def file(self, name='shop'):
        return self.config.deploys_folder / 'app-logs' / f'{name}.json'

    def read(self, name='shop'):
        document = json.loads(self.file(name).read_text())
        self.assertEqual(app_log_errors(document), [])
        return document

    def shown(self, name='shop'):
        """What the dashboard reads after one look."""
        out = []
        self.follow(lambda: out.append(self.read(name)))
        return out[0]

    def texts(self, name='shop'):
        return [line['text'] for line in self.shown(name)['lines']]


class Rights(Followed):
    def test_a_page_asks_and_reads(self):
        self.watch()
        self.assertEqual(self.launched, ['logs'])
        self.assertIn('the log of shop is shown on the dashboard, asked by me', self.said)
        found = self.shown()
        self.assertEqual({k: found[k] for k in ('project', 'preview', 'status', 'message', 'copies', 'cut', 'lines')}, {
            'project': 'shop', 'preview': None, 'status': 'running', 'message': None, 'copies': [], 'cut': False,
            'lines': [{'at': when(0), 'copy': None, 'text': 'ready'}]})

    def test_it_is_a_right_of_its_own(self):
        for allowed in ([], ['new', 'redeploy', 'rollback']):
            self.allow(*allowed)
            self.watch()
            self.assertEqual((self.launched, applogs.list_of(self.config).exists()), ([], False), allowed)
        self.assertIn('does not allow "logs"', self.said)

    def test_only_what_exists_here(self):
        self.preview('pr-12')
        for project, preview in (('blog', None), ('shop', 'pr-13'), ('traefik', None), ('blog', 'pr-12'), ('shop__pr-12', None), ('../shop', None),
                                 ('shop', '../pr-12'), ('shop', ''), ('shop', 'a/b'), ('shop', 3), ('shop', ['pr-12']), ('shop', 'pr-12\n')):
            self.watch(project, preview)
            self.assertEqual((self.launched, applogs.list_of(self.config).exists()), ([], False), (project, preview))
            self.assertIn('refused', self.said)
        self.watch('shop', 'pr-12')
        self.assertEqual(self.launched, ['logs'])

    def test_previews_that_are_turned_off(self):
        self.preview('pr-12')
        self.allow('logs', previews={'pullRequests': False})
        self.watch('shop', 'pr-12')
        self.assertEqual(self.launched, [])

    def test_the_fields_are_checked(self):
        for wrong in ({'preview': ...}, {'more': 1}, {'at': requests.now_ms() - 120_000}, {'by': '<b>'}, {'version': 2}):
            self.watch(**wrong)
            self.assertEqual(self.launched, [], wrong)
        self.assertNotIn('<b>', self.said)

    def test_the_container_of_somebody_else(self):
        """Before the first start of a site, a container of its name is not one of ours."""
        store.State(self.config.site('shop')).update(trusted=None)
        self.watch()
        self.assertEqual((self.shown()['status'], self.apps.asked), ('absent', []))

    def test_who_can_open_the_files(self):
        self.watch()
        self.follow(lambda: self.rights.append((self.file().parent.stat(), self.file().stat())))
        folder, file = self.rights[0]
        self.assertEqual((stat.S_IMODE(folder.st_mode), folder.st_gid), (0o750, self.folder.stat().st_gid))
        self.assertEqual(stat.S_IMODE(file.st_mode), 0o644)
        for f in self.config.state_folder.glob('app-logs.*'):
            self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600, f)

    rights = []


class Beside(Followed):
    """A log is never in the way of anything else."""

    def test_it_is_not_one_of_the_last_requests(self):
        self.allow('logs', 'redeploy')
        self.tools.deployer.report = mock.Mock()
        for _ in range(3):
            self.watch()
        self.assertEqual(store.read_json(self.config.requests_file, []), [])
        self.tools.deployer.report.assert_not_called()  # it looks at every container of the server

    def test_during_a_deployment(self):
        site = self.config.site('shop')
        self.watch()
        with store.lock(site):
            started = time.monotonic()
            self.assertEqual(self.texts(), ['ready'])
            self.assertLess(time.monotonic() - started, 5)

    def test_a_redeploy_asked_at_the_same_time(self):
        self.allow('logs', 'redeploy')
        self.ask('logs', preview=None)
        asked = self.ask('redeploy')
        self.assertEqual([(line['id'], line['status']) for line in self.look()], [(asked['id'], 'running')])
        self.assertEqual(self.launched, [asked['id'], 'logs'])

    def test_every_place_is_taken(self):
        """AT_ONCE requests run: a log is not one of them."""
        line = {'kind': 'redeploy', 'by': None, 'at': requests.now_ms(), 'status': 'running', 'message': None, 'started': requests.now_ms(), 'asked': {}}
        store.write_json(self.config.requests_file, [{**line, 'id': f'{900 + n:032x}', 'project': f'site-{n}'} for n in range(requests.AT_ONCE)])
        self.watch()
        self.assertEqual(self.launched, ['logs'])

    def test_a_service_that_does_not_start(self):
        """The other requests of the same pass are already out of the folder: they are done."""
        self.allow('logs', 'redeploy')
        self.ask('logs', preview=None)
        asked = self.ask('redeploy')

        def launch(id):
            if id == 'logs':
                raise CommandFailed(['systemctl', 'start'], 'no such unit')
            self.launched.append(id)
        with mock.patch('sites.requests.launch', launch):
            self.assertEqual(self.look()[0]['status'], 'running')
        self.assertEqual(self.launched, [asked['id']])
        self.assertIn('no such unit', self.said)


class Bounds(Followed):
    def test_a_flood(self):
        """Whatever is asked, one pass writes one file and starts one process."""
        for n in range(100):
            self.ask('logs', preview=None if n % 2 else f'pr-{n}')
        with mock.patch('sites.applogs.write_json', wraps=store.write_json) as write:
            self.watch()
        self.assertEqual((write.call_count, self.launched), (1, ['logs']))
        self.assertLessEqual(self.said.count('\n'), 2)

    def test_so_many_logs_at_the_same_time(self):
        for n in range(applogs.MOST + 3):
            self.preview(f'pr-{n}')
            self.watch('shop', f'pr-{n}')
            self.assertIn(f'the log of shop__pr-{n} is shown', self.said)
        self.assertEqual(sorted(applogs.wanted(self.config)), [f'shop__pr-{n}' for n in range(3, applogs.MOST + 3)], 'the ones asked for the longest ago leave')
        with mock.patch('sites.applogs.now_ms', lambda: requests.now_ms() + 30_000):
            self.watch('shop', 'pr-3')
            self.watch('shop', 'pr-0')
            self.assertEqual(sorted(applogs.wanted(self.config)), ['shop__pr-0', 'shop__pr-3', 'shop__pr-5', 'shop__pr-6', 'shop__pr-7'], 'a page that is open keeps its log')

    def test_a_tenth_of_one_cpu(self):
        self.watch()
        clock = iter(range(0, 10_000, 7))  # a look takes 7 seconds: this server is slow
        with mock.patch('sites.applogs.time.monotonic', lambda: next(clock)):
            self.follow()
        self.assertEqual(self.pauses, [applogs.LONGEST])
        self.pauses.clear()
        self.watch()
        self.follow()
        self.assertEqual(self.pauses, [applogs.EVERY])

    def test_nothing_new_is_not_written_again(self):
        self.watch()
        seen = []

        def look():
            seen.append((self.file().stat().st_ino, len(self.read()['lines'])))
        with mock.patch('sites.applogs.shapes', wraps=applogs.shapes) as cleaned:
            self.follow(look, look, lambda: (look(), self.apps.put('site-shop', kept(b'ready\nmore\n'))), look)
        self.assertEqual([n for _, n in seen], [1, 1, 1, 2])
        self.assertEqual((len({file for file, _ in seen[:3]}), cleaned.call_count), (1, 2))

    def test_the_size_of_the_file(self):
        app = b''.join(b'%d %s\n' % (n, b'\xc3\xa9' * 3000) for n in range(400))
        self.apps.put('site-shop', kept(app))
        self.watch()
        found = self.shown()
        self.assertTrue(found['cut'])
        self.assertEqual(found['lines'][-1]['text'][:3], '399')
        self.assertRegex(found['lines'][-1]['text'], r'é \[\d+ more characters\]$')
        self.assertLess(len(json.dumps(found, ensure_ascii=False).encode()), applogs.SIZE * 1.2)

    def test_only_the_end_of_a_command_is_kept(self):
        """A log without end: memory never holds it."""
        code = 'import sys\nfor n in range(3000): sys.stdout.write(str(n % 10) * 9999 + chr(10))\nsys.stderr.write("why")'
        tracemalloc.start()
        (out, errors), sizes = shell.ends_of([sys.executable, '-c', code], 50_000)
        most = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        self.assertLess(most, 3_000_000)
        self.assertEqual((len(out), errors, sizes), (50_000, b'why', (30_000_000, 3)))
        self.assertTrue(out.endswith(b'9' * 9999 + b'\n'))

    def test_a_command_that_never_ends(self):
        with self.assertRaisesRegex(CommandFailed, 'no answer after 0.2 seconds'):
            shell.ends_of([sys.executable, '-c', 'import time; print("x", flush=True); time.sleep(60)'], 100, timeout=0.2)
        with self.assertRaisesRegex(CommandFailed, 'failed: last$'):
            shell.ends_of([sys.executable, '-c', 'import sys; sys.exit("first\\nlast")'], 100)
        with self.assertRaisesRegex(CommandFailed, 'is not installed'):
            shell.ends_of(['no-such-program'], 100)

    def test_a_hole_in_the_log(self):
        """What Docker does after a power cut: 32 messages since, and nothing at all for a number that reaches the hole."""
        def docker(since):
            def ends(command, limit):
                lines = int(command[command.index('--tail') + 1])
                asked.append(lines)
                out = b'' if lines > since else b'x' * lines
                return (out, b''), (len(out), 0)
            return mock.patch('sites.docker.ends_of', ends)
        for since, given, calls in ((32, 31, [500, 1, 250, 125, 62, 31, 31]), (1, 1, 11), (0, 0, [500, 1])):
            asked = []
            with self.subTest(since), docker(since):
                (out, _), sizes, hole = Docker().end_of_log('site-shop', 500, 1000)
                self.assertEqual((len(out), sizes, hole), (given, (given, 0), given > 0))
                self.assertEqual(asked if isinstance(calls, list) else len(asked), calls)

    def test_after_a_hole_the_end_of_a_value_is_hidden(self):
        value = 'first line of a key\nsecond line of a key\nend='
        out = b''.join(f'2026-01-31T09:45:0{n}.000000000Z {text}\n'.encode() for n, text in enumerate(['end=', 'GET /']))
        for hole in (False, True):
            lines, cut = applogs.shown((out, b''), (len(out), 0), applogs.shapes({value}), hole)
            self.assertEqual(('end=' in str(lines), cut), (not hole, hole))

    def test_what_docker_is_asked(self):
        """Never the whole log: --since alone would read all of it."""
        with mock.patch('sites.docker.ends_of', return_value=((b'read', b''), (4, 0))) as ends:
            self.assertEqual(Docker().end_of_log('site-shop', 500, 1000), ((b'read', b''), (4, 0), False))
        ends.assert_called_once_with(['docker', 'logs', '--timestamps', '--tail', '500', 'site-shop'], 1000)
        done = lambda code, out, errors: subprocess.CompletedProcess([], code, out, errors)  # noqa: E731
        for answer, found in ((done(1, '[{"Name": "/a1"}]', 'Error response from daemon: No such container: a2\n'), {'a1': {'Name': '/a1'}}),
                              (done(1, '[]\n', 'Error: No such container: a1\nError: No such container: a2\n'), {})):
            with mock.patch('sites.docker.subprocess.run', return_value=answer) as run:
                self.assertEqual(Docker().look(['a1', 'a2']), found)
            self.assertEqual(run.call_args[0][0], ['docker', 'container', 'inspect', 'a1', 'a2'])
        with mock.patch('sites.docker.subprocess.run', return_value=done(1, '', 'Cannot connect to the Docker daemon')), self.assertRaisesRegex(CommandFailed, 'Cannot connect'):
            Docker().look(['a1'])


class End(Followed):
    """The files leave with the last page."""

    def gone(self):
        self.assertFalse(self.file().exists())
        self.assertFalse(applogs.list_of(self.config).exists())

    def test_nobody_looks_any_more(self):
        self.watch()
        self.follow(lambda: self.assertTrue(self.file().exists()))
        self.gone()

    def test_the_time_of_a_request(self):
        self.watch()
        now = requests.now_ms()
        for later, there in ((applogs.HOLD - 5000, True), (applogs.HOLD + 1, False), (-applogs.HOLD * 9, False)):
            with mock.patch('sites.applogs.now_ms', lambda: now + later):
                self.assertEqual('shop' in applogs.wanted(self.config), there, later)

    def test_it_is_stopped(self):
        """systemctl stop, or a shutdown: cli.stop() raises this."""
        self.watch()

        def stop():
            raise SystemExit(143)
        with self.assertRaises(SystemExit):
            self.follow(stop)
        self.assertFalse(self.file().exists())

    def test_it_is_killed(self):
        """A process of its own, killed with no time to do anything. The timer looks every minute."""
        self.watch()
        child = os.fork()
        if not child:
            with contextlib.suppress(BaseException):
                applogs.follow(self.tools)
            os._exit(1)
        end = time.monotonic() + 20
        while not self.file().exists() and time.monotonic() < end:
            time.sleep(0.01)
        self.assertTrue(applogs.followed(self.config))
        os.kill(child, signal.SIGKILL)
        os.waitpid(child, 0)
        self.assertTrue(self.file().exists(), 'it had no time to remove it')
        self.assertFalse(applogs.followed(self.config))
        (self.file().parent / '.shop.json.x.tmp').write_text('half a file')
        now = requests.now_ms()
        self.allow()  # also when nothing is allowed any more
        with mock.patch('sites.applogs.now_ms', lambda: now + applogs.HOLD + 1), self.quiet():
            requests.watch(self.tools)
        self.gone()
        self.assertEqual(list(self.file().parent.iterdir()), [])

    def test_killed_while_a_page_looks(self):
        self.watch()
        self.watch()
        self.assertEqual(self.launched, ['logs', 'logs'], 'nothing follows: it is started again')

    def test_the_right_is_taken_away(self):
        self.watch()
        self.follow(lambda: self.allow('redeploy'), lambda: self.fail('it goes on'))
        self.gone()

    def test_a_config_that_cannot_be_read(self):
        self.watch()
        with self.assertRaises(Exception):
            self.follow(lambda: self.config.file.write_text('{'))
        self.assertFalse(self.file().exists())

    def test_a_preview_that_leaves(self):
        preview = self.preview()
        self.apps.put(preview.container, kept(b'preview\n'))
        self.watch('shop', 'pr-12')
        self.watch()
        self.follow(lambda: (self.assertEqual(self.read('shop__pr-12')['lines'][0]['text'], 'preview'), preview.state.rename(self.tmp / 'gone')),
                    lambda: self.assertEqual([f.name for f in self.file().parent.iterdir()], ['shop.json']))

    def test_a_preview_that_leaves_during_a_look(self):
        """Docker takes its time for the first log, and the second one is not there any more. The first one stays on the page."""
        for key in ('pr-12', 'pr-13'):
            last = self.preview(key)
            self.apps.put(last.container, kept(b'ready\n'))
            self.watch('shop', key)
        look = self.apps.look

        def slow(names):
            if last.state.exists():
                last.state.rename(self.tmp / 'gone')
            return look(names)
        self.apps.look = slow
        self.follow(lambda: self.assertEqual([f.name for f in self.file().parent.iterdir()], ['shop__pr-12.json']))

    def test_one_process_at_a_time(self):
        self.watch()

        def again():
            self.assertTrue(applogs.followed(self.config))
            applogs.follow(self.tools)  # returns at once
            self.watch()
            self.assertEqual(self.launched, ['logs'])
            self.assertTrue(self.file().exists())
        self.follow(again)

    def test_asked_while_it_leaves(self):
        """Between its last look at the list and its end, a page comes. Its request is kept, and the next pass starts the process again."""
        self.watch()
        wanted, asked = applogs.wanted, []

        def late(config):
            found = wanted(config)
            if not found and not asked:
                asked.append(1)
                store.write_json(applogs.list_of(config), {'shop': requests.now_ms() + 60_000})
            return found
        with mock.patch('sites.applogs.wanted', late):
            self.follow()
        self.assertEqual(asked, [1])
        self.assertFalse(applogs.followed(self.config))
        with self.quiet():
            requests.watch(self.tools)
        self.assertGreaterEqual(len(self.launched), 2)

    def test_it_leaves_before_systemd_stops_it(self):
        unit = (pathlib.Path(applogs.__file__).parent.parent / 'system/sites-requests@.service').read_text()
        self.assertLess(applogs.RUN + 600, int(re.search(r'^TimeoutStartSec=(\d+)$', unit, re.M)[1]))
        self.watch()
        clock = iter([0, 0, 1, 1, applogs.RUN + 1])
        with mock.patch('sites.applogs.time.monotonic', lambda: next(clock)):
            self.follow(lambda: None)
        self.assertEqual(sorted(applogs.wanted(self.config)), ['shop'], 'still wanted: another process takes it')

    def test_the_command(self):
        with mock.patch('sites.applogs.follow') as follow:
            self.assertEqual(cli.main(['requests', 'logs'], self.tools), 0)
        follow.assert_called_once_with(self.tools)


class Hidden(Followed):
    """The values of the env files, wherever Docker, the end of a read or a limit cuts them."""

    def assertHidden(self, texts, secret=SECRET, least=4):
        whole = '\n'.join(texts)
        for size in range(len(secret), least - 1, -1):
            for at in range(len(secret) - size + 1):
                self.assertNotIn(secret[at:at + size], whole)

    def test_between_two_pieces_of_a_long_line(self):
        for at in range(PIECE - len(SECRET) - 1, PIECE + 2):
            app = b'.' * at + SECRET.encode() + b'.\nnext\n'
            found = lines_of(kept(app), values={SECRET})
            self.assertEqual(found, ['.' * at + '***.', 'next'])

    def test_a_character_cut_between_two_pieces(self):
        value = 'pässwörd-é'
        for at in range(PIECE - 14, PIECE + 1):
            self.assertEqual(lines_of(kept(b'.' * at + value.encode() + b'\n'), values={value}), ['.' * at + '***'])

    def test_a_long_line_that_is_still_being_written(self):
        for at in range(PIECE - len(SECRET) - 1, PIECE + 1):
            app = b'first\n' + b'.' * at + SECRET.encode()
            self.assertEqual(lines_of(kept(app), values={SECRET}), ['first'])
            self.assertHidden(lines_of(kept(app, ended=True), values={SECRET}))

    def test_every_moment_of_a_log(self):
        """What is shown while it is written never holds a piece of a value, and what was shown stays."""
        app = b'start\nkey:\n' + KEY.encode() + b'\nend ab=\nbye\n'
        before = []
        for end in range(len(app) + 1):
            found = lines_of(kept(app[:end]), values={KEY})
            self.assertEqual(found[:len(before)], before)
            for piece in KEY.split('\n'):
                self.assertNotIn(piece, found)
            before = found
        self.assertEqual(before, ['start', 'key:', *['***'] * 5, 'end ab=', 'bye'])

    def test_where_the_read_starts(self):
        """--tail counts pieces: it can start with the second half of a line, or in the middle of a key."""
        for at in range(PIECE - len(SECRET) - 1, PIECE + 1):
            out = kept(b'.' * at + SECRET.encode() + b' tail\n' + b'x\n' * applogs.TAIL)
            second = out.index(when(0).encode(), 1)
            found = lines_of(out[second:], values={SECRET})
            self.assertHidden(found)
            self.assertEqual(set(found), {'x'})
        whole = kept(KEY.encode() + b'\n' + b'x\n' * applogs.TAIL)
        for n in range(5):
            self.assertEqual(set(lines_of(whole.split(b'\n', n)[n], values={KEY})), {'x'})

    def test_the_only_error_of_an_app_that_writes_a_lot(self):
        """The first line of an output may be the second half of one. It is whole when the other output has older lines, and stays."""
        out, errors = kept(b'GET /\n' * applogs.TAIL), ['Error: no table "carts"', '    at query (db.js:10)', '}']
        for values in ((), {KEY}, {KEY + '\n' * 9 + 'x' * 2000}):
            for n in (1, 3):
                found = lines_of(out, kept('\n'.join(errors[:n]).encode() + b'\n', at=300), values)
                self.assertEqual([line for line in found if line != 'GET /'], errors[:n])

    def test_where_both_outputs_start(self):
        """Docker cuts them at the same moment, each one maybe in the middle of a line, or of a key."""
        long = kept(b'.' * (PIECE - 9) + SECRET.encode() + b' tail\n')
        half, more = long[long.index(when(0).encode(), 1):], kept(b'x\n' * applogs.TAIL, at=2)
        self.assertEqual(set(lines_of(more, half + kept(b'y\n', at=9), {SECRET})), {'x', 'y'})
        self.assertEqual(set(lines_of(half + more, half.replace(when(0).encode(), when(1).encode()) + kept(b'y\n', at=9), {SECRET})), {'x', 'y'})
        # Both lines of the first output came before the end of the key.
        self.assertEqual(set(lines_of(more, kept(b'ab=\n-----END KEY-----\ny\n', at=9), {KEY})), {'x', 'y'})
        self.assertEqual(set(lines_of(more, kept(b'ab=\ny\n', at=9), {'the first line\nab='})), {'x', 'y'})
        # Here Docker gave the first half too, and only the end of the output was kept.
        late = half.replace(when(0).encode(), when(9).encode())
        self.assertEqual(set(lines_of(more, late + kept(b'y\n', at=10), {SECRET}, sizes=(len(more), applogs.READ + 1))), {'x', 'y'})

    def test_where_the_memory_starts(self):
        out = kept((SECRET.encode() + b' ' + b'.' * 700 + b'\n') * 800)
        for start in range(len(when(0)) + len(SECRET) + 3):
            found = lines_of(out[start:], values={SECRET}, sizes=(applogs.ROTATED, 0))
            self.assertHidden(found[:3])

    def test_where_a_line_is_cut(self):
        for at in range(applogs.LINE - len(SECRET) - 1, applogs.LINE + 2):
            self.apps.put('site-shop', kept(b'.' * at + SECRET.encode() + b'.' * 50 + b'\n'))
            self.config.site('shop').runtime_env.write_text(f'KEY={SECRET}\n')
            self.assertHidden([line['text'] for line in applogs.read(self.apps, self.config.site('shop'))[1]['lines']])

    def test_with_colors_and_characters_that_show_nothing(self):
        half = len(SECRET) // 2
        for between in ('\x1b[1m', '\u200b', '\x00', '\u202e', '\ufeff', '\u00ad', '\U000e0041', '\x1b\u200b'):
            app = f'{SECRET[:half]}{between}{SECRET[half:]}\n'.encode()
            self.assertEqual(lines_of(kept(app), values={SECRET}), ['***'], repr(between))
        odd = 'pass\u200bword\u202e-1234'
        self.assertEqual(lines_of(kept(f'it is {odd}\n'.encode()), values={odd}), ['it is ***'])

    def test_a_preview(self):
        """Its own values, those of production, and never the other way round without a reason."""
        preview = self.preview(env='TOKEN=only-in-previews\n')
        self.config.site('shop').runtime_env.write_text(f'KEY={SECRET}\n')
        self.apps.put(preview.container, kept(f'only-in-previews\nand {SECRET}\n'.encode()))
        self.watch('shop', 'pr-12')
        self.assertEqual(self.texts('shop__pr-12'), ['***', 'and ***'])

    def test_what_the_container_was_started_with(self):
        """`sites env edit` has just written the new values, and the old version still runs."""
        site = self.config.site('shop')
        site.runtime_env.write_text('TOKEN=the-new-value\nMODE=production\n')
        self.apps.put('site-shop', kept(b'the-old-value the-new-value in-compose v24.1.0 production\n'),
                      env=['TOKEN=the-old-value', 'API_SECRET=in-compose', 'NODE_VERSION=v24.1.0', 'NEXT_PUBLIC_KEY=v24.1.0'])
        self.watch()
        self.assertEqual(self.texts(), ['*** *** *** v24.1.0 ***'])

    def test_a_variable_that_was_taken_out(self):
        """The version that still runs has it, and no file names it any more."""
        self.config.site('shop').runtime_env.write_text('')
        self.apps.put('site-shop', kept(b'bob@mail.example.com at /usr/local/bundle in production, see https://www.example.com\n'),
                      env=['SMTP_LOGIN=bob@mail.example.com', 'GEM_HOME=/usr/local/bundle', 'NODE_ENV=production', 'NEXT_PUBLIC_SITE=https://www.example.com'])
        self.watch()
        self.assertEqual(self.texts(), ['*** at /usr/local/bundle in production, see https://www.example.com'])

    def test_a_value_changed_while_a_page_looks(self):
        """The text is the same, the values are not."""
        site = self.config.site('shop')
        self.apps.put('site-shop', kept(b'the-new-value\n'))
        self.watch()
        texts = []
        self.follow(lambda: (texts.append(self.read()['lines'][0]['text']), site.runtime_env.write_text('TOKEN=the-new-value\n')),
                    lambda: texts.append(self.read()['lines'][0]['text']))
        self.assertEqual(texts, ['the-new-value', '***'])

    def test_what_docker_answers(self):
        self.config.site('shop').runtime_env.write_text(f'KEY={SECRET}\n')
        self.apps.put('site-shop', CommandFailed(['docker', 'logs'], f'Error: {SECRET}'))
        self.watch()
        self.assertEqual(self.shown()['message'], 'docker failed: Error: ***')
        self.apps.put('site-shop', CommandFailed(['docker', 'logs'], f'{when(1)} half of a line'))
        self.watch()
        self.assertEqual(self.shown()['message'], 'docker logs stopped before its end')


class Hostile(Followed):
    def test_only_text(self):
        app = '\x1b]0;title\x07\x1b[2Jred\x1b[0m\tend\x07\r\n<img src=x onerror=alert(1)>\nabc\u202egnp.exe\u2066\u200f\nprogress 1\rprogress 2\r\nx\u2028y\n\udcff\x9b31m\n'
        found = lines_of(kept(app.encode('utf8', 'surrogatepass')))
        self.assertEqual(found[:5], ['red\tend', '<img src=x onerror=alert(1)>', 'abcgnp.exe', 'progress 1 progress 2', 'x y'])
        self.assertNotRegex(''.join(found), '[\x00-\x08\x0a-\x1f\x7f-\x9f\u061c\u200b-\u200f\u2028-\u202e\u2066-\u2069]')

    def test_a_time_that_the_app_writes(self):
        """It cannot take a line away, nor write in the past."""
        early, late = '2020-01-01T00:00:00.000000000Z', '2030-01-01T00:00:00.000000000Z'
        found, _ = applogs.shown((kept(f'at {early} it was\nand {late} it will be\n'.encode()), b''), (0, 0), [])
        self.assertEqual(found, [(when(0), f'at {early} it was'), (when(1), 'and '), (late, 'it will be')])

    def test_an_app_that_stops_in_the_middle_of_a_line(self):
        """Then starts again: Docker gives the next line right after."""
        out = kept(b'Error: no database', ended=True) + kept(b'starting\n', at=5)
        found, _ = applogs.shown((out, b''), (0, 0), [])
        self.assertEqual(found, [(when(0), 'Error: no database'), (when(5), 'starting')])

    def test_bytes_that_are_not_text(self):
        self.assertEqual(lines_of(kept(b'\xff\xfe ok\n')), ['\ufffd\ufffd ok'])

    def test_a_search_that_would_never_end(self):
        app = b'2026-12-23T10:00:00.00000000' * 30_000 + b'\n' + b'\x1b[' * 100_000 + b'\n' + b'\x1b]' * 100_000 + b'\n'
        started = time.monotonic()
        lines_of(kept(app), values={SECRET, KEY, 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaab'})
        self.assertLess(time.monotonic() - started, 10)


class States(Followed):
    def test_what_the_container_does(self):
        for state, said in (({}, 'running'), ({'Running': False}, 'stopped'), ({'Restarting': True}, 'restarting'), ({'Paused': True}, 'stopped')):
            self.apps.put('site-shop', kept(b'last words\n'), **state)
            self.watch()
            found = self.shown()
            self.assertEqual((found['status'], found['lines'][0]['text']), (said, 'last words'))
        self.apps.there.clear()
        self.watch()
        found = self.shown()
        self.assertEqual((found['status'], found['lines'], found['message']), ('absent', [], None))

    def test_docker_does_not_answer(self):
        self.apps.breaks = 'Cannot connect to the Docker daemon'
        self.watch()
        found = self.shown()
        self.assertEqual((found['status'], found['message']), ('unknown', 'docker failed: Cannot connect to the Docker daemon'))

    def test_a_log_that_docker_cannot_read(self):
        self.apps.put('site-shop', CommandFailed(['docker', 'logs'], 'Error response from daemon: configured logging driver does not support reading'))
        self.watch()
        found = self.shown()
        self.assertEqual(found['status'], 'running')
        self.assertIn('does not support reading', found['message'])

    def test_replaced_between_two_questions(self):
        self.apps.put('site-shop', CommandFailed(['docker', 'logs'], 'Error response from daemon: No such container: site-shop'))
        self.watch()
        found = self.shown()
        self.assertEqual((found['status'], found['message']), ('absent', None))


class Copies(Followed):
    settings = {'copies': 2}

    def setUp(self):
        cpus = mock.patch('os.cpu_count', return_value=8)  # the config refuses more copies than CPUs
        cpus.start()
        self.addCleanup(cpus.stop)
        super().setUp()

    def group(self):
        return self.config.site('shop').group_names('a')

    def test_in_the_order_of_time(self):
        first, second = self.group()
        self.assertEqual((first, second), ('copy-shop-a1', 'copy-shop-a2'))
        self.apps.put(first, kept(b'one\nthree\n') .replace(when(1).encode(), when(3).encode()), kept(b'four\n', at=4))
        self.apps.put(second, kept(b'two\n', at=2), Running=False)
        self.watch()
        found = self.shown()
        self.assertEqual([(line['copy'], line['text']) for line in found['lines']], [('a1', 'one'), ('a2', 'two'), ('a1', 'three'), ('a1', 'four')])
        self.assertEqual((found['status'], found['copies']), ('running', [{'name': 'a1', 'status': 'running'}, {'name': 'a2', 'status': 'stopped'}]))

    def test_one_that_writes_a_lot(self):
        """Before its first line that was read, the other one alone would tell only half of what happened."""
        first, second = self.group()
        self.apps.put(second, kept(b'quiet\n' * 10, at=5) + kept(b'late\n', at=1190))
        self.apps.put(first, kept(b'busy\n' * applogs.TAIL, at=1000))
        self.watch()
        found = self.shown()
        self.assertTrue(found['cut'])
        self.assertEqual({line['text'] for line in found['lines']}, {'busy', 'late'})


if __name__ == '__main__':
    unittest.main()
