"""Env files: what is read in them, what is shown, and an edit that breaks the site."""
import stat
import unittest

from support import SHOP, Case, Shop
from sites import envfiles, logs
from sites.errors import UserError

FILE = r'''# a comment
PLAIN=one
export EXPORTED = two
QUOTED="a \"quoted\" value"  # and a comment
SINGLE='$not {replaced}'
COMMENTED=three # why
URL=https://example.com/#anchor
EMPTY=
KEY="-----BEGIN KEY-----
line one
-----END KEY-----"
LAST=end
'''


class Read(Case):
    def test_values_as_the_app_gets_them(self):
        got = {name: envfiles.bare(value) for name, value in envfiles.entries(FILE)}
        self.assertEqual(got, {
            'PLAIN': 'one', 'EXPORTED': 'two', 'QUOTED': 'a "quoted" value', 'SINGLE': '$not {replaced}', 'COMMENTED': 'three',
            'URL': 'https://example.com/#anchor', 'EMPTY': '', 'KEY': '-----BEGIN KEY-----\nline one\n-----END KEY-----', 'LAST': 'end'})

    def test_a_value_is_hidden_as_every_reader_gives_it(self):
        """Compose, Next.js and Node read these lines, not all in the same way (compose-go dotenv/parser.go, dotenv lib/main.js, node_dotenv.cc)."""
        site = self.configure({'shop': SHOP}).site('shop')
        for line, given in {r'A="pass\$word-long"': 'pass$word-long', r'A="pass\\word-long"': r'pass\word-long', r'A="two\twords-long"': 'two\twords-long',
                            'A=`my_live_51HxYz`': 'my_live_51HxYz', 'A=`one line\nand-another`': 'and-another', 'A=my_live_51HxYz#8': 'my_live_51HxYz',
                            'A: my_live_51HxYz': 'my_live_51HxYz', 'export A: "my_live_51HxYz" # why': 'my_live_51HxYz'}.items():
            with self.subTest(line):
                site.runtime_env.write_text(line + '\n')
                self.assertEqual(logs.clean(f'< {given} >', envfiles.values(site)), '< *** >')

    def test_the_end_of_a_pasted_key_is_not_a_name(self):
        """The dashboard shows the names. base64 ends with "==", "=" or nothing."""
        for end in ('x9Zk3QpLm2==', 'x9Zk3QpLm2a=', 'x9Zk3QpLm2ab'):
            text = f'KEY=-----BEGIN KEY-----\nMIIEvQIBADANBg\n{end}\n-----END KEY-----\nEMPTY=\nLAST=1\n'
            self.assertNotIn('x9Zk3QpLm2', ' '.join(name for name, _ in envfiles.entries(text) if name), end)
        self.assertEqual([name for name, _ in envfiles.entries('A=1\nEMPTY=\nLAST=1\n')], ['A', 'EMPTY', 'LAST'])

    def test_a_value_on_several_lines_ends_where_its_quote_does(self):
        for text, want in {'A="one\n\\"two\\\n"\nB=1': ['"one\n\\"two\\\n"', '1'], 'A="one\n\\\\" # why\nB=1': ['"one\n\\\\" # why', '1'],
                           "A='one\n\"two' x\nB=1": ["'one\n\"two' x", '1']}.items():
            self.assertEqual([value for _, value in envfiles.entries(text)], want, text)

    def test_a_quote_that_is_never_closed(self):
        self.assertEqual([n for n, _ in envfiles.entries('A="open\nB=2\n')], ['A'])


class Change(Case):
    def edit(self, shop, runtime=None, build=None, works=lambda build_changed: True):
        """What `sites env edit` does with an editor that writes these texts."""
        def editor(copies):
            for f, text in zip(copies, (runtime, build)):
                self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
                self.assertEqual(stat.S_IMODE(f.parent.stat().st_mode), 0o700)
                if text is not None:
                    f.write_text(text)
        backs = []
        result = envfiles.change(shop.site, works, lambda: backs.append(shop.site.runtime_env.read_text()), editor)  # append returns None: no problem
        self.assertEqual([p.name for p in shop.site.folder.iterdir() if p.name.startswith('.')], [], 'copies are removed')
        for f in (shop.site.runtime_env, shop.site.build_env):
            self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
        return result, backs

    def setUp(self):
        super().setUp()
        self.shop = Shop(self)
        self.shop.site.runtime_env.write_text('KEY=old\n')

    def test_it_works(self):
        seen = []
        result, backs = self.edit(self.shop, 'KEY=new\n', works=lambda build_changed: not seen.append(build_changed))
        self.assertEqual((result, backs, seen, self.shop.site.runtime_env.read_text()), (True, [], [False], 'KEY=new\n'))

    def test_it_breaks_the_site(self):
        result, backs = self.edit(self.shop, 'KEY=new\n', works=lambda build_changed: False)
        self.assertEqual((result, backs, self.shop.site.runtime_env.read_text()), (False, ['KEY=old\n'], 'KEY=old\n'))

    def test_a_bug_or_ctrl_c(self):
        with self.assertRaises(KeyboardInterrupt):
            self.edit(self.shop, 'KEY=new\n', works=lambda build_changed: (_ for _ in ()).throw(KeyboardInterrupt))
        self.assertEqual(self.shop.site.runtime_env.read_text(), 'KEY=old\n')

    def test_the_old_values_do_not_work_either(self):
        shop = self.shop.started()
        shop.visitors.finds = lambda where, release: f'/ answered 500 with {shop.docker.env.strip()}'
        with self.assertRaisesRegex(UserError, 'EITHER: / answered 500 with KEY=old'):
            shop.do(envfiles.change, shop.site, lambda build_changed: not shop.deployer.restart(shop.site), lambda: shop.deployer.restart(shop.site),
                    lambda copies: copies[0].write_text('KEY=new\n'))
        self.assertEqual(shop.site.runtime_env.read_text(), 'KEY=old\n')
        self.assertEqual(shop.state.get('broken')['reason'], '/ answered 500 with KEY=***', 'the dashboard shows it')

    def test_build_env_alone(self):
        """The version in service never saw the new values: it is not restarted."""
        before = self.shop.site.build_env.read_text()
        seen = []
        result, backs = self.edit(self.shop, build='NEXT_PUBLIC_X=1\n', works=lambda build_changed: seen.append(build_changed))
        self.assertEqual((result, backs, seen, self.shop.site.build_env.read_text()), (None, [], [True], before))

    def test_the_mark_of_build_env(self):
        """It goes in the image, where anyone who has it can read it."""
        site, other = self.shop.site, self.configure({'shop': SHOP, 'blog': {**SHOP, 'domain': 'blog.example.com', 'aliases': []}}).site('blog')
        other.folder.mkdir(parents=True, exist_ok=True)
        marks = []
        for text in ('# nothing yet\n', 'A=1\n', 'A=2\n', 'A=1\n'):
            site.build_env.write_text(text)
            marks.append(envfiles.build_revision(site))
        self.assertEqual((marks[0], marks[1]), ('', marks[3]))
        self.assertNotEqual(marks[1], marks[2])
        self.assertRegex(marks[1], r'^[0-9a-f]{16}$')
        other.build_env.write_text('A=1\n')
        self.assertNotEqual(envfiles.build_revision(other), marks[1], 'each server and site has its key: a value cannot be guessed from the mark')
        self.assertEqual(stat.S_IMODE((site.state / 'state.json').stat().st_mode), 0o600)

    def test_the_cache_is_not_trusted_until_a_build_ends_well(self):
        shop = self.shop
        def built(text, letter, broken=False):
            shop.site.build_env.write_text(text)
            shop.docker.broken = {'build': True} if broken else {}
            shop.deploy(letter)
            return shop.docker.built_with[1]
        self.assertEqual([built('', 'b'), built('', 'c')], [False, False], 'no variable: nothing to do again')
        self.assertEqual([built('A=1\n', 'd'), built('A=1\n', 'e'), built('A=1\n', 'f', broken=True), built('A=1\n', 'g')], [True, False, False, False])
        self.assertEqual([built('A=2\n', 'h', broken=True), built('A=2\n', 'i'), built('A=2\n', 'j')], [True, True, False], 'the first one may have kept old pages')
        self.assertEqual([built('', 'k', broken=True), built('', 'l'), built('', 'm')], [True, True, False], 'the same when the last variable goes')

    def test_nothing_changed(self):
        self.assertEqual(self.edit(self.shop, works=lambda build_changed: self.fail('nothing to apply')), (None, []))

    def test_the_editor_stops(self):
        def editor(copies):
            raise UserError('x')
        with self.assertRaises(UserError):
            envfiles.change(self.shop.site, None, None, editor)
        self.assertEqual(self.shop.site.runtime_env.read_text(), 'KEY=old\n')


if __name__ == '__main__':
    unittest.main()
