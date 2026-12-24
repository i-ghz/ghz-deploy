"""`sites backup`: what goes in, what an app can do to the program that reads its files as root, and what stays when it fails."""
import contextlib
import errno
import io
import itertools
import json
import os
import pathlib
import re
import shlex
import shutil
import socket
import sqlite3
import struct
import subprocess
import sys
import tarfile
import time
import unittest
from unittest import mock

from backups import DATA, SECRET, BackupCase
from sites import alerts, backup, cli, config as settings, events, sqlitecopy
from sites.errors import StepFailed, UserError
from sites.shell import CommandFailed

FOREVER = 1 << 60


class Made(BackupCase):
    def make(self, server):
        """What is in the backup that this makes: {name: (line, content)}."""
        self.said = backup.make(server.config, server.docker)
        return self.computer.opens(self.said['file'], self.base)

    def fails(self, server, why, kind=StepFailed):
        with self.assertRaises(kind) as caught:
            backup.make(server.config, server.docker)
        self.assertRegex(str(caught.exception), why)
        self.assertEqual([f.name for f in server.config.backups_folder.glob('.*')], [])


class WhatGoesIn(Made):
    def test_what_a_server_would_lose(self):
        extra = self.base / 'dashboard'
        extra.mkdir()
        (extra / 'visits').write_bytes(b'visits')
        server = self.shop(backups={'also': [str(extra), str(extra / 'visits')]})
        (server.config.folder / 'keys').mkdir()
        (server.config.folder / 'keys/shop').write_text('a deploy key')
        (server.config.routes_folder / 'mine.yml').write_text('a route')
        found = self.make(server)
        for name, content in {'etc/config.json': server.config.file.read_bytes(), 'etc/keys/shop': b'a deploy key', 'etc/backup-key.asc': None, 'sites/shop/runtime.env': f'TOKEN={SECRET}\n'.encode(),
                              'sites/shop/data/photo.jpg': b'a photo', 'volumes/shop_data/orders.txt': DATA, 'routes/mine.yml': b'a route', 'also/0/visits': b'visits', 'also/1': b'visits',
                              'state/shop/history.json': None, 'state/shop/state.json': None}.items():
            self.assertIn(name, found)
            if content is not None:
                self.assertEqual(found[name][1], content, name)
        self.assertFalse([name for name in found if 'gnupg' in name or 'repo.git' in name or 'lock' in name or 'backups' in name], 'what can be made again stays out')
        self.assertEqual((list(found)[0], list(found)[-1]), ('about.json', 'end.json'))
        about = json.loads(found['about.json'][1])
        self.assertEqual((about['server'], about['sites']['shop']['volumes'], about['also'][0]), ('test server', {'shop_data': 'data'}, str(extra)))
        self.assertEqual(found['sites/shop/runtime.env'][0].mode, 0o600)

    def test_nothing_in_clear(self):
        server = self.shop()
        (server.data() / 'large').write_bytes(SECRET.encode() * 100_000)
        self.make(server)
        file = pathlib.Path(self.said['file'])
        self.assertNotIn(SECRET.encode(), file.read_bytes())
        self.assertEqual((file.stat().st_mode & 0o777, file.parent.stat().st_mode & 0o777), (0o600, 0o700))
        self.assertEqual([f.name for f in file.parent.iterdir()], [file.name])

    def test_what_is_left_out(self):
        cache = self.base / 'old/opt/sites/shop/cache'
        server = self.shop(backups={'without': ['shop_logs', str(cache)]})
        cache.mkdir()
        (cache / 'x').write_text('x')
        server.docker.of['shop']['shop_logs'] = 'logs'
        server.docker.make_volume(None, 'shop_logs', 'logs')
        found = self.make(server)
        self.assertFalse([name for name in found if 'cache' in name or 'shop_logs' in name])
        server.save(backups={'without': [str(server.config.routes_folder)]})
        self.assertNotIn('routes', self.make(server))

    def test_what_is_missing_is_said(self):
        server = self.shop()
        server.docker.outside, server.docker.unnamed = ['/srv/shop', '/var/run/docker.sock', '/run/x', '/proc'], ['/var/lib/data', '/x\x1b]52;c;cm0=\x07\n']
        (server.data() / 'PG_VERSION').write_text('16')
        self.make(server)
        said = '\n'.join(self.said['look'])
        self.assertEqual(said.count('shop writes in'), 1, 'a socket is not a file to copy')
        for part in ('shop writes in /srv/shop', 'backups.also', 'shop keeps /var/lib/data in a volume without a name', 'Postgres'):
            self.assertIn(part, said)
        self.assertNotIn('\x1b', said, 'a VOLUME line of a Dockerfile is the word of a repo')
        server.save(backups={'also': ['/srv']})
        self.assertNotIn('/srv/shop', str(backup.content(server.config, server.docker)[2]))

    def test_a_volume_that_is_elsewhere(self):
        server = self.shop()
        real = server.docker.volume
        for change in ({'Driver': 'nfs'}, {'Options': {'device': ':/export', 'type': 'nfs'}}):
            server.docker.volume = lambda name: {**real(name), **change}
            _, roots, look = backup.content(server.config, server.docker)
            self.assertNotIn('volumes/shop_data', [root.name for root in roots])
            self.assertIn('somewhere else', look[0])

    def test_half_a_backup_is_a_failure(self):
        """It would take the place of a good one, and nobody would know before the day it is needed."""
        server = self.shop(backups={'also': [str(self.base / 'not-mounted')]})
        self.fails(server, 'not-mounted does not exist')
        server.save(backups={})
        with mock.patch.object(server.docker, 'volumes', side_effect=CommandFailed(['docker'], f'invalid line TOKEN={SECRET}')), self.assertRaises(StepFailed) as caught:
            backup.make(server.config, server.docker)
        self.assertIn('the volumes of shop cannot be read', str(caught.exception))
        self.assertNotIn(SECRET, str(caught.exception))
        real, volume = os.scandir, server.data().stat().st_ino

        def broken_disk(folder):
            if isinstance(folder, int) and os.fstat(folder).st_ino == volume:
                raise OSError(5, 'Input/output error')
            return real(folder)
        with mock.patch.object(backup.os, 'scandir', broken_disk):
            self.fails(server, f'{server.data()} cannot be read: Input/output error')

    def test_the_settings(self):
        for wrong in ({'keep': 0}, {'also': ['data']}, {'also': ['/']}, {'also': ['/proc/1']}, {'also': ['/srv/../etc']}, {'without': ['-rf']}, {'every': 'day'}):
            with self.subTest(wrong), self.assertRaises(UserError):
                settings.Config({'backups': wrong})
        self.assertFalse(settings.Config({}).backups['auto'], 'off until a person turns it on')


class Hostile(Made):
    """An app that someone took over chooses every name, every link and every file of its volume."""

    def test_links_pipes_and_sockets(self):
        server = self.shop()
        secret = self.base / 'shadow'
        secret.write_text('root:made-up')
        data = server.data()
        (data / 'shadow').symlink_to(secret)
        (data / 'etc').symlink_to(self.base)
        os.mkfifo(data / 'pipe')
        with contextlib.closing(socket.socket(socket.AF_UNIX)) as s:
            here = os.open('.', os.O_RDONLY)
            os.chdir(data)  # the path of a socket must be short
            try:
                s.bind('socket')
            finally:
                os.fchdir(here)
                os.close(here)
            found = self.make(server)
        self.assertEqual((found['volumes/shop_data/shadow'][0].linkname, found['volumes/shop_data/shadow'][0].issym()), (str(secret), True))
        self.assertFalse([name for name in found if name.startswith('volumes/shop_data/etc/') or 'pipe' in name or 'socket' in name])
        self.assertFalse([name for name, (_, content) in found.items() if content and b'root:made-up' in content])

    def test_only_what_was_listed_is_opened(self):
        """Between the list and the opening, the app puts something else under the same name."""
        folder = self.base / 'data'
        folder.mkdir()
        (folder / 'file').write_text('listed')
        (self.base / 'secret').write_text('secret')
        here = os.open(folder, os.O_RDONLY)
        self.addCleanup(os.close, here)
        listed = os.stat('file', dir_fd=here, follow_symlinks=False)
        os.close(backup.opened(here, 'file', listed))

        def change(make):
            (folder / 'file').unlink()
            make(folder / 'file')
            return backup.opened(here, 'file', listed)
        (folder / 'keep').hardlink_to(folder / 'file')  # so that its number is not given to the next file
        self.assertIsNone(change(lambda f: f.write_text('another file')))
        self.assertIsNone(change(lambda f: f.hardlink_to(self.base / 'secret')))
        start = time.monotonic()
        self.assertIsNone(change(os.mkfifo))
        self.assertLess(time.monotonic() - start, 5, 'a pipe must not make it wait')
        with contextlib.nullcontext() if backup.O_PATH else self.assertRaises(OSError):  # O_PATH opens the link itself, and sees that it is not a file
            self.assertIsNone(change(lambda f: f.symlink_to(self.base / 'secret')))

    def test_the_way_of_linux(self):
        """The name is looked at without being opened, then what was looked at is opened. /dev/fd stands for /proc/self/fd, which a Mac does not have."""
        (self.base / 'file').write_text('listed')
        os.mkfifo(self.base / 'pipe')
        here = os.open(self.base, os.O_RDONLY)
        self.addCleanup(os.close, here)
        listed = {name: os.stat(name, dir_fd=here, follow_symlinks=False) for name in ('file', 'pipe')}
        with mock.patch.multiple(backup, O_PATH=getattr(os, 'O_PATH', backup.READ), OPEN_FILES='/dev/fd'):
            before = len(os.listdir('/dev/fd'))
            with os.fdopen(backup.opened(here, 'file', listed['file'])) as f:
                self.assertEqual(f.read(), 'listed')
            self.assertIsNone(backup.opened(here, 'pipe', listed['pipe']))
            self.assertIsNone(backup.opened(here, 'pipe', listed['file']))
            self.assertEqual(len(os.listdir('/dev/fd')), before, 'nothing stays open')

    def test_a_folder_replaced_by_a_link(self):
        server = self.shop()
        (server.data() / 'in').mkdir()
        (self.base / 'private').mkdir()
        (self.base / 'private/secret').write_text('secret')
        real, times = os.open, []

        def swapped(path, flags, *args, **kw):
            times.append(path)
            if path == 'in' and times.count('in') == 2:  # the first time, only the sizes are read
                with contextlib.suppress(OSError):
                    (server.data() / 'in').rmdir()
                    (server.data() / 'in').symlink_to(self.base / 'private')
            return real(path, flags, *args, **kw)
        with mock.patch.object(backup.os, 'open', swapped):
            found = self.make(server)
        self.assertFalse([name for name in found if 'secret' in name])
        self.assertIn('disappeared', str(self.said['changed']))

    def test_a_link_in_place_of_what_is_left_out(self):
        """The dashboard owns /opt/dashboard/data, and `backups.without` names a folder in it. A link there would leave out whatever it leads to, in silence."""
        server = self.shop()
        home = self.base / 'dashboard'
        (home / 'data/before').mkdir(parents=True)
        (home / 'data/before/analytics.db').write_text('a copy')
        server.save(backups={'also': [str(home)], 'without': [str(home / 'data/before')]})
        self.assertNotIn('also/0/data/before', self.make(server))
        self.assertEqual(self.said['look'], [])
        shutil.rmtree(home / 'data')
        site = server.config.site('shop').folder
        for link, victim in ((home / 'data/before', server.config.folder), (home / 'data/before', server.data()), (home / 'data', site.parent)):
            with self.subTest(victim.name):
                if link.parent.name == 'data':
                    link.parent.mkdir(exist_ok=True)
                server.save(backups={'also': [str(home)], 'without': [str(home / 'data' / ('before' if link.name == 'before' else 'shop'))]})
                link.symlink_to(victim)
                found = self.make(server)
                link.unlink()
                if link.parent.name == 'data':
                    link.parent.rmdir()
                self.assertEqual([name for name in ('etc/config.json', 'volumes/shop_data/orders.txt', 'sites/shop/runtime.env') if name not in found], [])
                self.assertIn('is a link, or goes through one', str(self.said['look']))

    def test_names(self):
        """Line breaks, codes for a terminal, bytes that are no text, very long and very deep."""
        server = self.shop()
        names = ['two\nlines', '\x1b[31mred', 'n' * 250, 'été', ' ', '-rf', '%s{0}']
        for name in names:
            (server.data() / name).write_text(name)
        deep = server.data()
        for _ in range(backup.DEEPEST + 5):
            deep = deep / 'd'
            deep.mkdir()
        (deep / 'file').write_text('far')
        found = self.make(server)
        for name in names:
            self.assertEqual(found[f'volumes/shop_data/{name}'][1].decode(), name)
        self.assertFalse([name for name in found if name.endswith('/file')])
        self.assertIn('too deep', str(self.said['look']))
        self.assertEqual(backup.shown('a\nb\x1b[31mc\u2028d'), 'a bc d')

    def test_bytes_that_are_no_text(self):
        if sys.platform == 'darwin':
            self.skipTest('a Mac refuses such a name')
        server = self.shop()
        name = os.fsdecode(b'caf\xe9')
        (server.data() / name).write_text('x')
        self.assertIn(f'volumes/shop_data/{name}', self.make(server))

    def test_what_is_said_has_an_end(self):
        said = backup.Said()
        for n in range(1000):
            said.add(str(n))
        self.assertEqual((len(said.all()), said.all()[-1]), (backup.Said.MOST + 1, 'and 980 more'))

    def test_too_many_files(self):
        server = self.shop()
        for n in range(100):
            (server.data() / str(n)).touch()
        with mock.patch.object(backup, 'MOST_FILES', 80):
            self.fails(server, 'more than 80 files, most of them in volumes/shop_data')

    def test_too_many_names(self):
        """They are remembered while their folder is read."""
        server = self.shop()
        for n in range(100):
            (server.data() / str(n)).touch()
        with mock.patch.object(backup, 'MOST_NAMES', 80):
            self.fails(server, 'more than 80 files in one folder, volumes/shop_data')

    def test_a_file_that_its_app_keeps_for_itself(self):
        """With a lease (fcntl), which needs no right, opening the file fails for a while. The other files and the other sites go on."""
        server = self.shop()
        (server.data() / 'leased').write_text('x')
        real = os.open

        def lease(path, flags, *args, **kw):
            if path == 'leased':
                raise BlockingIOError(errno.EAGAIN, 'Resource temporarily unavailable')
            return real(path, flags, *args, **kw)
        with mock.patch.object(backup.os, 'open', lease):
            found = self.make(server)
        self.assertEqual(found['volumes/shop_data/orders.txt'][1], DATA)
        self.assertIn('volumes/shop_data/leased: its app keeps everyone else from opening it', self.said['look'][0])

    def names(self, server):
        """Every name, as often as the archive has it."""
        with self.quiet():
            self.said = backup.make(server.config, server.docker)
        with tarfile.open(fileobj=io.BytesIO(self.computer.gpg('--decrypt', self.said['file']).stdout)) as tar:
            return tar.getnames()

    def test_never_the_same_name_twice(self):
        """`sites restore` refuses such an archive: one app would be enough to lose the backups of every site."""
        server = self.shop()
        (server.data() / 'in').mkdir()
        (server.data() / 'in/file').write_text('x')
        for n in 'ab':
            (server.data() / f'{n}.db').write_bytes(backup.SQLITE + b'\xff' * 5000)
            (server.data() / f'{n}.db-wal').write_bytes(b'wal')
        real, base = os.scandir, backup.Archive.base

        @contextlib.contextmanager
        def again(folder):
            """XFS and Btrfs list a file once more when it was replaced meanwhile."""
            with real(folder) as entries:
                found = sorted(entries, key=lambda entry: entry.name, reverse=backwards)
            yield [*found, *found]

        def changed(archive, data, here, name, *args):
            """Once its base was read, the app makes it something else: is its -wal still beside a base?"""
            base(archive, data, here, name, *args)
            (server.data() / name).write_bytes(b'not a base')
        for backwards in (False, True):
            with self.subTest(backwards=backwards), mock.patch.object(backup.os, 'scandir', again), mock.patch.object(backup.Archive, 'base', changed):
                names = self.names(server)
                self.assertEqual(len(names), len(set(names)))
                self.assertLessEqual({f'volumes/shop_data/{name}' for name in ('in/file', 'a.db', 'a.db-wal', 'b.db', 'b.db-wal')}, set(names))

    def test_no_program_with_the_rights_of_its_owner(self):
        """They are kept as they are: `sites restore` takes these rights away, whoever made the file."""
        server = self.shop()
        (server.data() / 'tool').write_text('x')
        (server.data() / 'tool').chmod(0o4755)
        self.assertEqual(self.make(server)['volumes/shop_data/tool'][0].mode & 0o777, 0o755)


class Changing(Made):
    """The sites go on while they are copied."""

    def test_a_file_that_becomes_shorter(self):
        server = self.shop()
        large = server.data() / 'large'
        large.write_bytes(b'x' * (3 * backup.CHUNK))
        (server.data() / 'z-after').write_text('after')
        real = backup.Exactly.read

        def cut(reader, count):
            os.truncate(large, backup.CHUNK)
            return real(reader, count)
        with mock.patch.object(backup.Exactly, 'read', cut):
            found = self.make(server)
        info, content = found['volumes/shop_data/large']
        self.assertEqual((info.size, content.rstrip(b'\0')), (3 * backup.CHUNK, b'x' * backup.CHUNK))
        self.assertEqual(found['volumes/shop_data/z-after'][1], b'after', 'what follows is read at the right place')
        self.assertEqual(self.said['changed'], ['volumes/shop_data/large changed while it was read'])

    def test_a_file_that_grows(self):
        server = self.shop()
        for name, count in (('small', 10), ('large', 2 * backup.CHUNK)):
            (server.data() / name).write_bytes(b'x' * count)
        real = os.pread

        def grow(file, *args):
            with open(server.data() / 'small', 'ab') as f:
                f.write(b'more')
            return real(file, *args)
        with mock.patch.object(backup.os, 'pread', grow):
            found = self.make(server)
        self.assertGreater(len(found['volumes/shop_data/small'][1]), 10)
        self.assertEqual(self.said['changed'], ['volumes/shop_data/small changed while it was read'])

    def test_a_file_that_disappears(self):
        server = self.shop()
        for n in range(5):
            (server.data() / f'session-{n}').write_text('x')
        real = backup.Archive.entry

        def gone(archive, here, name, *args):
            if archive.tar and name.startswith('session'):
                (server.data() / name).unlink()
            return real(archive, here, name, *args)
        with mock.patch.object(backup.Archive, 'entry', gone):
            found = self.make(server)
        self.assertIn('volumes/shop_data/orders.txt', found)
        self.assertEqual(len(self.said['changed']), 5)
        self.assertIn('disappeared while it was read', self.said['changed'][0])

    def test_memory_stays_flat(self):
        """tarfile remembers each file it wrote: with ten million of them, gigabytes."""
        server = self.shop()
        for n in range(50):
            (server.data() / str(n)).touch()
        kept, real = [], backup.Archive.put

        def put(archive, *args, **kw):
            real(archive, *args, **kw)
            kept.append(len(archive.tar.members) if archive.tar else 0)
        with mock.patch.object(backup.Archive, 'put', put):
            self.make(server)
        self.assertEqual(max(kept), 0)


WRITER = '''
import sqlite3, sys, time
base = sqlite3.connect(sys.argv[1], isolation_level=None, timeout=30)
base.execute(f"pragma journal_mode={sys.argv[2]}")
n = 0
while True:
    n += 1
    base.execute("begin immediate")
    base.execute("insert into t values (?, 'in')", (n,))
    base.execute("insert into t values (?, 'out')", (n,))
    base.execute("commit")
    if n == 5:
        print("writing", flush=True)
    time.sleep(0.001)
'''


KILLED = '''
import os, sqlite3, sys
base = sqlite3.connect(sys.argv[1], isolation_level=None)
base.execute("pragma cache_size=5")
if sys.argv[2] == "wal":
    for n in range(1, 501):
        base.execute("insert into t values (?, 'in'), (?, 'out')", (n, n))
else:
    base.execute("begin")
    for n in range(50_000):
        base.execute("insert into t values (?, 'in')", (n,))
os.kill(os.getpid(), 9)
'''


class Sqlite(Made):
    def base_of(self, server, name='app', mode='wal', rows=0):
        file = server.data() / name
        base = sqlite3.connect(file, isolation_level=None)
        base.execute(f'pragma journal_mode={mode}')
        base.execute('create table t (n, what)')
        base.execute('begin')
        base.executemany('insert into t values (?, ?)', ((n, what) for n in range(-rows, 0) for what in ('in', 'out')))
        base.execute('commit')
        base.close()
        return file

    def whole(self, content):
        file = self.base / 'copy.db'
        file.write_bytes(content)
        with contextlib.closing(sqlite3.connect(file)) as base:
            self.assertEqual(base.execute('pragma integrity_check').fetchone()[0], 'ok')
            both, pairs = base.execute("select count(*), count(distinct n) from t").fetchone()
        self.assertEqual(both, 2 * pairs, 'no transaction was cut in two')
        return pairs

    def test_an_app_writes_during_the_copy(self):
        """In a process of its own, as an app does. Its transactions are never cut, and it never fails."""
        for mode in ('wal', 'delete'):
            with self.subTest(mode):
                server = self.shop(mode)
                file = self.base_of(server, mode=mode, rows=100_000)  # no name says that it is a base
                writer = subprocess.Popen([sys.executable, '-c', WRITER, str(file), mode], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                try:
                    self.assertEqual(writer.stdout.readline().strip(), 'writing')
                    with contextlib.closing(sqlite3.connect(file, timeout=30)) as base:
                        before = base.execute('select max(n) from t').fetchone()[0]
                    found = self.make(server)
                    time.sleep(0.05)
                    self.assertIsNone(writer.poll(), 'the app goes on')
                finally:
                    writer.kill()
                    _, wrong = writer.communicate()
                self.assertEqual(wrong, '')
                self.assertGreaterEqual(self.whole(found['volumes/shop_data/app'][1]), 100_000 + before)
                self.assertEqual(self.said['look'], [])
                self.assertFalse([name for name in found if name.endswith(backup.SIDES)], 'next to the copy, they would spoil it')

    def test_what_is_only_in_the_wal(self):
        server = self.shop()
        file = self.base_of(server)
        with contextlib.closing(sqlite3.connect(file, isolation_level=None)) as base:
            base.execute("insert into t values (1, 'in'), (1, 'out')")
            self.assertGreater((server.data() / 'app-wal').stat().st_size, 0)
            self.assertEqual(self.whole(self.make(server)['volumes/shop_data/app'][1]), 1)

    def test_a_large_base_a_little_at_a_time(self):
        server = self.shop()
        file = self.base_of(server, mode='delete', rows=50_000)
        steps, copy = [], self.base / 'copy'
        real = sqlitecopy.patiently

        def seen():
            watch = real()
            return lambda *args: (steps.append(args), watch(*args))
        folder = os.open(file.parent, os.O_RDONLY)
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        with mock.patch.object(sqlitecopy, 'SMALL', 0), mock.patch.object(sqlitecopy, 'PAGES', 50), mock.patch.object(sqlitecopy, 'patiently', seen), mock.patch.object(sqlitecopy, 'limits'), self.quiet():
            sqlitecopy.main(folder, 'app', os.getuid(), os.getgid(), str(copy), 10 ** 9, 60)
        self.assertGreater(len(steps), 5)
        self.assertEqual(self.whole(copy.read_bytes()), 50_000)

    def test_an_app_that_never_stops_writing(self):
        watch = sqlitecopy.patiently()
        with self.assertRaises(sqlitecopy.Again):
            for _ in range(sqlitecopy.RESTARTS + 2):
                watch(0, 100, 100)
                watch(0, 50, 100)

    def test_a_base_that_does_not_open(self):
        """Its files are copied as they are, and it is said."""
        server = self.shop()
        broken = backup.SQLITE + b'\xff' * 5000
        (server.data() / 'broken.db').write_bytes(broken)
        for side in ('-wal', '-shm'):
            (server.data() / f'broken.db{side}').write_bytes(b'wal')
        (server.data() / ('n' * 255)).write_bytes(broken)  # no name is left for what SQLite would put next to it
        found = self.make(server)
        self.assertIn(f'volumes/shop_data/{"n" * 255}', found)
        self.assertNotIn('volumes/shop_data/broken.db-shm', found)
        self.assertEqual((found['volumes/shop_data/broken.db'][1], found['volumes/shop_data/broken.db-wal'][1]), (broken, b'wal'))
        self.assertIn('volumes/shop_data/broken.db: this SQLite base could not be copied as one', str(self.said['look']))

    def test_the_files_of_the_app_do_not_change(self):
        """An app that was killed left a -wal, or a -journal. What they hold is for the app to put in its base, or to undo."""
        for mode, side in (('wal', '-wal'), ('delete', '-journal')):
            with self.subTest(mode):
                server = self.shop(mode)
                file = self.base_of(server, mode=mode, rows=5000)
                subprocess.run([sys.executable, '-c', KILLED, str(file), mode])
                files = file, server.data() / f'app{side}'
                before = [f.read_bytes() for f in files]
                self.assertTrue(all(before))
                found = self.make(server)
                self.assertEqual([f.read_bytes() for f in files], before)
                if mode == 'wal':
                    self.assertEqual(self.whole(found['volumes/shop_data/app'][1]), 5500)
                elif self.said['look']:  # the two files together are the base: SQLite undoes the rest when the app opens it. The SQLite of a Mac has undone it by itself
                    self.assertEqual([found[f'volumes/shop_data/app{end}'][1] for end in ('', side)], before)

    def test_a_base_that_stays_locked(self):
        server = self.shop()
        file = self.base_of(server, mode='delete')
        with contextlib.closing(sqlite3.connect(file, isolation_level=None)) as app:
            app.execute('begin exclusive')
            real = subprocess.Popen
            with mock.patch.object(backup.subprocess, 'Popen', lambda args, **kw: real([*args[:-1], '1'] if str(backup.COPIER) in args else args, **kw)):
                found = self.make(server)
        self.assertIn('an app keeps it locked', self.said['look'][0])
        self.assertIn('volumes/shop_data/app', found)

    def test_a_wal_that_lies(self):
        """A -wal says how many pages its base has. A few bytes that say 200 MB must not write them: with 200 TB, the disk is full in a minute."""
        server = self.shop()
        file, wal = self.base_of(server), server.data() / 'app-wal'
        with contextlib.closing(sqlite3.connect(file, isolation_level=None)) as base:
            base.execute('insert into t values (1, 1)')
            main, lie = bytearray(file.read_bytes()), bytearray(wal.read_bytes())
        order, page = '>II' if lie[3] & 1 else '<II', struct.unpack('>I', lie[8:12])[0]
        a, b = struct.unpack('>II', lie[24:32])
        for start in range(32, len(lie), 24 + page):
            struct.pack_into('>I', lie, start + 4, 200 * 1024 ** 2 // page)
            for x, y in struct.iter_unpack(order, lie[start:start + 8] + lie[start + 24:start + 24 + page]):
                a = (a + x + b) % 2 ** 32
                b = (b + y + a) % 2 ** 32
            struct.pack_into('>II', lie, start + 16, a, b)
        main[95] ^= 1  # so that the size in its own header does not count
        file.write_bytes(main)
        wal.write_bytes(lie)
        with contextlib.closing(sqlite3.connect(file)) as base:
            self.assertEqual(base.execute('pragma page_count').fetchone()[0] * page, 200 * 1024 ** 2, 'SQLite believes it')
        wal.write_bytes(lie)
        file.write_bytes(main)
        found = self.make(server)
        self.assertEqual((found['volumes/shop_data/app'][1], found['volumes/shop_data/app-wal'][1]), (main, lie))
        self.assertIn('volumes/shop_data/app: this SQLite base could not be copied as one', self.said['look'][0])

    def test_its_schema_is_never_read(self):
        """An app writes what it wants in it: SQL that this SQLite does not know, or enough to take all the memory of the server."""
        server = self.shop()
        file = self.base_of(server, mode='delete', rows=5)
        content = file.read_bytes().replace(b'CREATE TABLE', b'CREATE THING')
        file.write_bytes(content)
        with contextlib.closing(sqlite3.connect(file)) as base, self.assertRaises(sqlite3.DatabaseError):
            base.execute('pragma page_count')
        found = self.make(server)
        self.assertEqual(self.said['look'], [])
        self.assertEqual(found['volumes/shop_data/app'][1][100:], content[100:], 'only the counters of its header may change')

    def test_a_pipe_next_to_a_base(self):
        """SQLite would open it, and wait for someone to write in it."""
        for side in backup.SIDES:
            with self.subTest(side):
                server = self.shop(side)
                self.base_of(server, mode='delete')
                os.mkfifo(server.data() / f'app{side}')
                start = time.monotonic()
                self.assertIn('volumes/shop_data/app', self.make(server))
                self.assertLess(time.monotonic() - start, 20)
                self.assertIn(f'its {side} is not a file', self.said['look'][0])

    def test_a_copy_that_someone_stopped(self):
        """It runs as the user of the app. Whoever has that number on this server can stop it, and its own alarm with it."""
        server = self.shop()
        self.base_of(server)
        real, clock = subprocess.Popen, itertools.count(step=100)
        with mock.patch.object(backup.subprocess, 'Popen', lambda args, **kw: real(['sleep', '60'] if str(backup.COPIER) in args else args, **kw)), mock.patch.object(backup.time, 'monotonic', lambda: next(clock)):
            self.assertIn('volumes/shop_data/app', self.make(server))
        self.assertIn('it takes too long', self.said['look'][0])

    def test_bases_that_take_the_whole_night(self):
        """One that stays locked costs a minute. After a few, those of this app are copied as files, and the ones of the others as before."""
        server = self.shop()
        server.docker.of['shop']['shop_more'] = 'more'
        server.data('shop_more').mkdir(parents=True)
        for n in range(5):
            self.base_of(server, f'{n}.db', mode='delete')
        shutil.copy(server.data() / '0.db', server.data('shop_more') / 'other.db')
        tried = []

        def locked(folder, name, *args):
            tried.append(name)
            raise StepFailed('an app keeps it locked')
        with mock.patch.object(backup, 'copied_base', locked), mock.patch.object(backup, 'LOST', 0):
            found = self.make(server)
        self.assertEqual((len(tried), 'other.db' in tried), (2, True))
        self.assertLessEqual({f'volumes/shop_data/{n}.db' for n in range(5)}, set(found))
        with mock.patch.object(backup, 'BASES', 3), mock.patch.object(backup, 'copied_base', locked):
            tried.clear()
            self.make(server)
        self.assertEqual((len(tried), 'other.db' in tried), (4, True), 'the limit is for each root')

    def test_a_base_that_stands_alone(self):
        """In backups.also, a file has no folder in the archive where the files next to it could go."""
        server = self.shop()
        file = self.base / 'alone.db'
        file.write_bytes(backup.SQLITE + b'\xff' * 5000)
        (self.base / 'alone.db-wal').write_bytes(b'wal')
        server.save(backups={'also': [str(file)]})
        self.assertEqual({name for name in self.make(server) if name.startswith('also')}, {'also/0'})
        self.assertIn('name its folder', self.said['look'][0])

    def test_a_wal_that_is_only_a_name(self):
        """A file that ends like the ones of SQLite is left out only next to a real base."""
        server = self.shop()
        for name in ('notes-wal', 'notes', '-wal'):
            (server.data() / name).write_text(name)
        found = self.make(server)
        self.assertLessEqual({f'volumes/shop_data/{name}' for name in ('notes-wal', 'notes', '-wal')}, set(found))

    def test_root_is_gone_before_the_base_is_opened(self):
        """Root would write the -wal of a base where a link of the app leads. Only the order can be seen here: nothing but root can do this for real."""
        done = []
        with mock.patch.multiple(sqlitecopy.os, geteuid=lambda: 0, fchdir=lambda f: done.append('in the folder'), chroot=lambda path: done.append(f'chroot {path}'), create=True,
                                 setgroups=lambda groups: done.append(f'groups {groups}'), setgid=lambda gid: done.append(f'group {gid}'), setuid=lambda uid: done.append(f'user {uid}')):
            self.assertEqual(sqlitecopy.confine(3, 1000, 1001), '/')
        self.assertEqual(done, ['in the folder', 'chroot .', 'groups []', 'group 1001', 'user 1000'])
        order = []
        real = sqlite3.connect
        folder = os.open(self.base, os.O_RDONLY)
        with mock.patch.object(sqlitecopy, 'confine', lambda *args: order.append(('confine', *args[1:])) or str(self.base)), mock.patch.object(sqlitecopy, 'limits'), self.quiet(), \
                mock.patch.object(sqlitecopy.sqlite3, 'connect', lambda path, **kw: order.append(path) or real(path, **kw)):
            real(self.base / 'app').execute('create table t (n)').connection.close()
            sqlitecopy.main(folder, 'app', 1000, 1001, str(self.base / 'copy'), 10 ** 9, 60)
        self.assertEqual(order[:3], [str(self.base / 'copy'), f'{self.base / "copy"}.2', ('confine', 1000, 1001)])
        self.assertTrue(order[3].startswith('file:'))

    def test_the_owner_of_the_base_reads_it(self):
        """The user of the base, whoever root is."""
        server = self.shop()
        self.base_of(server)
        seen = []
        real = subprocess.Popen
        with mock.patch.object(backup.subprocess, 'Popen', lambda args, **kw: (seen.append(args), real(args, **kw))[1]):
            self.make(server)
        command = next(args for args in seen if str(backup.COPIER) in args)
        about = (server.data() / 'app').stat()
        self.assertEqual(command[5:7], [str(about.st_uid), str(about.st_gid)])


class TheKey(Made):
    def test_only_the_public_half_of_a_key_that_encrypts(self):
        server = self.shop()
        before = server.config.backup_key.read_text()
        self.computer.make('signs', 'ed25519', 'sign', 'never')
        self.computer.gpg('--faked-system-time', '20250101T000000', '--quick-gen-key', 'ended', 'default', 'default', '1y')
        two = self.computer.gpg('--armor', '--export', 'backups', 'signs').stdout.decode()
        for text, why in ((self.computer.private(), 'a private key'), (self.computer.private().replace('PRIVATE', 'PUBLIC'), 'no public key|a private key'), ('hello', 'no public key'), ('', 'no public key'),
                          (self.computer.public('signs'), 'cannot encrypt'), (self.computer.public('ended'), 'has ended'), (two, 'there are 2')):
            with self.subTest(why), self.assertRaisesRegex(UserError, why):
                backup.set_key(server.config, text)
            self.assertEqual(server.config.backup_key.read_text(), before)
            self.assertFalse((server.config.folder / 'backup-key.new').exists())

    def test_a_new_one(self):
        server = self.shop()
        self.computer.make('next')
        (mark, name, ends), old = backup.set_key(server.config, self.computer.public('next'))
        self.assertEqual((name, ends, old[1], len(mark)), ('next', None, 'backups', 40))
        self.assertEqual(server.config.backup_key.stat().st_mode & 0o777, 0o600)

    def test_no_key(self):
        server = self.shop()
        server.config.backup_key.unlink()
        self.fails(server, 'no key yet', UserError)

    def test_one_that_ends_soon_is_said(self):
        server = self.shop()
        self.computer.make('soon', 'ed25519', 'cert', '5d')
        mark = backup.run(['gpg', '--homedir', str(self.computer.home), '--batch', '--with-colons', '--list-keys', 'soon']).split('fpr:')[1].strip(':').split(':')[0]
        self.computer.gpg('--quick-add-key', mark, 'cv25519', 'encr', '5d')
        backup.set_key(server.config, self.computer.public('soon'))
        (what, how), = backup.problems(server.config)
        self.assertIn('ends on', what)
        commands = re.findall(r"gpg (--quick-set-expire \w+ never(?: '\*')?)", how)
        for command in commands:
            self.computer.gpg(*shlex.split(command))
        backup.set_key(server.config, self.computer.public('soon'))
        self.assertEqual((backup.problems(server.config), len(commands)), ([], 2), 'what it says to type is enough')

    def test_one_that_is_not_text(self):
        """Without --armor, gpg writes bytes."""
        server = self.shop()
        for error in (UnicodeDecodeError('utf8', b'\x98', 0, 1, 'invalid start byte'), None):
            stdin = mock.Mock(isatty=lambda: False, read=mock.Mock(side_effect=error, return_value='\udc98'))
            with mock.patch.object(cli.sys, 'stdin', stdin), self.assertRaisesRegex(UserError, 'not text.*--armor'):
                cli.key_of_backups(server.config)


class Failing(Made):
    def names(self, server):
        return sorted(f.name for f in server.config.backups_folder.iterdir())

    def run_it(self, server):
        with self.quiet() as out:
            result = backup.backup(server.config, server.docker)
        return result, out.getvalue()


class WhenItFails(Failing):
    def test_the_last_good_one_stays(self):
        server = self.shop(backups={'keep': 1, 'auto': True})
        (first, _, problem), _ = self.run_it(server)
        self.assertIsNone(problem)
        self.assertEqual(backup.attention(server.config), [])
        with mock.patch.object(backup.Archive, 'inside', side_effect=StepFailed('it breaks')), mock.patch.object(events, 'backup_failed') as said:
            (done, _, problem), _ = self.run_it(server)
        self.assertEqual((done, problem), (None, 'it breaks'))
        said.assert_called_once_with(server.config, 'it breaks')
        self.assertEqual(self.names(server), [pathlib.Path(first['file']).name])
        self.assertIn('it breaks', backup.attention(server.config)[0][0])
        (_, _, problem), _ = self.run_it(server)
        self.assertEqual((problem, backup.attention(server.config)), (None, []))

    def test_the_alerts_hear_of_both_ends(self):
        server = self.shop(backups={'auto': True})
        with mock.patch.object(backup.Archive, 'inside', side_effect=StepFailed('it breaks')):
            self.run_it(server)
        self.assertEqual(backup.read_json(alerts.backup_file(server.config), {})['reason'], 'it breaks')
        self.run_it(server)
        self.assertFalse(alerts.backup_file(server.config).exists())

    def test_keeps_the_last_ones(self):
        server = self.shop(backups={'keep': 3})
        now = int(time.time())
        for n in range(5):
            with mock.patch.object(backup.releases, 'time', mock.Mock(wraps=time, time=lambda: now + n)):
                last = backup.make(server.config, server.docker)['file']
        self.assertEqual(len(self.names(server)), 3)
        self.assertEqual(str(backup.existing(server.config)[0]), last)
        future = [server.config.backups_folder / f'sites-2099010{n}T000000.tar.gpg' for n in range(1, 5)]
        for f in future:
            f.touch()
        last = pathlib.Path(backup.make(server.config, server.docker)['file'])
        self.assertTrue(last.exists(), 'a clock that was wrong must not make it remove the good one')
        self.assertEqual(len(self.names(server)), 3)

    def test_a_clock_that_was_wrong(self):
        """Files with a date of the future are not better than the last good one, also when `keep` becomes 1 and the next backup fails."""
        server = self.shop()
        with self.quiet():
            good = pathlib.Path(backup.backup(server.config, server.docker)[0]['file'])
            for year in (2098, 2099):
                (server.config.backups_folder / f'sites-{year}0101T000000.tar.gpg').write_bytes(b'x')
            server.save(backups={'keep': 1, 'also': ['/nowhere/at/all']})
            self.assertIn('does not exist', backup.backup(server.config, server.docker)[2])
        self.assertTrue(good.exists())

    def test_what_is_not_a_backup_is_never_removed(self):
        server = self.shop(backups={'keep': 1})
        server.config.backups_folder.mkdir(mode=0o700)
        for name in ('mine.tar.gpg', 'sites-2026.tar.gpg', 'restored-20260131T094500'):
            (server.config.backups_folder / name).touch()
        (server.config.backups_folder / 'sites-20200101T000000.tar.gpg').mkdir()
        for _ in range(3):
            backup.make(server.config, server.docker)
        self.assertEqual(len(self.names(server)), 5)

    def test_no_room(self):
        server = self.shop()
        usage = mock.Mock(free=backup.ROOM)
        with mock.patch.object(backup.shutil, 'disk_usage', lambda folder: usage):
            self.fails(server, r'This backup would take .* of it for .*\. 0 are kept')
        self.assertEqual(self.names(server), [])

    def test_a_disk_that_fills_meanwhile(self):
        server = self.shop()
        (server.data() / 'large').write_bytes(os.urandom(3 * backup.CHUNK))
        free = iter([FOREVER] * 3)
        with mock.patch.object(backup.shutil, 'disk_usage', lambda folder: mock.Mock(free=next(free, backup.LEAST - 1))), mock.patch.object(backup, 'EVERY', backup.CHUNK):
            self.fails(server, 'almost full')
        self.assertEqual(self.names(server), [])

    def test_one_at_a_time(self):
        server = self.shop()
        with backup.one_at_a_time(server.config), self.assertRaises(backup.Busy), mock.patch.object(events, 'backup_failed') as said:
            backup.backup(server.config, server.docker)
        said.assert_not_called()

    def test_what_a_power_cut_left(self):
        server = self.shop()
        server.config.backups_folder.mkdir(mode=0o700)
        left = server.config.backups_folder / f'{backup.WORK}abc'
        left.mkdir()
        (left / 'archive').write_text('in clear')
        backup.make(server.config, server.docker)
        self.assertFalse(left.exists())

    def test_a_folder_where_others_write(self):
        server = self.shop()
        server.config.backups_folder.mkdir(mode=0o700)
        server.config.backups_folder.chmod(0o777)
        with self.assertRaisesRegex(UserError, 'nobody else writes'):
            backup.make(server.config, server.docker)

    def test_a_shutdown(self):
        """The disk is left as it was, gpg does not go on alone, and it is said."""
        server, started = self.shop(), []
        real = subprocess.Popen
        with mock.patch.object(backup.subprocess, 'Popen', lambda *args, **kw: started.append(real(*args, **kw)) or started[-1]), \
                mock.patch.object(backup.Archive, 'inside', side_effect=SystemExit(143)), mock.patch.object(events, 'backup_failed') as said, self.assertRaises(SystemExit):
            backup.backup(server.config, server.docker)
        self.assertEqual(self.names(server), [])
        said.assert_called_once_with(server.config, 'it was stopped before the end')
        self.assertTrue(started and all(p.poll() is not None for p in started))

    def test_gpg_stops(self):
        server = self.shop()
        (server.data() / 'large').write_bytes(bytes(30 * backup.CHUNK))
        with mock.patch.object(backup, 'encrypting', lambda key, home, out: ['sh', '-c', 'echo gpg says why >&2; exit 2']):
            self.fails(server, 'gpg does not|gpg cannot', UserError)
            with mock.patch.object(backup, 'about_key'):
                self.fails(server, 'gpg did not go to the end: gpg says why')


class Sending(Failing):
    def hook(self, server, text, mode=0o700):
        server.config.after_backup.write_text(f'#!/bin/sh\n{text}\n')
        server.config.after_backup.chmod(mode)

    def test_it_gets_the_path(self):
        server = self.shop()
        self.hook(server, f'echo "$1 $HOME" > {self.base}/sent')
        with mock.patch.dict(os.environ):
            os.environ.pop('HOME')  # as systemd starts it
            (done, sent, problem), _ = self.run_it(server)
        self.assertEqual((sent, problem, (self.base / 'sent').read_text().strip()), (True, None, f'{done["file"]} {pathlib.Path.home()}'))

    def test_never_one_that_someone_else_can_change(self):
        server = self.shop(backups={'auto': True})
        self.hook(server, f'touch {self.base}/ran')
        hook, folder = server.config.after_backup, server.config.folder

        def refused(why):
            (done, sent, problem), _ = self.run_it(server)
            self.assertRegex(problem, f'made, but not sent: .*{why}')
            self.assertTrue(pathlib.Path(done['file']).exists())
            self.assertFalse((self.base / 'ran').exists())
            self.assertRegex(str(backup.problems(server.config)), why)
        hook.chmod(0o722)
        refused('others than root can change')
        hook.chmod(0o700)
        folder.chmod(0o777)
        refused('others than root can change')
        folder.chmod(0o755)
        hook.chmod(0o600)
        refused('cannot be run')
        hook.rename(folder / 'elsewhere')
        hook.symlink_to(folder / 'elsewhere')
        refused('it is a link')
        hook.unlink()
        self.hook(server, 'true')
        with mock.patch.object(backup.os, 'geteuid', lambda: os.getuid() + 1):
            self.assertIn('does not belong to root', backup.unsafe(hook))

    def test_one_that_fails(self):
        """The backup counts, and what the program wrote is not repeated: it may name what opens the other side."""
        server = self.shop(backups={'auto': True})
        self.hook(server, f'echo {SECRET} >&2; exit 3')
        real, out = subprocess.run, self.base / 'journal'
        with open(out, 'wb') as journal, mock.patch.object(backup.subprocess, 'run', lambda args, **kw: real(args, **({**kw, 'stdout': journal, 'stderr': journal} if len(args) == 2 else kw))):
            (done, sent, problem), said = self.run_it(server)
        self.assertIn('ended with 3', problem)
        self.assertIsNone(sent)
        self.assertIn(SECRET, out.read_text())
        self.assertNotIn(SECRET, said + json.dumps(backup.read_json(server.config.backup_file, {})) + str(backup.problems(server.config)))
        self.assertEqual(backup.read_json(server.config.backup_file, {})['last']['file'], done['file'])


class Attention(Made):
    def test_nothing_until_it_is_turned_on(self):
        server = self.shop()
        server.config.backup_key.unlink()
        self.assertEqual((backup.attention(server.config), backup.problems(server.config)), ([], []))

    def test_what_is_wrong(self):
        server = self.shop(backups={'auto': True})
        self.assertIn('no backup was made yet', str(backup.attention(server.config)))
        at = int(time.time() * 1000)
        backup.remember(server.config, last={'at': at, 'look': ['shop writes in /srv'], 'file': 'x'})
        self.assertEqual(backup.attention(server.config, at + 47 * 3600_000), [])
        self.assertIn('was made 2 d ago', backup.attention(server.config, at + 50 * 3600_000)[0][0])
        self.assertIn('shop writes in /srv', str(backup.problems(server.config)))
        server.config.backup_key.unlink()
        self.assertIn('have no key', str(backup.attention(server.config)))


class Command(Made):
    def run_it(self, server, *args, code=0, given=None):
        tools = cli.Tools(server.config, server.docker)
        stdin = mock.Mock(isatty=lambda: given is None, read=lambda count: given)
        with self.quiet() as out, mock.patch.object(cli.sys, 'stdin', stdin), mock.patch.object(cli.os, 'nice'), mock.patch.object(cli.signal, 'signal'), \
                mock.patch.object(cli.subprocess, 'run', lambda args, **kw: mock.Mock(returncode=0)) if args[0] == 'status' else contextlib.nullcontext():
            self.assertEqual(cli.main(args, tools), code, out.getvalue())
        return out.getvalue()

    def test_a_day(self):
        server = self.shop()
        server.config.backup_key.unlink()
        self.assertIn('no key yet', self.run_it(server, 'backup', code=1))
        self.assertIn('give it the public half', self.run_it(server, 'backup', 'key', code=1))
        said = self.run_it(server, 'backup', 'key', given=self.computer.public())
        self.assertIn('for the key backups', said)
        self.assertIn('"auto": true', said)
        self.assertIn('It is on this server only', self.run_it(server, 'backup'))
        self.assertRegex(self.run_it(server, 'backup', 'list'), r'UTC +[\d.]+ KB  .*/sites-\d{8}T\d{6}\.tar\.gpg')
        self.assertIn('No backup here', self.run_it(self.shop('other'), 'backup', 'list'))

    def test_the_timer(self):
        server = self.shop()
        self.assertEqual(self.run_it(server, 'backup', '--timer'), '')
        self.assertFalse(server.config.backups_folder.exists(), 'off by default')
        left = server.config.backups_folder / f'{backup.WORK}cut'
        left.mkdir(parents=True)
        server.config.backups_folder.chmod(0o700)
        self.run_it(server, 'backup', '--timer')
        self.assertFalse(left.exists(), 'nothing in clear stays, even when backups are off')
        server.save(backups={'auto': True})
        self.run_it(server, 'backup', '--timer')
        self.assertEqual(len(backup.existing(server.config)), 1)
        with backup.one_at_a_time(server.config):
            self.assertIn('already running', self.run_it(server, 'backup', '--timer'))
            self.assertIn('already running', self.run_it(server, 'backup', code=1))

    def test_status_says_it(self):
        server = self.shop(backups={'auto': True})
        self.assertIn('no backup was made yet. sites backup', self.run_it(server, 'status'))


if __name__ == '__main__':
    unittest.main()
