"""`sites export` then `sites import` on another server: the sites arrive whole, no secret leaves, and nothing that exists is changed."""
import io
import json
import shutil
import stat
import unittest
from unittest import mock

from support import SHOP, Case
from sites import cli, config as settings, envfiles, move, newsite
from sites.errors import UserError

SECRET, SHORT = 'sk-a-long-secret-nobody-may-see', 'pw42'
BLOG = {'repo': 'git@github.com:me/blog.git', 'domain': 'blog.example.com', 'port': 8080}


class Move(Case):
    def setUp(self):
        super().setUp()
        self.old = self.configure({'shop': {**SHOP, 'auto': False}, 'blog': BLOG}, server={'name': 'old'}, github={'app': '123'})
        shop = self.old.site('shop')
        shop.runtime_env.write_text(f'KEY="{SECRET}"\nPASSWORD={SHORT}\nNODE_ENV=production\n# WAITS=\n')
        shop.build_env.write_text(f'NEXT_PUBLIC_NAME={SECRET}2\n')
        hook = shop.folder / 'before-switch'
        hook.write_text('#!/bin/sh\necho production\n')
        hook.chmod(0o755)
        (shop.folder / 'data').mkdir()
        (shop.folder / 'photo.png').write_bytes(b'\x89PNG\xff')
        for name in ('other.env', 'runtime.env.save', 'runtime.env~', 'server.pem.old'):  # the last three: what an editor or a person leaves
            (shop.folder / name).write_text('KEY=the-value-of-last-year')
        (shop.folder / 'link').symlink_to('/etc/passwd')
        self.here, self.tmp = self.tmp, self.tmp / 'new'  # the other server
        self.new = self.configure(server={'name': 'new'}, proxy={'mode': 'direct'})

    def copied(self):
        """What goes from one server to the other, as text."""
        return json.loads(json.dumps(move.export(self.old)))

    def test_no_secret_leaves(self):
        text = json.dumps(self.copied())
        for value in (SECRET, SHORT, '123', 'last-year'):
            self.assertNotIn(value, text)
        shop = self.copied()['sites']['shop']
        self.assertEqual(shop['variables'], {'runtime.env': ['KEY', 'PASSWORD', 'NODE_ENV', 'WAITS'], 'build.env': ['NEXT_PUBLIC_NAME']})
        self.assertEqual(shop['left'], ['data', 'link', 'other.env', 'photo.png', 'runtime.env.save', 'runtime.env~', 'server.pem.old'])

    def test_a_secret_written_in_another_file_stops_it(self):
        with open(self.old.site('shop').folder / 'compose.yml', 'a') as f:
            f.write(f'# {SECRET}\n')
        with self.assertRaisesRegex(UserError, 'compose.yml holds the value of a variable of shop') as e:
            move.export(self.old)
        self.assertNotIn(SECRET, str(e.exception))

    def test_the_sites_arrive_whole(self):
        config, added, here = move.bring(self.new, self.copied())
        self.assertEqual((added, here), (['shop', 'blog'], []))
        config = settings.load(config.file)
        self.assertEqual((config.server_name, config.app, config.data['proxy']), ('new', None, {'mode': 'direct'}), 'the server stays what it is')
        for name in ('shop', 'blog'):
            self.assertEqual(config.data['sites'][name], self.old.data['sites'][name])
        old, new = self.old.site('shop'), config.site('shop')
        self.assertEqual((new.folder / 'Dockerfile').read_text(), (old.folder / 'Dockerfile').read_text())
        self.assertIn(f'file: {new.folder}/build.env', (new.folder / 'compose.yml').read_text(), 'its folder is not at the same place here')
        self.assertNotIn(str(old.folder), (new.folder / 'compose.yml').read_text())
        for f, mode in {'before-switch': 0o755, 'compose.yml': 0o644, 'runtime.env': 0o600, 'build.env': 0o600}.items():
            self.assertEqual(stat.S_IMODE((new.folder / f).stat().st_mode), mode, f)
        self.assertEqual((envfiles.names(new.runtime_env), envfiles.waiting(new.runtime_env)), ([], ['KEY', 'PASSWORD', 'NODE_ENV', 'WAITS']))
        self.assertFalse(newsite.started(new))

    def test_what_previews_could_read_there_is_closed_here(self):
        """Somebody looked at that folder on the other server. The one of the same name here may hold anything."""
        self.tmp = self.here
        previews = {'branches': ['dev'], 'contexts': ['/srv/articles']}
        self.old = self.configure({'shop': {**SHOP, 'previews': previews}, 'blog': {**BLOG, 'previews': {'branches': ['dev']}}}, previews={'domain': 'example.dev'})
        self.tmp = self.here / 'new'
        self.new = self.configure(previews={'domain': 'example.dev'}, proxy={'mode': 'direct'})
        said, _ = self.run_it(self.new, 'import', given=json.dumps(self.copied()))
        sites = json.loads(self.new.file.read_text())['sites']
        self.assertEqual((sites['shop']['previews'], sites['blog']['previews']), ({'branches': ['dev']}, {'branches': ['dev']}))
        self.assertIn('The folders that the previews of shop could read there are closed here, until you look at them: sites previews shop allow', said)
        self.assertNotIn('previews of blog could', said)

    def test_a_site_added_while_the_other_server_answers(self):
        """`ssh old sites export | sites import` waits for a password: what someone adds here meanwhile stays."""
        class Slow(io.StringIO):
            def read(given, *size):
                self.new.file.write_text(json.dumps({**self.new.data, 'sites': {'docs': {**BLOG, 'domain': 'docs.example.com'}}}))
                return io.StringIO.read(given, *size)
        with mock.patch('sys.stdin', Slow(json.dumps(self.copied()))), self.quiet():
            cli.cmd_import(cli.Tools(self.new, mock.Mock()), None)
        self.assertEqual(sorted(settings.load(self.new.file).sites), ['blog', 'docs', 'shop'])

    def test_what_exists_is_never_changed(self):
        self.new = self.configure({'shop': {**SHOP, 'port': 4000}}, proxy={'mode': 'direct'})
        self.new.site('shop').runtime_env.write_text('KEY=here\n')
        blog = self.new.sites_folder / 'blog'
        blog.mkdir()
        (blog / 'Dockerfile').write_text('mine')
        config, added, here = move.bring(self.new, self.copied())
        self.assertEqual((added, here, config.site('shop').port), (['blog'], ['shop'], 4000))
        self.assertEqual((config.site('shop').runtime_env.read_text(), (blog / 'Dockerfile').read_text()), ('KEY=here\n', 'mine'))
        self.assertEqual(move.bring(config, self.copied())[1:], ([], ['shop', 'blog']))

    def test_refused_before_anything_is_written(self):
        def wrong(change):
            document = self.copied()
            change(document, document['sites']['shop'])
            return document
        before = self.new.file.read_text()
        for document, reason in (([], 'not written by'), ({'version': 1}, 'not written by'), (wrong(lambda d, s: d.update(version=2)), 'another version'),
                                 (wrong(lambda d, s: s['files'].update({'../../etc/cron.d/x': {'text': '', 'run': False}})), 'is not a file of a site'),
                                 (wrong(lambda d, s: s['files'].update({'runtime.env': {'text': '', 'run': False}})), 'is not a file of a site'),
                                 (wrong(lambda d, s: s['files'].update({'x': 'text'})), 'not written by'), (wrong(lambda d, s: s['variables'].update({'runtime.env': ['A\nB=1']})), 'not written by'),
                                 (wrong(lambda d, s: s['settings'].update(domain='x`)')), 'is not a domain'), (wrong(lambda d, s: d['sites'].update({'../x': s})), 'a name is made of'),
                                 (wrong(lambda d, s: s['settings'].update(domain='blog.example.com')), 'belongs to both')):
            with self.subTest(reason), self.assertRaisesRegex(UserError, reason):
                move.bring(self.new, document)
        self.assertEqual((self.new.file.read_text(), list(self.new.sites_folder.iterdir())), (before, []))

    def run_it(self, config, *args, given='', code=0):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch('sys.stdin', io.StringIO(given)), mock.patch('sys.stdout', out), mock.patch('sys.stderr', err):
            self.assertEqual(cli.main(args, cli.Tools(config, mock.Mock())), code, out.getvalue() + err.getvalue())
        return out.getvalue(), err.getvalue()

    @unittest.skipUnless(shutil.which('ssh-keygen'), 'needs ssh-keygen')
    def test_the_two_commands(self):
        document, said = self.run_it(self.old, 'export')
        self.assertIn(f'copy it yourself if the site needs it: {self.here}/opt/sites/shop/data', said)
        said, _ = self.run_it(self.new, 'import', given=document)
        for words in ('Added: shop, blog. Nothing was started', 'sites github connect', 'github.com/me/blog/settings/keys', 'ssh-ed25519 ', 'variables of shop.', 'shop/data of the other server',
                      'sites start shop && sites check shop --local'):
            self.assertIn(words, said)
        self.assertIn('Already here', self.run_it(settings.load(self.new.file), 'import', given=document)[0])
        for given in ('', 'x', '{}'):
            self.assertIn('not written by `sites export`', self.run_it(self.new, 'import', given=given, code=1)[1])


if __name__ == '__main__':
    unittest.main()
