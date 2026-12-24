"""A server that ran sites before this engine: its route files, its containers, its releases."""
import os
import stat
import threading
import unittest

from support import Case, Shop, commits
from sites import adopt, proxy, store
from sites.errors import UserError

THEIRS = 'http:\n  routers:\n    old:\n      rule: "Host(`{}`)"\n      service: old\n'
OLD, OLDER = '20260102T000000', '20260101T000000'


class Routes(Case):
    """Files of someone else in the folder of the proxy."""

    def put(self, name, *domains):
        f = self.tmp / 'opt/proxy/routes' / name
        f.write_text(THEIRS.format('`) || Host(`'.join(domains)))
        return f

    def test_a_first_start_stops_before_the_build(self):
        for name, domain in {'shop.yml': 'other.example.com', 'old.yml': 'www.example.com', 'old-alias.yaml': 'example.com', 'deep.toml': 'WWW.example.com'}.items():
            with self.subTest(name):
                shop = Shop(self)
                f = self.put(name, domain)
                before = self.routes()
                entry = shop.do(shop.branch.start)
                self.assertEqual(entry['status'], 'failed')
                self.assertIn('--take-over', entry['reason'])
                self.assertEqual(shop.docker.calls and [c for c in shop.docker.calls if c[0] == 'build'], [])
                self.assertEqual(self.routes(), before)
                f.unlink()

    def test_take_over(self):
        """The old files stay in place while the new version is built and tried, then leave a copy."""
        shop = Shop(self)
        same, other = self.put('shop.yml', 'www.example.com'), self.put('old-redirect.yml', 'example.com')
        os.chmod(same, 0o640)
        before, seen = self.routes(), []
        up = shop.docker.up
        shop.docker.up = lambda *args, **kw: (seen.append(self.routes()), up(*args, **kw))
        self.assertEqual(shop.do(shop.branch.start, True)['status'], 'ready')
        self.assertEqual(seen, [before])
        after = self.routes()
        self.assertEqual(set(after), {'shop.yml', 'shop_aliases.yml', 'shop.yml.before-sites', 'old-redirect.yml.before-sites'})
        self.assertTrue(after['shop.yml'].startswith(proxy.OURS))
        self.assertEqual(after['shop.yml.before-sites'], before['shop.yml'])
        self.assertEqual(stat.S_IMODE((same.parent / 'shop.yml.before-sites').stat().st_mode), 0o640)
        self.assertFalse(other.exists())
        self.assertEqual(shop.deploy('b')['status'], 'ready')  # and the next deployment has nothing to say about them

    def test_take_over_fails(self):
        """The old site is back, with its own files."""
        shop = Shop(self)
        self.put('shop.yml', 'www.example.com')
        self.put('old-redirect.yml', 'example.com')
        before = self.routes()
        shop.visitors.finds = lambda where, release: '/ answered 404' if where == 'in service' else None
        self.assertEqual(shop.do(shop.branch.start, True)['status'], 'failed')
        self.assertEqual(self.routes(), before)
        self.assertIsNone(shop.docker.running)

    def test_a_file_that_also_serves_others_is_never_taken(self):
        shop = Shop(self)
        self.put('all.yml', 'www.example.com', 'blog.example.org')
        before = self.routes()
        self.assertIn('also answers for blog.example.org', shop.do(shop.branch.start, True)['reason'])
        self.assertEqual(self.routes(), before)

    def test_a_copy_from_another_time_is_not_lost(self):
        shop = Shop(self)
        self.put('shop.yml', 'www.example.com')
        (self.tmp / 'opt/proxy/routes/shop.yml.before-sites').write_text('something else\n')
        self.assertIn('move it away first', shop.do(shop.branch.start, True)['reason'])

    def test_files_that_do_not_matter(self):
        shop = Shop(self)
        self.put('blog.yml', 'blog.example.org')
        (self.tmp / 'opt/proxy/routes/note.yml').write_text('# was Host(`www.example.com`)\nhttp: {}\n')
        (self.tmp / 'opt/proxy/routes/shop.yml.bak').write_text(THEIRS.format('www.example.com'))
        shop.started()

    def test_a_middleware_the_proxy_does_not_have(self):
        shop = Shop(self, settings={'middlewares': ['slow-down@file']})
        self.assertIn('defines the middleware slow-down@file', shop.do(shop.branch.start)['reason'])
        (self.tmp / 'opt/proxy/routes/mine.yml').write_text('http:\n  middlewares:\n    slow-down:\n      rateLimit: { average: 5 }\n')
        shop.started()
        for text in self.routes().values():
            self.assertNotIn('ratelimit@file', text)
        self.assertIn('middlewares: [slow-down@file, shop_aliases]', self.routes()['shop_aliases.yml'])

    def test_the_folder_of_routes(self):
        shop = Shop(self)
        shop.config.routes_folder = self.tmp / 'nowhere'
        self.assertIn('set paths.routes', shop.do(shop.branch.start)['reason'])

    def test_aliases_removed_from_the_config(self):
        shop = Shop(self).started()
        shop.site.aliases = []
        self.assertIsNotNone(proxy.put(shop.config, shop.site))
        self.assertEqual(set(self.routes()), {'shop.yml'})
        self.assertIsNone(proxy.put(shop.config, shop.site), 'nothing to write the second time')

    def test_a_file_of_someone_else_with_the_name_of_our_old_aliases(self):
        """It has nothing to do with this site: it stays as it is, byte for byte."""
        shop = Shop(self, settings={'aliases': []})
        theirs = self.tmp / 'opt/proxy/routes/shop_aliases.yml'
        theirs.write_text(THEIRS.format('another-site.example.org'))
        theirs.chmod(0o640)
        before = theirs.read_bytes()
        shop.started()
        self.assertEqual(set(self.routes()), {'shop.yml', 'shop_aliases.yml'})
        self.assertEqual((theirs.read_bytes(), stat.S_IMODE(theirs.stat().st_mode)), (before, 0o640))

    def test_two_commands_never_write_the_routes_together(self):
        """`sites connect` does not hold the lock of a site: it waits for the folder."""
        shop = Shop(self).started()
        shop.site.aliases = []
        done = []
        with store.alone(shop.config.state_folder / 'routes.lock'):
            other = threading.Thread(target=lambda: done.append(proxy.put(shop.config, shop.site)))
            other.start()
            other.join(0.2)
            self.assertEqual((done, set(self.routes())), ([], {'shop.yml', 'shop_aliases.yml'}))
        other.join(5)
        self.assertEqual(set(self.routes()), {'shop.yml'})
        done[0]()
        self.assertEqual(set(self.routes()), {'shop.yml', 'shop_aliases.yml'}, 'and the way back takes the same lock')


class Adopt(Case):
    """A container that already runs, made by another tool."""

    def setUp(self):
        super().setUp()
        self.shop = Shop(self, letters='abc')
        self.shop.docker.images, self.shop.docker.running = [OLDER, OLD], OLD
        self.routes_folder = self.tmp / 'opt/proxy/routes'
        (self.routes_folder / 'shop.yml').write_text(THEIRS.format('www.example.com'))
        (self.routes_folder / 'shop-redirect.yml').write_text(THEIRS.format('example.com'))

    def adopt(self, commit=commits('b')[0]):
        return self.shop.do(adopt.adopt, self.shop.config, self.shop.deployer, self.shop.branch, commit)

    def refused(self, reason, **kw):
        before = self.routes()
        with self.assertRaisesRegex(UserError, reason):
            self.adopt(**kw)
        self.assertEqual(self.routes(), before)
        self.assertEqual(self.shop.state.history(), [])
        self.assertIsNone(self.shop.state.get('trusted'))
        self.assertEqual(self.shop.docker.running, OLD)

    def test_nothing_restarts_and_the_old_releases_stay(self):
        replaced = self.adopt()
        self.assertEqual([f.name for f in replaced], ['shop-redirect.yml', 'shop.yml'])
        self.assertEqual([c for c in self.shop.docker.calls if c[0] != 'join'], [])
        project = self.project(self.shop.config)
        self.assertEqual((project['current'], project['status'], project['auto']), (OLD, 'online', True))
        self.assertEqual([(r['id'], r['status'], r['commit']) for r in project['releases']], [(OLD, 'ready', 'bbbbbbb'), (OLDER, 'ready', None)])
        entry = self.shop.do(self.shop.deployer.put_back, self.shop.site)
        self.assertEqual((self.shop.docker.running, entry['release']), (OLDER, OLDER))

    def test_the_next_deployment(self):
        self.adopt()
        entry = self.shop.do(self.shop.branch.redeploy)
        self.assertEqual((entry['status'], entry['commit']), ('ready', 'b' * 40))
        self.shop.docker.broken = {'build': True}
        self.shop.deploy('d')
        self.assertEqual(self.shop.docker.running, entry['id'])

    def test_the_first_deployment_fails(self):
        """The container of the other tool comes back, from its image."""
        self.adopt()
        self.shop.visitors.finds = lambda where, release: '/ answered 500' if release != OLD else None
        self.assertEqual(self.shop.do(self.shop.branch.redeploy)['status'], 'failed')
        self.assertEqual(self.shop.docker.running, OLD)
        self.assertEqual(self.project(self.shop.config)['current'], OLD)

    def test_an_image_without_a_release_name(self):
        self.shop.docker.images, self.shop.docker.running = [], 'latest'
        self.adopt()
        release = self.shop.last()['id']
        self.assertEqual((self.shop.docker.images, self.shop.docker.running), ([release], release))
        self.assertEqual(self.project(self.shop.config)['current'], release)

    def test_an_image_docker_does_not_name(self):
        self.shop.docker.images, self.shop.docker.running = [], 'latest'
        self.shop.docker.name_running_image = lambda site, release: None
        before = self.routes()
        with self.assertRaisesRegex(UserError, 'Docker still says latest. No route was changed'):
            self.adopt()
        self.assertEqual((self.routes(), self.shop.state.get('trusted')), (before, None))

    def test_history_written_before(self):
        """What a person brought from the tool before is kept, and completed."""
        line = dict(id=OLDER, at=1767225600000, status='ready', seconds=12, commit='c' * 40, title='Older (#1)', pr=1, reason=None)
        self.shop.state.replace_history([line])
        self.adopt()
        self.assertEqual(self.shop.state.history()[0], line)
        self.assertEqual([h['id'] for h in self.shop.state.history()], [OLDER, OLD])

    def test_refused_when_names_do_not_match(self):
        self.shop.docker.not_ours = 'site-shop belongs to the compose project web, the config says shop'
        self.refused('compose project web.*sites.shop.docker')

    def test_refused_when_the_site_is_already_broken(self):
        self.shop.visitors.finds = lambda where, release: '/ answered 500'
        self.refused('/ answered 500. No route and no container was changed')

    def test_refused_when_the_new_routes_do_not_work(self):
        ours = lambda: (self.routes_folder / 'shop.yml').read_text().startswith(proxy.OURS)  # noqa: E731
        self.shop.visitors.finds = lambda where, release: '/ answered 404' if ours() else None
        self.refused('/ answered 404. The routes are back as they were')

    def test_refused_for_a_commit_nobody_knows(self):
        self.refused('is not a commit of', commit='1234567')

    def test_refused_when_the_proxy_does_not_run(self):
        self.shop.docker.proxy_runs = False
        self.refused('does not run')

    def test_start_is_not_adopt(self):
        """Names written in the config are those of a container somebody else started: a first start would replace it."""
        shop = Shop(self, settings={'docker': {'container': 'web-app-1'}})
        shop.docker.running = OLD
        with self.assertRaisesRegex(UserError, 'sites adopt shop'):
            shop.do(shop.branch.start, True)
        self.assertEqual((shop.docker.running, shop.docker.calls), (OLD, []))

    def test_only_once(self):
        self.adopt()
        with self.assertRaisesRegex(UserError, 'already managed'):
            self.adopt()


if __name__ == '__main__':
    unittest.main()
