"""`sites remove`: what leaves, what stays, a cut in the middle, and the site that comes back."""
import json
import unittest
from unittest import mock

from support import SHOP, Case, FakeDocker, Shop
from sites import cli, newsite, previews
from sites.branch import Branch
from sites.errors import UserError
from sites.errors import UserError
from sites.store import State

BLOG = {'repo': 'https://github.com/me/blog.git', 'domain': 'blog.example.com', 'aliases': []}


class Removal(Case):
    def shop(self, **settings):
        shop = Shop(self, settings=settings).started()
        shop.site.runtime_env.write_text('KEY=kept\n')
        shop.tools = cli.Tools(shop.config, shop.docker)
        shop.tools.deployer = shop.deployer
        return shop

    def sites(self, shop, *args, typed=None):
        """(exit code, what it says). `typed`: what a person answers, or None when there is nobody."""
        with self.quiet() as out, mock.patch('sys.stdin.isatty', return_value=typed is not None), mock.patch('builtins.input', return_value=typed):
            code = cli.main(args, shop.tools)
        return code, out.getvalue()

    def test_what_leaves_and_what_stays(self):
        shop = self.shop()
        for file in (shop.site.key, shop.site.key.with_name('shop.pub')):
            file.parent.mkdir(exist_ok=True)
            file.write_text('made up')
        self.assertIn('shop.yml', self.routes())
        code, said = self.sites(shop, 'remove', 'shop', typed='shop')
        self.assertEqual((code, self.routes(), json.loads(shop.config.file.read_text())['sites']), (0, {}, {}))
        self.assertIsNone(shop.docker.running)
        for gone in (shop.site.state, shop.site.logs, shop.site.key, shop.site.key.with_name('shop.pub')):
            self.assertFalse(gone.exists(), gone)
        self.assertEqual(shop.site.runtime_env.read_text(), 'KEY=kept\n')
        self.assertEqual(self.state(shop.config)['projects'], [])
        for part in ('example.com', f'rm -r {shop.site.folder}', 'docker volume rm site-shop_data', 'me/shop/settings/keys'):
            self.assertIn(part, said)

    def test_nothing_without_the_name_typed_back(self):
        shop = self.shop()
        for args, typed in ((['remove', 'shop'], None), (['remove', 'shop'], 'y'), (['remove', 'shop'], ''), (['remove', 'blog', '--yes'], None)):
            with self.subTest(args=args, typed=typed):
                self.assertEqual(self.sites(shop, *args, typed=typed)[0], 1)
                self.assertTrue(shop.docker.running and self.routes() and cli.managed(shop.site))

    def test_one_that_was_never_started(self):
        """Prepared to take the place of a container that another tool runs, then given up: that container is not ours."""
        shop = Shop(self, settings={'docker': {'container': 'web', 'project': 'stack', 'image': 'web-app'}})
        shop.docker.running, shop.docker.images = 'theirs', ['20260102T000000']
        shop.tools = cli.Tools(shop.config, shop.docker)
        code, said = self.sites(shop, 'remove', 'shop', '--yes')
        self.assertEqual(code, 0)
        self.assertIn('no container is touched', said)
        self.assertEqual((shop.docker.running, shop.docker.images), ('theirs', ['20260102T000000']))
        self.assertEqual(json.loads(shop.config.file.read_text())['sites'], {})

    def test_a_cut_then_the_same_command(self):
        """Half of it is done: no timer puts the site back, and the command still knows it."""
        shop = self.shop()
        shop.docker.broken = {'take_down': True}
        self.assertEqual(self.sites(shop, 'remove', 'shop', '--yes')[0], 1)
        self.assertIn('shop', json.loads(shop.config.file.read_text())['sites'])
        self.assertEqual(self.routes(), {})
        shop.repo.commits.append('b' * 40)
        self.assertIsNone(shop.do(shop.branch.poll))
        shop.docker.broken = {}
        self.assertEqual(self.sites(shop, 'remove', 'shop', '--yes')[0], 0)
        self.assertFalse(shop.site.state.exists())
        self.assertIsNone(shop.docker.running, 'the second time too, it knows that these containers are ours')

    def test_a_timer_that_read_the_config_before(self):
        shop = self.shop()
        self.sites(shop, 'remove', 'shop', '--yes')
        shop.repo.commits.append('b' * 40)
        late = Branch(shop.config, shop.deployer, shop.site, shop.repo)
        self.assertIsNone(shop.do(late.poll))
        self.assertIsNone(shop.docker.running)

    def test_the_other_sites_and_what_was_saved_meanwhile(self):
        shop = self.shop()
        data = json.loads(shop.config.file.read_text())
        shop.config.file.write_text(json.dumps({**data, 'sites': {**data['sites'], 'blog': BLOG}}))
        (shop.config.routes_folder / 'mine.yml').write_text('# mine\n')
        (shop.config.routes_folder / 'shop_aliases.yml').write_text('# not written by sites\n')
        self.sites(shop, 'remove', 'shop', '--yes')
        self.assertEqual(json.loads(shop.config.file.read_text())['sites'], {'blog': BLOG})
        self.assertEqual(set(self.routes()), {'mine.yml', 'shop_aliases.yml'})

    def test_a_network_that_was_there_before_the_site(self):
        shop = self.shop(docker={'network': 'web'})
        self.sites(shop, 'remove', 'shop', '--yes')
        self.assertEqual([name for step, name in shop.docker.calls if step == 'network'], ['site-shop__previews'])

    def test_a_network_that_another_site_uses(self):
        """Taking the proxy out of it would cut the visitors of the other one."""
        shop = self.shop()
        data = json.loads(shop.config.file.read_text())
        shop.config.file.write_text(json.dumps({**data, 'sites': {**data['sites'], 'blog': {**BLOG, 'docker': {'network': 'site-shop'}}}}))
        shop.config = shop.deployer.config = shop.tools.config = cli.settings.load(shop.config.file)
        self.sites(shop, 'remove', 'shop', '--yes')
        self.assertEqual([name for step, name in shop.docker.calls if step == 'network'], ['site-shop__previews'])

    def test_one_that_something_else_took_back(self):
        """The person went back to the tool before, which made the container again under the same name: it is the live site, and it is not ours."""
        shop = self.shop(docker={'project': 'stack'})
        shop.docker.running = 'latest'
        before = shop.config.file.read_text(), self.routes(), shop.state.get('trusted')
        code, said = self.sites(shop, 'remove', 'shop', '--yes')
        self.assertEqual((code, shop.docker.running), (1, 'latest'))
        self.assertIn('did not put in service', said)
        self.assertEqual((shop.config.file.read_text(), self.routes(), shop.state.get('trusted')), before)

    def test_a_start_that_was_cut(self):
        """Its container is ours, although no line of the history says so yet."""
        shop = self.shop()
        last = shop.state.history()[-1]
        shop.state.replace_history([])
        shop.state.update(switching={**last, 'before': None})
        self.assertEqual(self.sites(shop, 'remove', 'shop', '--yes')[0], 0)
        self.assertIsNone(shop.docker.running)

    def test_no_site_has_the_folder_of_the_engine(self):
        """The logs and the state of every site are in /var/lib/sites/deploys: a site of that name would take them all away with it."""
        paths = {'state': str(self.tmp / 'state'), 'deploys': str(self.tmp / 'state/deploys')}
        with self.assertRaisesRegex(UserError, 'deploys is a folder of the engine'):
            cli.settings.Config({'paths': paths, 'sites': {'deploys': BLOG}})
        cli.settings.Config({'paths': paths, 'sites': {'deploy': BLOG}})

    def test_its_previews_leave_too_even_when_they_were_turned_off(self):
        shop = self.shop()
        place = shop.site.shared.state / 'pr-12'
        place.mkdir(parents=True)
        code, said = self.sites(shop, 'remove', 'shop', '--yes')
        self.assertEqual(code, 0)
        self.assertIn('its 1 preview too', said)
        self.assertIn(('remove', 'shop__pr-12'), shop.docker.calls)

    def test_it_comes_back(self):
        """The name is free again, with its data, or for another site."""
        shop = self.shop(port=4000, previews={'contexts': ['/srv/articles']})
        self.sites(shop, 'remove', 'shop', '--yes')
        kept = json.loads((shop.site.folder / 'settings-before.json').read_text())
        self.assertEqual((kept['port'], kept['domain'], kept['previews']), (4000, SHOP['domain'], {}), 'what its previews could read is looked at again')
        config = cli.settings.load(shop.config.file)
        newsite.taken(config, 'shop', 'https://github.com/Me/Shop.git', None, [SHOP['domain']])
        with self.assertRaisesRegex(UserError, 'holds the data of an older site'):
            newsite.taken(config, 'shop', 'https://github.com/me/other.git', None, ['other.example.com'])

    def test_a_start_that_waited_for_the_end(self):
        shop = self.shop()
        self.sites(shop, 'remove', 'shop', '--yes')
        code, said = self.sites(shop, 'start', 'shop')
        self.assertEqual((code, shop.docker.running), (1, None))
        self.assertIn('no site named shop', said)


if __name__ == '__main__':
    unittest.main()
