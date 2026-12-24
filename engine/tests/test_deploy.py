"""One deployment from start to end, and every way it can go wrong. Docker and the visitors are fake, the rest is real."""
import os
import signal
import time
import unittest
from unittest import mock

from support import Case, Shop, commits
from sites import deploy, logs, store
from sites.errors import UserError


class Forward(Case):
    def test_first_start(self):
        shop = Shop(self).started()
        entry = shop.last()
        self.assertEqual((entry['status'], entry['commit'], entry['pr']), ('ready', 'a' * 40, 7))
        self.assertEqual(shop.docker.running, entry['id'])
        self.assertEqual(shop.docker.source, {'page.txt': 'a' * 40})
        self.assertEqual(sorted(self.routes()), ['shop.yml', 'shop_aliases.yml'])
        project = self.project(shop.config)
        self.assertEqual((project['status'], project['current'], project['auto'], project['alert']), ('online', entry['id'], True, None))
        self.assertTrue(project['releases'][0]['log'])

    def test_order(self):
        """Tried aside before anyone sees it, then checked again through the proxy, this time with the redirects."""
        shop = Shop(self).started()
        release = shop.last()['id']
        self.assertEqual([c for c in shop.docker.calls if c[0] in ('build', 'trial', 'up')], [('build', release), ('trial', release), ('up', release)])
        self.assertEqual(shop.visitors.seen, [('aside', release, False), ('in service', release, True)])

    def test_routes_come_after_the_new_version_runs(self):
        shop, seen = Shop(self), []
        up = shop.docker.up
        shop.docker.up = lambda *args, **kw: (seen.append(self.routes()), up(*args, **kw))
        shop.started()
        self.assertEqual(seen, [{}])

    def test_the_dashboard_sees_the_build(self):
        shop, seen = Shop(self), []
        build = shop.docker.build
        shop.docker.build = lambda *args: (seen.append(self.project(shop.config)), build(*args))
        shop.started()
        self.assertEqual({k: v for k, v in seen[0]['building'].items() if k not in ('since', 'id')}, {'commit': 'aaaaaaa', 'title': 'Change aaaa (#7)', 'pr': 7, 'branch': 'main', 'author': 'ann'})
        self.assertEqual((seen[0]['status'], seen[0]['current']), ('stopped', None))
        self.assertIsNone(self.project(shop.config)['building'])

    def test_the_log_can_be_read_during_the_build(self):
        """The dashboard is told which release is built once its log exists, and the log never shows a value, nor half of one."""
        shop, seen = Shop(self), {}
        shop.site.build_env.write_text('KEY=not-for-everybody\n')
        set_building, build = store.State.set_building, shop.docker.build

        def told(state, value):
            if value:
                seen['id'], seen['exists'] = value['id'], (shop.site.logs / f'{value["id"]}.log').exists()
            set_building(state, value)

        def slow(site, release, source, log, *args):
            log.write('compiling with not-for-every')
            log.flush()
            end = time.monotonic() + 20
            while 'compiling' not in (now := shop.log({'id': release})) and time.monotonic() < end:
                time.sleep(0.01)
            seen['during'] = now
            log.write('body\n')
            build(site, release, source, log, *args)
        shop.docker.build = slow
        with mock.patch.object(store.State, 'set_building', told), mock.patch.object(logs, 'EVERY', 0.02):
            shop.started()
        self.assertEqual((seen['id'], seen['exists']), (shop.last()['id'], True))
        self.assertTrue(seen['during'].endswith('compiling with '), seen['during'])
        self.assertIn('compiling with ***\n', shop.log(shop.last()))
        self.assertEqual([f.name for f in shop.site.logs.iterdir()], [f'{seen["id"]}.log'], 'nothing else is left there')

    def test_a_live_log_that_fails_changes_nothing(self):
        shop = Shop(self)
        with mock.patch.object(logs, 'clean_so_far', side_effect=MemoryError), mock.patch.object(logs, 'EVERY', 0.001):
            shop.started()
        self.assertIn('== put it in service', shop.log(shop.last()))

    def test_the_log_says_how_long_each_step_took(self):
        shop = Shop(self).started()
        steps, end = shop.log(shop.last()).split('== how long it took\n')
        steps = [line[3:] for line in steps.splitlines() if line.startswith('== ')]
        self.assertEqual([line.split(' s  ')[1] for line in end.splitlines()], steps)
        self.assertIn('build', steps)
        shop.docker.broken = {'build': True}
        log = shop.log(shop.deploy('b'))
        self.assertRegex(log, r'(?s)== how long it took\n.* s  build\n.*\nFAILED: the build failed\n$')

    def test_a_site_that_cannot_run_twice(self):
        shop = Shop(self)
        shop.docker.can_try = False
        shop.started()
        self.assertEqual([s[0] for s in shop.visitors.seen], ['in service'])
        self.assertIn('skipped: this site writes in a volume', shop.log(shop.last()))

    def test_before_switch(self):
        shop = Shop(self)
        hook = shop.site.folder / 'before-switch'
        hook.write_text(f'#!/bin/sh\necho saving; echo x > {self.tmp}/saved\n')
        hook.chmod(0o700)
        shop.started()
        self.assertTrue((self.tmp / 'saved').exists())
        hook.write_text('#!/bin/sh\nexit 1\n')
        entry = shop.deploy('b')
        self.assertEqual((entry['status'], entry['reason']), ('failed', 'the before-switch script failed'))
        self.assertEqual(shop.docker.running, shop.state.history()[0]['id'])

    def test_keeps_the_last_five_healthy_releases(self):
        shop = Shop(self, releases={'keep': 5, 'keepFailedLogs': 2, 'buildCache': '1GB'}).started()
        for letter in 'bcd':
            shop.deploy(letter)
        for letter in 'efg':
            shop.docker.broken = {'build': True}
            shop.deploy(letter)
        shop.docker.broken = {}
        for letter in 'hij':
            shop.deploy(letter)
        history = shop.state.history()
        ready = [h['id'] for h in history if h['status'] == 'ready']
        failed = [h['id'] for h in history if h['status'] == 'failed']
        self.assertEqual((len(ready), len(failed)), (7, 3))
        self.assertEqual(shop.docker.images, ready[-5:])
        self.assertEqual({f.stem for f in shop.site.logs.glob('*.log')}, {*ready[-5:], *failed[-2:]})
        self.assertEqual({r['id'] for r in self.project(shop.config)['releases'] if r['log']}, {*ready[-5:], *failed[-2:]})
        self.assertIn(('cache', '1GB'), shop.docker.calls)

    def test_nothing_is_left_behind(self):
        shop = Shop(self)
        (shop.site.state / 'work/20260101T000000').mkdir(parents=True)  # a power cut
        shop.started()
        self.assertFalse(list((shop.site.state / 'work').iterdir()))
        self.assertEqual({f.name for f in shop.site.state.iterdir()}, {'state.json', 'history.json', 'lock', 'work'})


class Failure(Case):
    def fails(self, shop, reason, before='same'):
        """The next deployment fails, for this reason, and visitors keep what they had."""
        was = shop.docker.running
        routes = self.routes()
        entry = shop.deploy('b')
        self.assertEqual(entry['status'], 'failed')
        self.assertIn(reason, entry['reason'])
        self.assertEqual(shop.docker.running, was)
        self.assertEqual(self.routes(), routes)
        self.assertIsNone(shop.docker.trial)
        project = self.project(shop.config)
        self.assertEqual(project['releases'][0]['status'], 'failed')
        self.assertEqual(project['current'], was)
        self.assertIsNone(project['building'])
        self.assertIn('FAILED', shop.log(entry))
        return entry

    def test_build(self):
        shop = Shop(self).started()
        shop.docker.broken = {'build': True}
        self.fails(shop, 'the build failed')

    def test_aside(self):
        shop = Shop(self).started()
        shop.docker.broken = {'trial': True}
        shop.docker.log = 'cannot reach the database'
        entry = self.fails(shop, 'the new version did not start')
        self.assertIn('cannot reach the database', shop.log(entry))

    def test_a_page_aside(self):
        shop = Shop(self).started()
        shop.visitors.finds = lambda where, release: '/about answered 500' if where == 'aside' else None
        self.fails(shop, 'checked aside: /about answered 500')
        self.assertEqual([c for c in shop.docker.calls if c[0] == 'up'], [('up', shop.docker.running)], 'visitors were never on it')

    def test_in_service(self):
        shop = Shop(self).started()
        first = shop.docker.running
        shop.docker.broken = {'up': _Except(first)}
        self.fails(shop, 'the new version did not start in service')

    def test_a_page_in_service(self):
        shop = Shop(self).started()
        first = shop.docker.running
        shop.visitors.finds = lambda where, release: '/ answered 502' if where == 'in service' and release != first else None
        self.fails(shop, 'checked in service: / answered 502')
        self.assertEqual([c[0] for c in shop.docker.calls].count('up'), 3)

    def test_the_way_back_fails_too(self):
        shop = Shop(self).started()
        shop.docker.broken = {'up': True}
        entry = shop.deploy('b')
        self.assertIn('THE VERSION BEFORE COULD NOT BE PUT BACK', entry['reason'])

    def test_the_way_back_is_checked_like_the_rest(self):
        """Something else broke, the database for instance: the previous version comes back, and does not work either."""
        shop = Shop(self).started()
        first = shop.docker.running
        shop.visitors.finds = lambda where, release: '/ answered 500' if where == 'in service' else None
        entry = self.fails(shop, 'THE VERSION BEFORE IS BACK, BUT IT DOES NOT WORK EITHER: / answered 500')
        self.assertEqual(shop.visitors.seen[-1], ('in service', first, True))
        self.assertIn('DOES NOT WORK EITHER', shop.log(entry))
        self.assertTrue(self.project(shop.config)['alert']['broken'])
        # Said until something is seen to work.
        shop.visitors.finds = lambda where, release: None
        shop.do(shop.deployer.restart, shop.site)
        shop.deployer.report()
        self.assertIsNone(self.project(shop.config)['alert'])

    def test_disk(self):
        shop = Shop(self).started()
        self.addCleanup(setattr, deploy, 'ROOM', deploy.ROOM)
        deploy.ROOM = 1 << 62
        self.fails(shop, 'less than 3 GB free')
        deploy.ROOM = 1
        shop.docker.free = 0
        self.fails(shop, 'less than 3 GB free')  # Docker can write on a disk of its own
        shop.docker.free = 2
        self.assertEqual(shop.deploy('d')['status'], 'ready')

    def test_first_start(self):
        """Nothing to go back to: the container is removed and the domain has no route."""
        shop = Shop(self)
        shop.visitors.finds = lambda where, release: '/ answered 500' if where == 'in service' else None
        entry = shop.do(shop.branch.start)
        self.assertEqual(entry['status'], 'failed')
        self.assertIsNone(shop.docker.running)
        self.assertEqual(self.routes(), {})
        self.assertIsNone(shop.state.get('trusted'))
        self.assertEqual(self.project(shop.config)['status'], 'stopped')
        shop.visitors.finds = lambda where, release: None
        shop.started()  # and it can be started again

    def test_stopped_in_the_middle(self):
        """Ctrl+C or a shutdown while the new version goes in service."""
        shop = Shop(self).started()
        first, up = shop.docker.running, shop.docker.up

        def interrupted(site, release, *args, **kw):
            up(site, release, *args, **kw)
            if release != first:
                os.kill(os.getpid(), signal.SIGINT)
        shop.docker.up = interrupted
        with self.assertRaises(KeyboardInterrupt), self.quiet():
            shop.deploy('b')
        self.assertEqual(shop.docker.running, first)
        self.assertIn('stopped before the end', shop.last()['reason'])
        self.assertEqual(self.project(shop.config)['current'], first)

    def test_stopped_again_on_the_way_back(self):
        """A second Ctrl+C does not leave the site without its version."""
        shop = Shop(self).started()
        first, up = shop.docker.running, shop.docker.up

        def impatient(site, release, *args, **kw):
            os.kill(os.getpid(), signal.SIGINT)
            up(site, release, *args, **kw)
        shop.docker.up = impatient
        with self.assertRaises(KeyboardInterrupt), self.quiet():
            shop.deploy('b')
        self.assertEqual(shop.docker.running, first)
        self.assertEqual(shop.last()['status'], 'failed')
        self.assertIs(signal.getsignal(signal.SIGINT), signal.default_int_handler)

    def test_a_bug_of_the_engine_also_goes_back(self):
        shop = Shop(self).started()
        first = shop.docker.running
        shop.visitors.finds = lambda where, release: 1 / 0 if where == 'in service' and release != first else None
        entry = self.fails(shop, 'stopped before the end (ZeroDivisionError)')
        self.assertIn('Traceback', shop.log(entry))

    def test_one_at_a_time(self):
        shop = Shop(self)
        with store.lock(shop.site), self.assertRaisesRegex(UserError, 'another deployment is running'):
            shop.do(shop.branch.start)


class Cut(Case):
    """The switch is done or half done, and nothing says how it ended."""

    def full(self, shop, on):
        """The disk is full from the moment this returns true."""
        write = store.write_text

        def refuse(path, text, *args, **kw):
            if on(str(path), text):
                raise OSError(28, 'No space left on device')
            write(path, text, *args, **kw)
        patch = mock.patch.object(store, 'write_text', refuse)
        patch.start()
        self.addCleanup(patch.stop)
        return patch

    def poll(self, shop):
        with mock.patch('sites.branch.refusal', lambda *args: None):  # these commits are not in a real repo
            return shop.do(shop.branch.poll)

    def cut(self, shop, letter='b'):
        """The power goes as soon as the new version runs: nothing after that is done, not even the way back."""
        up = shop.docker.up

        def last(*args, **kw):
            up(*args, **kw)
            raise SystemExit
        shop.docker.up = last
        with mock.patch.object(shop.deployer, '_back', lambda *a, **kw: ''), mock.patch.object(store.State, 'add', side_effect=SystemExit), self.assertRaises(SystemExit):
            shop.deploy(letter)
        shop.docker.up = up

    def test_the_history_cannot_be_written(self):
        """The new version is in service and works. Its line comes at the next look, and merges go on."""
        shop = Shop(self).started()
        patch = self.full(shop, lambda path, text: path.endswith('history.json'))
        with self.assertRaises(OSError):
            shop.deploy('b')
        self.assertFalse(list((shop.site.state / 'work').iterdir()), 'nothing stays in the work folder')
        with self.assertRaises(OSError):
            self.poll(shop)
        patch.stop()
        live = shop.docker.running
        self.assertNotIn(live, [h['id'] for h in shop.state.history()])
        self.poll(shop)
        self.assertEqual([h['status'] for h in shop.state.history()], ['ready'] * 3, 'its line, then the branch is built again')
        self.assertEqual(shop.state.history()[1]['id'], live)
        self.assertEqual(shop.state.get('trusted'), 'b' * 40)
        self.assertIsNone(shop.state.get('blocked'))

    def test_nothing_changes_when_the_switch_cannot_be_noted(self):
        shop = Shop(self).started()
        first = shop.docker.running
        self.full(shop, lambda path, text: '"switching": {' in text)
        entry = shop.deploy('b')
        self.assertEqual((entry['status'], shop.docker.running), ('failed', first))
        self.assertEqual([c for c in shop.docker.calls if c[0] == 'up'], [('up', first)], 'the version in service was not touched')

    def test_power_cut(self):
        """The version that runs is checked: it stays if it works, or the one before comes back."""
        for works in (True, False):
            with self.subTest(works=works):
                shop = Shop(self).started() if works else shop
                first = shop.docker.running
                self.cut(shop, 'b' if works else 'c')
                new = shop.docker.running
                self.assertNotEqual(new, first)
                shop.visitors.finds = lambda where, release: None if works or release != new else '/ answered 500'
                trusted = shop.state.get('trusted')
                shop.do(shop.deployer.settle, shop.site)
                self.assertEqual((shop.last()['id'], shop.last()['status'], shop.docker.running), (new, 'ready', new) if works else (new, 'failed', first))
                self.assertEqual(shop.state.get('trusted'), trusted, 'nothing is trusted because of a power cut')
                self.assertIsNone(shop.state.get('switching'))
                if not works:
                    self.assertIn(f'/ answered 500. {first} is back in service', shop.last()['reason'])

    def test_power_cut_with_no_container_left(self):
        """Compose removes the old container before it makes the new one."""
        shop = Shop(self).started()
        first = shop.docker.running
        self.cut(shop)
        shop.docker.running = None
        shop.do(shop.deployer.settle, shop.site)
        self.assertEqual((shop.docker.running, shop.last()['status']), (first, 'failed'))

    def test_power_cut_at_the_first_start(self):
        shop = Shop(self)
        up = shop.docker.up
        shop.docker.up = lambda *a, **kw: (up(*a, **kw), (_ for _ in ()).throw(SystemExit))
        with mock.patch.object(shop.deployer, '_back', lambda *a, **kw: ''), mock.patch.object(store.State, 'add', side_effect=SystemExit), self.assertRaises(SystemExit):
            shop.do(shop.branch.start)
        shop.docker.up = up
        shop.started()
        self.assertEqual(sorted(self.routes()), ['shop.yml', 'shop_aliases.yml'])
        self.assertEqual([h['status'] for h in shop.state.history()], ['ready', 'ready'])

    def test_many_failures_never_hide_the_version_in_service(self):
        shop = Shop(self).started()
        shop.deploy('b')
        before, live = [h['id'] for h in shop.state.history()]
        failed = [dict(shop.last(), id=f'20990101T{n:06}', status='failed', reason='x') for n in range(300)]
        for some in range(0, 300, 50):
            shop.state.replace_history(shop.state.history() + failed[some:some + 50])
        self.assertEqual(len(shop.state.history()), 202)
        self.assertEqual([h['id'] for h in shop.state.history()][:3], [before, live, failed[100]['id']])
        shop.deployer.report()
        project = self.project(shop.config)
        self.assertEqual((project['current'], len(project['releases'])), (live, 50))
        self.assertEqual(self.poll(shop)['status'], 'ready', 'merges still arrive')
        shop.do(shop.deployer.put_back, shop.site)
        shop.do(shop.deployer.put_back, shop.site)
        self.assertEqual(shop.docker.running, before)


class _Except:
    """Every release but one."""
    def __init__(self, one):
        self.one = one

    def __contains__(self, release):
        return release != self.one


class Rollback(Case):
    def shop(self, letters='bc'):
        shop = Shop(self).started()
        for letter in letters:
            self.assertEqual(shop.deploy(letter)['status'], 'ready')
        return shop, [h['id'] for h in shop.state.history()]

    def test_the_dashboard_marks_the_restored_line(self):
        shop, ids = self.shop()
        entry = shop.do(shop.deployer.put_back, shop.site)
        self.assertEqual(shop.docker.running, ids[1])
        project = self.project(shop.config)
        self.assertEqual(project['current'], entry['id'])
        self.assertNotIn(entry['id'], ids)
        self.assertEqual((project['releases'][0]['id'], project['releases'][0]['status'], project['releases'][0]['commit']), (entry['id'], 'restored', 'bbbbbbb'))
        self.assertFalse(project['releases'][0]['log'])

    def test_no_build(self):
        shop, ids = self.shop()
        shop.docker.calls.clear()
        shop.do(shop.deployer.put_back, shop.site, ids[0])
        self.assertEqual(shop.docker.calls, [('up', ids[0])])

    def test_twice_then_forward(self):
        shop, ids = self.shop()
        shop.do(shop.deployer.put_back, shop.site)
        shop.do(shop.deployer.put_back, shop.site)
        self.assertEqual(shop.docker.running, ids[0])
        shop.do(shop.deployer.put_back, shop.site, ids[2])
        self.assertEqual(shop.docker.running, ids[2])
        self.assertEqual(self.project(shop.config)['current'], shop.last()['id'])

    def test_to_a_release_that_does_not_work_any_more(self):
        shop, ids = self.shop()
        shop.visitors.finds = lambda where, release: '/ answered 500' if release == ids[1] else None
        with self.assertRaisesRegex(UserError, f'{ids[2]} is back in service.*--force'):
            shop.do(shop.deployer.put_back, shop.site)
        self.assertEqual(shop.docker.running, ids[2])
        self.assertEqual(len(shop.state.history()), 3)
        shop.do(shop.deployer.put_back, shop.site, None, True)
        self.assertEqual(shop.docker.running, ids[1])

    def test_neither_works(self):
        """The release put back fails, and the one that was in service does not come back well: both are said, and it stays said."""
        shop, ids = self.shop()
        shop.visitors.finds = lambda where, release: f'/ answered 500 on {release}'
        with self.assertRaisesRegex(UserError, f'500 on {ids[1]}.*{ids[2]} IS BACK, BUT IT DOES NOT WORK EITHER: / answered 500 on {ids[2]}'):
            shop.do(shop.deployer.put_back, shop.site)
        self.assertEqual([s[1] for s in shop.visitors.seen[-2:]], [ids[1], ids[2]])
        shop.deployer.report()
        alert = self.project(shop.config)['alert']
        self.assertEqual((alert['broken'], alert['commit']), (True, 'ccccccc'))
        shop.docker.broken = {'up': True}
        with self.assertRaisesRegex(UserError, f'AND {ids[2]} COULD NOT BE PUT BACK'):
            shop.do(shop.deployer.put_back, shop.site)

    def test_the_next_merge_deploys_again(self):
        shop, _ = self.shop()
        shop.do(shop.deployer.put_back, shop.site)
        self.assertEqual(shop.deploy('d')['status'], 'ready')
        self.assertEqual(self.project(shop.config)['current'], shop.last()['id'])

    def test_the_release_put_back_is_never_cleaned_up(self):
        shop, ids = self.shop('bcde')
        shop.do(shop.deployer.put_back, shop.site, ids[0])
        shop.config.keep = 2  # the person wants fewer releases from now on
        shop.docker.broken = {'build': True}
        shop.deploy('f')
        self.assertEqual(shop.docker.images, [ids[0], *ids[-2:]])


if __name__ == '__main__':
    unittest.main()
