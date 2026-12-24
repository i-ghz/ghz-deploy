"""`sites restore`: a site comes back on another server, one that runs is never touched without being told to, and an archive that someone wrote to
harm this server is refused before anything is written."""
import contextlib
import io
import json
import os
import pathlib
import shutil
import sqlite3
import stat
import subprocess
import tarfile
import unittest
from unittest import mock

from backups import DATA, SECRET, BackupCase, Server
from support import SHOP
from sites import backup, cli, config as settings, deploy, github, restore, store
from sites.errors import StepFailed, UserError
from sites.shell import CommandFailed

WRITTEN = ('state/backup.lock', 'state/shop/lock', 'backups')  # what a restore that does nothing may leave: locks, and an empty folder


class Put(BackupCase):
    def saved(self, server=None):
        """A backup of the first server, as a file that was kept elsewhere."""
        server = server or self.shop()
        file = self.base / 'kept.tar.gpg'
        shutil.copy(backup.make(server.config, server.docker)['file'], file)
        return file

    def restore(self, server, file, *names, replace=False, key=None, ask=lambda text: True):
        with self.quiet() as self.out:
            left = restore.Restore(server.config, server.deployer, file, names, replace).run(key or self.computer.says(file), ask)
        server.reload()
        return left

    def assertNothingLeft(self, server):
        self.assertEqual([f.name for f in server.config.backups_folder.glob('.*')], [], 'nothing in clear stays')
        self.assertEqual([str(f) for f in server.folder.rglob(f'{restore.NEW}*')], [])

    @contextlib.contextmanager
    def unchanged(self, server, *but):
        before = server.tree((*WRITTEN, *but))
        yield
        self.assertEqual(server.tree((*WRITTEN, *but)), before)
        self.assertNothingLeft(server)

    def refused(self, server, file, why, *names, kind=UserError, **more):
        with self.unchanged(server), self.assertRaisesRegex(kind, why) as caught:
            self.restore(server, file, *names, **more)
        return str(caught.exception)


class OnANewServer(Put):
    def test_everything_comes_back(self):
        """The server before is dead: only the file and the private key are left."""
        extra = self.base / 'dashboard'
        extra.mkdir()
        (extra / 'visits').write_bytes(b'visits')
        old = self.shop(github={'app': '1234'}, backups={'also': [str(extra)], 'keep': 3}, firewall={'hostPorts': ['5432']})
        (old.config.folder / github.KEY).write_text('the key of the app')
        (old.config.folder / 'keys').mkdir()
        (old.config.folder / 'keys/shop').write_text('a deploy key')
        (old.config.routes_folder / 'mine.yml').write_text('a route')
        old.config.after_backup.write_text('#!/bin/sh\n')
        with contextlib.closing(sqlite3.connect(old.data() / 'app.db')) as base:
            base.execute('create table t (n)')
            base.execute('insert into t values (42)')
            base.commit()
        file = self.saved(old)
        shutil.rmtree(old.folder)

        new = Server(self, 'new')
        asked = []
        left = self.restore(new, file, ask=lambda text: asked.append(text) or True)
        site = new.config.site('shop')
        self.assertEqual((site.domain, new.config.app.id, (new.config.folder / github.KEY).read_text(), site.key.read_text()), ('www.example.com', '1234', 'the key of the app', 'a deploy key'))
        self.assertEqual(site.runtime_env.read_text(), f'TOKEN={SECRET}\n')
        self.assertEqual([f.stat().st_mode & 0o777 for f in (site.runtime_env, site.folder / 'before-switch', site.folder / 'compose.yml', site.folder, site.key)], [0o600, 0o755, 0o644, 0o755, 0o600])
        self.assertEqual((site.folder / 'data/photo.jpg').read_bytes(), b'a photo')
        self.assertIn(f'{site.folder}/data', (site.folder / 'compose.yml').read_text(), 'its paths are those of this server')
        self.assertEqual((new.data() / 'orders.txt').read_bytes(), DATA)
        with contextlib.closing(sqlite3.connect(new.data() / 'app.db')) as base:
            self.assertEqual(base.execute('select n from t').fetchall(), [(42,)])
        self.assertEqual([h['title'] for h in store.State(site).history()], ['First'])
        self.assertIsNone(store.State(site).get('trusted'), '`sites start` must be able to start it')
        self.assertEqual(new.docker.calls, [('make', 'shop_data')], 'nothing is started')
        for part in ('test server', 'shop: its folder', 'volume shop_data', f'shop ({SHOP["repo"]} on {SHOP["domain"]}) is added', 'its before-switch', 'It is not started', str(extra), 'Go on only with a file that you made'):
            self.assertIn(part, asked[0])
        rest = next(new.config.backups_folder.glob('restored-*'))
        self.assertEqual(rest.stat().st_mode & 0o777, 0o700)
        self.assertEqual(((rest / 'routes/mine.yml').read_text(), (rest / 'also/0/visits').read_text()), ('a route', 'visits'))
        for part in ('sites start shop && sites check shop --local', f'cp -aT {rest}/also/0 {extra}', 'after-backup', 'sites backup key <', 'firewall, backups', f'rm -r {rest}'):
            self.assertIn(part, left)
        self.assertFalse(new.config.after_backup.exists(), 'a program is never put in place by itself')
        self.assertNothingLeft(new)

    def test_the_dashboard_and_the_first_start_work(self):
        file, new = self.saved(), Server(self, 'new')
        self.restore(new, file)
        with self.quiet():
            new.deployer.report()
        self.assertEqual(self.project(new.config)['status'], 'stopped')
        from sites.branch import Branch
        from support import FakeRepo, commits
        site = new.config.site('shop')
        with self.quiet(), store.lock(site):
            entry = Branch(new.config, new.deployer, site, FakeRepo(*commits('ab'))).start()
        self.assertEqual(entry['status'], 'ready')
        self.assertTrue(new.docker.first, 'the other services of its compose file start too, although it has a history')

    def test_what_previews_could_read_there_is_closed_here(self):
        """Nothing says who made an archive, and nobody looked at the folder of this server."""
        old = self.shop()
        old.config.data['sites']['shop']['previews'] = {'branches': ['dev'], 'contexts': ['/srv/articles']}
        file, new = self.saved(old), Server(self, 'new', previews={'domain': 'example.dev'})
        left = self.restore(new, file)
        self.assertEqual(json.loads(new.config.file.read_text())['sites']['shop']['previews'], {'branches': ['dev']})
        self.assertIn('sites previews shop allow', left)

    def test_the_answer_is_no(self):
        file, new = self.saved(), Server(self, 'new')
        with self.unchanged(new):
            self.assertIsNone(self.restore(new, file, ask=lambda text: False))
        self.assertEqual(new.docker.calls, [])

    def test_one_site(self):
        file, new = self.saved(), Server(self, 'new')
        self.restore(new, file, 'shop')
        self.assertIn('shop', new.config.sites)
        self.assertEqual(list(new.config.backups_folder.glob('restored-*')), [], 'the rest was not asked for')
        self.refused(new, file, 'blog is not in this backup. Its sites: shop', 'blog')

    def test_a_smaller_server(self):
        old = self.shop()
        old.config.data['sites']['shop']['copies'] = 1
        file = self.saved(old)
        self.assertEqual(restore.fitted({'copies': 64})['copies'], min(settings.MOST_COPIES, os.cpu_count()))
        with mock.patch.object(restore.os, 'cpu_count', lambda: 1):
            self.assertEqual(restore.fitted({'copies': 2}), {'copies': 1})
        new, asked = Server(self, 'new'), []
        with mock.patch.object(restore, 'fitted', lambda chosen: {**chosen, 'copies': 1}):
            self.restore(new, file, ask=lambda text: asked.append(text) or True)
        self.assertIn('more copies than this server has CPUs: 1 here', asked[0])

    def test_what_is_there_is_never_written_over(self):
        file, new = self.saved(), Server(self, 'new')
        folder = new.config.sites_folder / 'shop'
        folder.mkdir()
        (folder / 'mine').write_text('mine')
        self.refused(new, file, 'shop is here, and shop is not a site of this server')
        shutil.rmtree(folder)
        new.docker.make_volume(None, 'shop_data', 'data')
        self.refused(new, file, 'the volume shop_data is on this server')
        new.docker.remove_volume('shop_data')
        store.State(settings.Place(new.config, 'shop')).update(trusted='a' * 40)
        self.refused(new, file, 'stays of an older shop')

    def test_a_domain_that_another_site_has(self):
        file, new = self.saved(), Server(self, 'new', {'blog': dict(SHOP)})
        self.refused(new, file, 'belongs to both blog and shop')

    def test_a_failure_undoes_everything(self):
        file, new = self.saved(), Server(self, 'new')
        for where in ('write_json', 'swap', 'history_of', 'move_paths'):
            for error in (OSError(28, 'No space left on device'), KeyboardInterrupt()):
                with self.subTest(where, error=error), self.unchanged(new), mock.patch.object(restore, where, side_effect=error), self.assertRaises(type(error)):
                    self.restore(new, file)
        self.assertIsNone(new.docker.volume('shop_data'))
        self.restore(new, file)
        self.assertIn('shop', new.config.sites, 'and the same command works after that')

    def test_what_was_there_comes_back_first(self):
        """Removing what was put in its place can be long, or fail: it is the last thing done."""
        new, target = self.base / '.restore-data', self.base / 'data'
        new.mkdir()
        back = restore.swap(new, target)
        self.assertTrue(target.exists())
        with mock.patch.object(restore.shutil, 'rmtree', side_effect=OSError(5, 'Input/output error')), self.assertRaises(OSError):
            back()
        self.assertFalse(target.exists())

    def test_the_config_changed_while_the_question_waited(self):
        file, new = self.saved(), Server(self, 'new')

        def meanwhile(text):
            new.config.file.write_text(json.dumps({**new.config.data, 'server': {'name': 'renamed'}}))
            return True
        self.restore(new, file, ask=meanwhile)
        self.assertEqual((new.config.server_name, list(new.config.sites)), ('renamed', ['shop']))

    def test_no_room(self):
        file, new = self.saved(), Server(self, 'new')
        with mock.patch.object(backup.shutil, 'disk_usage', lambda folder: mock.Mock(free=backup.LEAST)):
            self.refused(new, file, 'Opening this backup takes', kind=backup.NoRoom)
        with mock.patch.object(restore, 'decrypt', self.decrypted), mock.patch.object(backup.shutil, 'disk_usage', lambda folder: mock.Mock(free=backup.LEAST)):
            self.refused(new, file, 'Putting this back takes', kind=backup.NoRoom)
        with mock.patch.object(backup.shutil, 'disk_usage', lambda folder: mock.Mock(free=1 << 60)), mock.patch.object(restore.os, 'statvfs', lambda folder: mock.Mock(f_files=100, f_favail=5)):
            self.refused(new, file, 'room for 5 more files', kind=backup.NoRoom)

    def decrypted(self, file, key, work):
        self.computer.gpg('-o', str(work / 'archive'), '--decrypt', str(file))
        return work / 'archive'


class Meanwhile(Put):
    def test_a_site_added_while_the_files_come_out(self):
        """That lasts as long as the archive is large. A person, or a button of the dashboard, adds a site then: it must stay."""
        file, there = self.saved(), Server(self, 'new')
        real, blog = restore.take_out, {**SHOP, 'domain': 'blog.example.com', 'aliases': []}

        def slow(archive, places):
            data = json.loads(there.config.file.read_text())
            there.config.file.write_text(json.dumps({**data, 'sites': {**data.get('sites', {}), 'blog': blog}}))
            return real(archive, places)
        with mock.patch.object(restore, 'take_out', slow):
            self.restore(there, file)
        self.assertEqual(sorted(there.config.sites), ['blog', 'shop'])


class ThatRuns(Put):
    """The site is on this server, with data of now."""

    def setUp(self):
        super().setUp()
        self.server = self.shop()
        self.file = self.saved(self.server)
        self.site, self.docker = self.server.config.site('shop'), self.server.docker
        self.docker.running, self.docker.env, self.docker.calls = '20260131T094500', '', []
        (self.server.data() / 'orders.txt').write_text('of now')
        (self.server.data() / 'new.txt').write_text('made since')

    def orders(self):
        return (self.server.data() / 'orders.txt').read_text()

    def test_never_without_being_told(self):
        self.refused(self.server, self.file, 'shop already on this server: nothing was changed.*--replace', 'shop')
        self.refused(self.server, self.file, 'name the sites', replace=True)
        before, asked = self.server.tree(WRITTEN), []
        self.restore(self.server, self.file, ask=lambda text: asked.append(text) or True)
        self.assertEqual(self.server.tree(WRITTEN), before)
        self.assertIn('shop: already here, nothing changes', asked[0])
        self.assertEqual(self.docker.calls, [])

    def test_told_to(self):
        asked = []
        left = self.restore(self.server, self.file, 'shop', replace=True, ask=lambda text: asked.append(text) or True)
        self.assertIn('shop IS STOPPED, its folder and the volume shop_data REPLACED', asked[0])
        self.assertEqual((self.orders(), (self.server.data() / 'new.txt').exists()), (DATA.decode(), False), 'all of the data is the one of the backup')
        self.assertEqual(self.docker.calls, [('stop', 'shop'), ('up', '20260131T094500')])
        self.assertTrue(self.docker.first, 'every service was stopped, every service starts')
        kept = [f for f in self.server.folder.rglob(f'*{restore.BEFORE}*')]
        self.assertEqual(sorted(f.name.split('.before')[0] for f in kept), ['_data', 'shop'])
        self.assertEqual((next(f for f in kept if f.name.startswith('_data')) / 'orders.txt').read_text(), 'of now')
        for f in kept:
            self.assertIn(f'rm -r {f}', left)
        self.assertEqual(store.State(self.site).get('trusted'), 'a' * 40, 'the state is the one of this server')
        self.assertNothingLeft(self.server)

    def test_it_does_not_work_with_that_data(self):
        self.server.deployer.visitors.finds = lambda where, release: 'the page / answers 500' if self.orders() != 'of now' else None
        with self.unchanged(self.server, 'state/shop/state.json'), self.assertRaisesRegex(StepFailed, 'answers 500.*What was there is back'):
            self.restore(self.server, self.file, 'shop', replace=True)
        self.assertEqual(self.docker.calls[-1], ('up', '20260131T094500'), 'started again with its data')
        self.assertEqual((self.orders(), self.docker.status), ('of now', 'online'))

    def test_one_that_runs_in_several_copies(self):
        """It writes nowhere, so its next group starts with the files of the backup next to the one in service."""
        with mock.patch.object(restore.proxy, 'letter', lambda site: 'a'), mock.patch.object(self.server.deployer, 'settle'), \
                mock.patch.object(self.docker, 'container', lambda site: {'release': '20260131T094500', 'status': 'online'}), mock.patch.object(self.server.deployer, 'restart', return_value=None) as again:
            self.restore(self.server, self.file, 'shop', replace=True)
        again.assert_called_once()
        self.assertEqual(self.docker.calls, [], 'it never stops')

    def test_stopped_in_the_middle(self):
        for error in (KeyboardInterrupt(), SystemExit(143), OSError(5, 'Input/output error')):
            with self.subTest(error=error), self.unchanged(self.server, 'state/shop/state.json'), mock.patch.object(self.server.deployer, 'whole', side_effect=[error, None]), self.assertRaises(type(error)):
                self.restore(self.server, self.file, 'shop', replace=True)
            self.assertEqual(self.orders(), 'of now')

    def test_the_power_goes(self):
        """Nothing is undone then. The next look for merges finds what was left, whatever the step, and also when it is cut itself."""
        class PowerCut(BaseException):
            pass

        @contextlib.contextmanager
        def nothing():
            yield []
        real, before = os.rename, self.server.tree((*WRITTEN, 'state/shop/state.json'))
        for step in range(5):
            for again in range(4):
                with self.subTest(step=step, again=again):
                    left = []

                    def rename(old, new, **kw):
                        if not left:
                            raise PowerCut
                        left.pop()
                        real(old, new, **kw)
                    left[:] = [1] * step
                    problem = mock.patch.object(self.server.deployer, 'whole', side_effect=PowerCut) if step == 4 else contextlib.nullcontext()
                    with mock.patch.object(restore, 'undone', nothing), mock.patch.object(restore.os, 'rename', rename), problem, self.assertRaises(PowerCut):
                        self.restore(self.server, self.file, 'shop', replace=True)
                    self.assertTrue(store.State(self.site).get('restoring'))
                    if again < 3 and step:
                        left[:] = [1] * again
                        with mock.patch.object(deploy.os, 'rename', rename), contextlib.suppress(PowerCut), self.quiet():
                            self.server.deployer.settle(self.site)
                    self.docker.calls = []
                    with self.quiet():
                        self.server.deployer.settle(self.site)
                    self.assertEqual(self.server.tree((*WRITTEN, 'state/shop/state.json')), before)
                    self.assertNothingLeft(self.server)
                    self.assertIsNone(store.State(self.site).get('restoring'))
                    self.assertEqual((self.orders(), self.docker.status), ('of now', 'online'))

    def test_the_power_goes_while_it_starts_again(self):
        """The site was stopped by the restore. Its data is back, and nothing but `restoring` says that it must still be started."""
        class PowerCut(BaseException):
            pass
        for cut in ('its start', 'the check of its pages'):
            with self.subTest(cut):
                data = self.server.data()
                kept = data.with_name(f'_data{restore.BEFORE}cut')
                data.rename(kept)
                data.mkdir()
                (data / 'orders.txt').write_text('of the backup')
                store.State(self.site).update(restoring=[[str(data), f'{data}-new', str(kept)]])
                self.docker.status, self.docker.calls = 'down', []
                with mock.patch.object(self.docker, 'up', side_effect=PowerCut) if cut == 'its start' else mock.patch.object(self.server.deployer, '_problem', side_effect=PowerCut), \
                        self.assertRaises(PowerCut), self.quiet():
                    self.server.deployer.settle(self.site)
                with self.quiet():
                    self.server.deployer.settle(self.site)
                self.assertEqual((self.docker.calls[-1:], self.docker.status), ([('up', '20260131T094500')], 'online'))
                self.assertIsNone(store.State(self.site).get('restoring'))
                self.assertEqual(self.orders(), 'of now')

    def test_the_power_goes_on_a_site_that_waits_for_a_person(self):
        """With auto: false nobody looks for merges, and its data comes back all the same."""
        self.server.save(sites={'shop': {**SHOP, 'auto': False}})
        store.State(self.site).update(restoring=[[str(self.server.data()), str(self.server.data()) + '-new', None]])
        with mock.patch.object(self.server.deployer, 'unrestore') as back:
            tools = mock.Mock(config=self.server.config, deployer=self.server.deployer)
            cli.poll_production(tools, self.server.config.site('shop'))
        back.assert_called_once()

    def test_its_folder_is_what_was_lost(self):
        """Without its compose.yml, the mark that compose left on the volume says whose it is."""
        shutil.rmtree(self.site.folder)
        with mock.patch.object(self.docker, 'volumes', side_effect=CommandFailed(['docker'], 'no such file')):
            with self.assertRaisesRegex(UserError, 'is not one of shop here'):
                self.restore(self.server, self.file, 'shop', replace=True)
            self.docker.labels = {'shop_data': {'com.docker.compose.project': 'site-shop'}}
            self.restore(self.server, self.file, 'shop', replace=True)
        self.assertEqual(((self.site.folder / 'runtime.env').read_text(), self.orders()), (f'TOKEN={SECRET}\n', DATA.decode()))

    def test_a_volume_that_two_sites_share(self):
        self.server.save(sites={**self.server.config.data['sites'], 'blog': {**SHOP, 'domain': 'blog.example.com', 'aliases': []}})
        self.docker.of['blog'] = {'shop_data': 'data'}
        blog = self.server.config.site('blog').folder
        blog.mkdir(exist_ok=True)
        (blog / 'compose.yml').write_text('services: {}')
        self.refused(self.server, self.file, 'shop_data is used by blog too', 'shop', replace=True)

    def test_while_a_deployment_runs(self):
        with mock.patch.object(restore, 'lock', side_effect=UserError('shop: another deployment is running')):
            self.refused(self.server, self.file, 'another deployment is running', 'shop', replace=True)
        self.assertEqual(self.docker.calls, [])


class Opening(Put):
    def test_the_key_of_the_file(self):
        file = self.saved()
        said = self.computer.says(file)
        key = restore.session_key(said)
        self.assertRegex(key, r'^[\d.]+:[0-9A-F]{64}$')
        self.assertEqual(restore.session_key(f"gpg: encrypted with cv25519 key, ID 1C17F6563EAC77BD\n      \"backups\"\ngpg: session key: '{key}'\n"), key)
        self.assertEqual(restore.session_key(f'  9:{"A" * 64} '), f'9:{"A" * 64}')
        for wrong in ('', 'hello', '9:12', f'9:{"A" * 64} 9:{"B" * 64}', f'9:{"A" * 65}', self.computer.private(), f'--passphrase=9:{"G" * 64}'):
            with self.subTest(wrong[:20]), self.assertRaisesRegex(UserError, 'no key of a backup'):
                restore.session_key(wrong)

    def test_a_file_that_is_not_whole(self):
        file, new = self.saved(), Server(self, 'new')
        key, data = self.computer.says(file), file.read_bytes()
        changed = bytearray(data)
        changed[len(data) // 2] ^= 1
        for what, content in {'changed': bytes(changed), 'half': data[:len(data) // 2], 'cut': data[:-1], 'longer': data + b'x' * 100, 'empty': b'', 'other': b'hello'}.items():
            file.write_bytes(content)
            with self.subTest(what), mock.patch.object(restore, 'look') as look:
                self.refused(new, file, 'gpg does not open', key=key)
                look.assert_not_called()

    def test_the_key_of_another_file(self):
        file, new = self.saved(), Server(self, 'new')
        other = self.base / 'other.gpg'
        self.computer.closes(b'hello', other)
        self.refused(new, file, 'the key of another backup', key=self.computer.says(other))

    def test_a_file_that_holds_more_than_its_size(self):
        """gpg can open compressed data: a small file would fill the disk."""
        new, file = Server(self, 'new'), self.base / 'bomb.gpg'
        self.computer.closes(bytes(50 * backup.CHUNK), file, '--compress-algo', 'zlib')
        self.assertLess(file.stat().st_size, backup.CHUNK)
        largest, real = [], restore.need_room

        def watch(folder, *args):
            largest.extend(f.stat().st_size for f in pathlib.Path(folder).glob('archive'))
            return real(folder, *args)
        with mock.patch.object(restore, 'need_room', watch):
            self.refused(new, file, 'gpg does not open')
        self.assertLessEqual(max(largest, default=0), file.stat().st_size)

    def test_what_gpg_says_is_never_shown(self):
        """Some versions write the key of the file in it."""
        file, new = self.saved(), Server(self, 'new')
        key = restore.session_key(self.computer.says(file))
        self.restore(new, file)
        self.assertNotIn(key.split(':')[1], self.out.getvalue())
        real, seen = subprocess.Popen, []
        with mock.patch.object(restore.subprocess, 'Popen', lambda args, **kw: seen.append((args, kw)) or real(args, **kw)):
            self.refused(Server(self, 'next'), file, 'gpg does not open', key=key[:-4] + '0000')
        (args, kw), = seen
        self.assertEqual((kw['stderr'], kw['umask']), (subprocess.DEVNULL, 0o077))
        self.assertNotIn(key[:-4], ' '.join(args), 'every user of the server can read the arguments of a program')


def line(name, content=None, kind=None, link='', **more):
    info = tarfile.TarInfo(name)
    info.type = kind or (tarfile.DIRTYPE if content is None else tarfile.REGTYPE)
    info.size, info.linkname, info.mode = len(content or b''), link, 0o755 if content is None else 0o644
    for key, value in more.items():
        setattr(info, key, value)
    return info, content or b''


SITE = [line('sites/shop'), line('sites/shop/compose.yml', b'services: {}')]


class Hostile(Put):
    """Anyone who has the public key can write a file that opens. This is what such a file may try."""

    def setUp(self):
        super().setUp()
        self.server = Server(self, 'new')
        (self.base / 'outside').mkdir()
        (self.base / 'outside/secret').write_text('secret')

    def about(self, **more):
        return {'version': 1, 'at': 1769852700000, 'server': 'x', 'app': '', 'previews': '', 'folder': '/opt/sites', 'also': [],
                'sites': {'shop': {'settings': dict(SHOP), 'volumes': {'shop_data': 'data'}}}, **more}

    def crafted(self, *lines, about=None, end=True, after=(), raw=b''):
        out = io.BytesIO()
        with tarfile.open(fileobj=out, mode='w', format=tarfile.PAX_FORMAT) as tar:
            last = [line('end.json', json.dumps({'look': [], 'changed': []}).encode())] if end else []
            for info, content in [line('about.json', json.dumps(about or self.about()).encode()), *lines, *last, *after]:
                tar.addfile(info, io.BytesIO(content))
        file = self.base / 'crafted.gpg'
        self.computer.closes(raw or out.getvalue(), file)
        return file

    def bad(self, why, *lines, **more):
        outside = (self.base / 'outside/secret').read_text()
        said = self.refused(self.server, self.crafted(*lines, **more), why)
        self.assertEqual(((self.base / 'outside/secret').read_text(), sorted(f.name for f in (self.base / 'outside').iterdir())), (outside, ['secret']))
        self.assertEqual([call for call in self.server.docker.calls if call[0] not in ('make', 'remove')], [])
        self.assertIsNone(self.server.docker.volume('shop_data'))
        return said

    def test_a_good_one_is_taken(self):
        """So that every refusal below is about what it says."""
        self.restore(self.server, self.crafted(*SITE, line('volumes/shop_data'), line('volumes/shop_data/a', b'a')))
        self.assertEqual((self.server.data() / 'a').read_bytes(), b'a')

    def test_paths(self):
        for name in ('../x', '/etc/passwd', 'sites/shop/../../../x', 'sites/shop/./x', 'sites//shop/x', 'sites/shop/a/../../x', 'sites/../../x', 'volumes/shop_data/' + 'd/' * 100 + 'x', 'sites/shop/' + 'n' * 300,
                     'sites/shop/' + 'n' * 200 + '/' + '/'.join(['m' * 200] * 15)):
            with self.subTest(name[:40]):
                self.bad('is not a path|too deep|not a part', *SITE, line(name, b'x'))

    def test_what_is_not_a_part_of_a_backup(self):
        for name in ('usr/bin/x', 'x', 'sites', 'sites/blog/x', 'volumes/other/x', 'also/0/x', 'state/blog/history.json'):
            with self.subTest(name):
                self.bad('not a part of a backup', *SITE, line(name, b'x'))

    def test_what_is_not_a_file(self):
        for kind in (tarfile.LNKTYPE, tarfile.CHRTYPE, tarfile.BLKTYPE, tarfile.FIFOTYPE, tarfile.CONTTYPE, b'Z'):
            with self.subTest(kind):
                self.bad('not a file, a folder or a link|cannot be read', *SITE, line('sites/shop/x', b'', kind, link='sites/shop/compose.yml'))

    def test_writing_through_a_link(self):
        """A link that leads out is left out, so what follows has no folder. One that stays inside is never followed either."""
        outside = str(self.base / 'outside')
        for target in (outside, '../../../../outside', '..', 'data'):
            with self.subTest(target):
                self.bad('is not in its folder', *SITE, line('sites/shop/data'), line('sites/shop/way', None, tarfile.SYMTYPE, target), line('sites/shop/way/secret', b'written'))
        self.bad('is not in its folder|is there twice', *SITE, line('sites/shop/data'), line('sites/shop/way', None, tarfile.SYMTYPE, 'data'), line('sites/shop/way'), line('sites/shop/way/x', b'x'))
        self.bad('is there twice', *SITE, line('sites/shop/way', None, tarfile.SYMTYPE, 'compose.yml'), line('sites/shop/way', b'written'))
        self.bad('is not a folder', line('sites/shop', None, tarfile.SYMTYPE, outside), line('sites/shop/x', b'x'))

    def test_the_same_thing_twice(self):
        for again in (SITE[1], SITE[0]):
            self.bad('is there twice', *SITE, again)
        self.bad('is there twice', *SITE, line('volumes/shop_data'), *SITE)

    def test_tarfile_is_asked_too(self):
        """Its own rules (filter='data') are a second opinion on each line."""
        seen = []
        with mock.patch.object(restore.tarfile, 'data_filter', lambda info, folder: seen.append((info.name, folder))):
            self.restore(self.server, self.crafted(*SITE), 'shop')
        self.assertEqual([name for name, _ in seen], ['.', 'compose.yml'])
        shutil.rmtree(self.server.config.sites_folder / 'shop')
        self.server.docker.remove_volume('shop_data') if self.server.docker.volume('shop_data') else None
        self.server.save(sites={})
        with mock.patch.object(restore.tarfile, 'data_filter', side_effect=lambda info, folder: (_ for _ in ()).throw(tarfile.OutsideDestinationError(info, folder))):
            self.bad('OutsideDestinationError', *SITE)

    def test_out_of_order(self):
        self.bad('is not in its folder', line('sites/shop/x', b'x'), *SITE)
        self.bad('is not in its folder', *SITE, line('sites/shop/a'), line('sites/shop/b'), line('sites/shop/a/x', b'x'))

    def test_owners_and_dates(self):
        for more in ({'uid': -5}, {'gid': 2 ** 32 - 1}, {'uid': 2 ** 40}, {'mtime': float('nan')}, {'mtime': float('inf')}, {'mtime': -10}, {'mtime': 2 ** 60}):
            with self.subTest(more):
                info, content = line('sites/shop/x', b'x')
                info.pax_headers = {key: str(value) for key, value in more.items()}
                self.bad('wrong owner|wrong date|cannot be read', *SITE, (info, content))

    def test_sizes(self):
        for size in ('-512', '99999999999', '-1', 'x'):
            with self.subTest(size):
                info, content = line('sites/shop/x', b'x')
                info.pax_headers = {'size': size}
                self.bad('wrong size|cannot be read|is cut|is missing|after its end', *SITE, (info, content))

    def test_a_header_that_fills_the_memory(self):
        info, content = line('sites/shop/x', b'x')
        info.pax_headers = {'comment': 'x' * (restore.HEADER + 1)}
        self.bad('headers is too large', *SITE, (info, content))
        self.bad('headers is too large', *SITE, line('sites/shop/x', b'x' * (restore.HEADER + 1), tarfile.GNUTYPE_LONGNAME))

    def test_sparse_files(self):
        """A few bytes that become gigabytes."""
        info, content = line('sites/shop/x', b'1\n0\n1\n'.ljust(512, b'\0') + b'x')
        info.pax_headers = {'GNU.sparse.major': '1', 'GNU.sparse.minor': '0', 'GNU.sparse.realsize': str(1 << 40), 'GNU.sparse.name': 'sites/shop/x'}
        self.bad('not a file, a folder or a link|cannot be read', *SITE, (info, content))

    def test_a_text_that_fills_the_memory(self):
        """These are read whole."""
        with mock.patch.object(restore, 'MOST_TEXT', 3000):
            for name in ('state/shop/history.json', 'etc/keys/shop', 'etc/config.json', f'etc/{github.KEY}'):
                self.bad('is too large', *SITE, line(name.rpartition('/')[0]), line(name, b' ' * 3001))
            self.restore(self.server, self.crafted(*SITE, line('volumes/shop_data'), line('volumes/shop_data/a', b' ' * 3001)))

    def test_too_many_files(self):
        with mock.patch.object(backup, 'MOST_FILES', 20):
            self.bad('too many files', *SITE, *(line(f'sites/shop/{n}', b'') for n in range(30)))

    def test_the_beginning_and_the_end(self):
        self.bad('its end is missing', *SITE, end=False)
        self.bad('something comes after', *SITE, after=[line('sites/shop/x', b'x')])
        for raw in (b'hello', bytes(20_000), os.urandom(20_000), b'\x1f\x8b' + bytes(5000)):
            self.bad('cannot be read|does not start|its end is missing', raw=raw)
        out = io.BytesIO()
        with tarfile.open(fileobj=out, mode='w') as tar:
            tar.addfile(*[(info, io.BytesIO(content)) for info, content in SITE[1:]][0])
        self.bad('does not start as a backup', raw=out.getvalue())

    def test_what_it_says_of_itself(self):
        shop = {'settings': dict(SHOP), 'volumes': {}}
        for more in ({'at': 'x'}, {'at': -1}, {'at': 1 << 60}, {'at': True}, {'server': 1}, {'app': '../x'}, {'folder': 'opt'}, {'folder': '/a\nb'}, {'also': ['x']}, {'also': ['/a\x1b[31m']}, {'also': [1]}, {'sites': []},
                     {'sites': {'../x': shop}}, {'sites': {'-x': shop}}, {'sites': {'shop': []}}, {'sites': {'shop': {**shop, 'volumes': {'../x': 'x'}}}}, {'sites': {'shop': {**shop, 'volumes': {'--x': 'x'}}}},
                     {'sites': {'shop': {**shop, 'volumes': {'x': '--opt'}}}}, {'sites': {'shop': {**shop, 'volumes': {'x': 1}}}}):
            with self.subTest(more):
                self.bad('about.json', *SITE, about=self.about(**more))
        self.bad('another version', *SITE, about=self.about(version=2))
        self.bad('unknown setting', *SITE, about=self.about(sites={'shop': {**shop, 'settings': {**SHOP, 'run': 'x'}}}))
        self.bad('is not a name Docker accepts', *SITE, about=self.about(sites={'shop': {**shop, 'settings': {**SHOP, 'docker': {'container': '--privileged'}}}}))
        self.bad('the folder of shop is missing', about=self.about(sites={'shop': shop}))

    def test_the_rights_of_a_program(self):
        """None gets those of its owner, and what root runs or reads is never open to someone else."""
        file = self.crafted(line('sites/shop', mode=0o777, uid=1000), line('sites/shop/before-switch', b'#!/bin/sh', mode=0o6777, uid=1000), line('sites/shop/compose.yml', b'services: {}', mode=0o666, uid=1000),
                            line('sites/shop/runtime.env', b'A=1', mode=0o666, uid=1000), line('sites/shop/data', mode=0o3777, uid=1000), line('sites/shop/data/tool', b'x', mode=0o6755, uid=1000),
                            line('sites/shop/previews', mode=0o777, uid=1000), line('sites/shop/previews/runtime.env', b'B=1', mode=0o666, uid=1000), line('volumes/shop_data', mode=0o770, uid=999, gid=998),
                            line('volumes/shop_data/x', b'x', mode=0o4644, uid=999, gid=998), line('volumes/shop_data/l', None, tarfile.SYMTYPE, 'x', uid=999, gid=998))
        given, real = {}, restore.give

        def give(f, owner, mtime):
            given[os.fstat(f).st_ino] = owner
            real(f, owner, mtime)
        with mock.patch.object(restore, 'give', give):
            self.restore(self.server, file)
        site = self.server.config.site('shop').folder
        expected = {site: (0, 0, 0o755), site / 'before-switch': (0, 0, 0o755), site / 'compose.yml': (0, 0, 0o644), site / 'runtime.env': (0, 0, 0o600), site / 'data': (1000, 0, 0o3777),
                    site / 'data/tool': (1000, 0, 0o755), site / 'previews': (0, 0, 0o700), site / 'previews/runtime.env': (0, 0, 0o600), self.server.data(): (999, 998, 0o770), self.server.data() / 'x': (999, 998, 0o644)}
        for path, owner in expected.items():
            self.assertEqual(given[path.stat().st_ino], owner, path)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode) & 0o6000 if not path.is_dir() else 0, 0)

    def test_the_owner_comes_first(self):
        """Linux takes rights away from a file whose owner changes. Only root can change it: the order is what can be seen here."""
        done = []
        with mock.patch.multiple(restore.os, geteuid=lambda: 0, fchown=lambda *args: done.append(('owner', *args[1:])), fchmod=lambda *args: done.append(('rights', args[1])), utime=lambda *args: done.append(('date',))):
            restore.give(3, (1000, 1001, 0o640), 5)
        self.assertEqual(done, [('owner', 1000, 1001), ('rights', 0o640), ('date',)])

    def test_links(self):
        for depth, target, fine in ((1, 'x', True), (1, './x', True), (2, '../x', True), (3, '../../x/y', True), (1, 'a//b', True), (1, '..', False), (1, '../x', False), (2, '../../x', False), (1, '/etc/passwd', False),
                                    (3, 'a/../../../../x', False), (3, '../a/../b', False), (1, '', False), (1, 'a/..', False), (2, './../../x', False), (1, 'x' * 5000, False), (1, 'a\0b', False)):
            with self.subTest(target[:20], depth=depth):
                self.assertEqual(restore.stays(['d'] * depth, target), fine)
        left = self.restore(self.server, self.crafted(*SITE, line('volumes/shop_data'), line('volumes/shop_data/in', None, tarfile.SYMTYPE, 'a'), line('volumes/shop_data/out', None, tarfile.SYMTYPE, '/etc/shadow'),
                                                      line('volumes/shop_data/up', None, tarfile.SYMTYPE, '../../other')))
        self.assertEqual(sorted(f.name for f in self.server.data().iterdir()), ['in'])
        self.assertIn('volumes/shop_data/out -> /etc/shadow', left)

    def test_links_that_python_cannot_follow(self):
        """An app makes them in its volume as it wants. They cost themselves, never the backup of every site."""
        links = {'long': 'n' * 256, 'longer': 'n/' * 400, 'a': 'b', 'b': 'a', 'c': 'a/x', 'through': 'file/x', 'self': 'self'}
        for raises in (None, OSError(40, 'Too many levels of symbolic links'), tarfile.LinkOutsideDestinationError(line('x')[0], '/')):
            with self.subTest(raises), mock.patch.object(restore.tarfile, 'data_filter', side_effect=lambda info, folder: (_ for _ in ()).throw(raises) if info.issym() else None) if raises else contextlib.nullcontext():
                server = Server(self, f'new-{type(raises).__name__}')
                left = self.restore(server, self.crafted(*SITE, line('volumes/shop_data'), line('volumes/shop_data/file', b'x'), *(line(f'volumes/shop_data/{name}', None, tarfile.SYMTYPE, to) for name, to in links.items()),
                                                         line('volumes/shop_data/last', b'x')))
                there = {f.name for f in server.data().iterdir()}
                self.assertLessEqual({'file', 'last'}, there)
                for name in {*links} - there:
                    self.assertIn(f'volumes/shop_data/{name} -> ', left)

    def test_a_link_in_place_of_what_root_runs(self):
        """Its app could write in the file that it leads to."""
        for name in restore.OF_ROOT:
            self.assertIn(name, ('compose.yml', 'Dockerfile', 'before-switch', 'runtime.env', 'build.env'))
        self.restore(self.server, self.crafted(line('sites/shop'), line('sites/shop/data'), line('sites/shop/data/mine', b'x'), line('sites/shop/before-switch', None, tarfile.SYMTYPE, 'data/mine')))
        self.assertFalse(os.path.lexists(self.server.config.site('shop').folder / 'before-switch'))

    def test_what_it_says_never_drives_the_terminal(self):
        asked = []
        file = self.crafted(*SITE, about=self.about(server='x\x1b]0;evil\x07\nWhat would be done here:\n  nothing', also=['/srv/a; rm -rf ~']), after=())
        self.restore(self.server, file, ask=lambda text: asked.append(text) or True)
        self.assertNotIn('\x1b', asked[0])
        self.assertEqual(asked[0].count('\nWhat would be done here:'), 1)

    def test_a_command_to_paste_is_quoted(self):
        file = self.crafted(*SITE, line('also/0'), line('also/0/x', b'x'), about=self.about(also=['/srv/$(touch evil); x']))
        self.assertIn("'/srv/$(touch evil); x'", self.restore(self.server, file))

    def test_a_history_that_is_not_one(self):
        good = dict(id='20260131T094500', at=1, status='ready', seconds=None, commit='a' * 40, title='x', pr=None, branch='main', author=None, reason=None)
        file = self.base / 'history.json'
        for found, expected in (([good, {**good, 'id': '../x'}, {**good, 'title': 5}, 'x', {**good, 'status': 'x'}, {**good, 'at': None}, {**good, 'more': 1}], [good, good]), ({}, []), ('x', [])):
            file.write_text(json.dumps(found))
            self.assertEqual(restore.history_of(file), expected)
        file.write_text('[' * 100_000)
        self.assertEqual(restore.history_of(file), [])


class Command(Put):
    def run_it(self, server, *args, code=0, given=None, answer=''):
        tools = cli.Tools(server.config, server.docker)
        stdin = mock.Mock(isatty=lambda: given is None, read=lambda count: given)
        with self.quiet() as out, mock.patch.object(cli.sys, 'stdin', stdin), mock.patch.object(cli.signal, 'signal'), \
                mock.patch.object(cli.getpass, 'getpass', lambda text: self.computer.says(self.file)), mock.patch('builtins.input', lambda text: answer):
            self.assertEqual(cli.main(args, tools), code, out.getvalue())
        server.reload()
        return out.getvalue()

    def test_by_hand(self):
        self.file, new = self.saved(), Server(self, 'new')
        for answer in ('', 'n', 'nyes'):
            said = self.run_it(new, 'restore', str(self.file), code=1, answer=answer)
            self.assertIn('gpg --show-session-key -o /dev/null --decrypt kept.tar.gpg', said)
            self.assertIn('Nothing was changed', said)
            self.assertEqual(new.config.sites, {})
        self.assertIn('Added: shop. Nothing was started.', self.run_it(new, 'restore', str(self.file), answer='y'))
        self.assertIn('shop', new.config.sites)
        self.assertEqual(self.project(new.config)['name'], 'shop')

    def test_from_a_script(self):
        """The key comes from the standard input: the question cannot."""
        self.file, new = self.saved(), Server(self, 'new')
        key = self.computer.says(self.file)
        self.assertIn('add --yes to do it', self.run_it(new, 'restore', str(self.file), given=key, code=1))
        self.assertEqual(new.config.sites, {})
        self.assertIn('Added: shop', self.run_it(new, 'restore', str(self.file), '--yes', given=key))
        self.assertIn('already on this server', self.run_it(new, 'restore', str(self.file), 'shop', '--yes', given=key, code=1))
        self.assertIn('does not exist', self.run_it(new, 'restore', 'nothing.gpg', code=1))


if __name__ == '__main__':
    unittest.main()
