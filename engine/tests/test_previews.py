"""Previews: which ones exist, what they never get from production, and how they leave."""
import concurrent.futures
import contextlib
import errno
import json
import os
import pathlib
import re
import socket
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from support import ENGINE, SHOP, Case, FakeDocker, FakeVisitors, GitHub, Keys
from sites import check, cli, config as settings, deploy, doctor, envfiles, outside, previews, source
from sites.branch import Branch
from sites.config import Preview
from sites.docker import Docker, build_command, cgroup, preview_config, texts
from sites.errors import StepFailed, UserError
from sites.shell import CommandFailed, run, run_watched
from sites.source import Repo
from sites.store import State, lock

ON = {'pullRequests': True, 'branches': ['dev'], 'most': 2}
SECRET = 'my_live_51H8xQ2eZvKYlo2C'
a, b, c, d, e = (letter * 40 for letter in 'abcde')


def shop(**settings):
    return {'shop': {**SHOP, 'previews': ON, **settings}}


class Settings(Case):
    def refused(self, said, sites=None, **more):
        with self.assertRaisesRegex(UserError, said):
            self.configure(sites or shop(), **{'previews': {'domain': 'example.dev'}, **more})

    def test_the_address_and_every_name(self):
        config = self.configure(shop(), previews={'domain': 'example.dev'})
        site = config.site('shop')
        one = Preview(config, site, 'pr-12', 'any/näme', 12)
        self.assertEqual((one.domain, one.container, one.trial, one.images), ('pr-12-shop.example.dev', 'site-shop__pr-12', 'trial-shop__pr-12', 'sites/shop__pr-12'))
        self.assertEqual((one.aliases, one.copies, one.side_by_side, one.check['sitemap']), ([], 1, False, None))
        for name in ('container', 'project', 'network', 'images', 'trial', 'route', 'state', 'logs', 'folder', 'runtime_env', 'build_env', 'cache'):
            self.assertNotEqual(getattr(one, name), getattr(site, name), name)

    def test_off_by_default(self):
        site = self.configure({'shop': SHOP}).site('shop')
        self.assertFalse(site.has_previews)

    def test_what_is_refused(self):
        self.refused('name the domain they answer under', previews={'domain': ''})
        for domain in ('*.example.dev', 'https://example.dev', 'Example.dev', 'example', 'a`)||Host(`b.dev'):
            self.refused('is not a domain', previews={'domain': domain})
        self.refused('is the branch of production', shop(previews={'branches': ['main']}))
        for branch in ('pr-12', 'PR/12', '/x', '..', 'a b'):
            self.refused('cannot have a preview', shop(previews={'branches': [branch]}))
        self.refused('too long', shop(previews={'branches': ['x' * 60]}))
        self.refused('already used by shop', shop(previews={'branches': ['a-b', 'a/b']}))
        self.refused('most must be from 1 to 10', shop(previews={**ON, 'most': 0}))

    def test_no_address_is_ever_shared(self):
        other = {**SHOP, 'aliases': [], 'previews': {}}
        self.refused('already used by blog', {**shop(), 'blog': {**other, 'domain': 'dev-shop.example.dev'}})
        self.refused('could be the preview of a pull request of shop', {**shop(), 'blog': {**other, 'domain': 'pr-3-shop.example.dev'}})
        # The branch "x-dev" of shop, and the branch "x" of dev-shop.
        self.refused('already used by', {'shop': {**SHOP, 'previews': {'branches': ['x-dev']}}, 'dev-shop': {**other, 'domain': 'b.example.com', 'previews': {'branches': ['x']}}})
        # The branch "pr-3-my" of shop, and the pull request 3 of my-shop.
        self.refused('could be the preview of a pull request of my-shop',
                     {'shop': {**SHOP, 'previews': {'branches': ['pr-3-my']}}, 'my-shop': {**other, 'domain': 'b.example.com', 'previews': {'pullRequests': True}}})


class WhichOnes(Case):
    def setUp(self):
        super().setUp()
        self.site = self.configure(shop(), previews={'domain': 'example.dev'}).site('shop')

    def found(self, **refs):
        named, pulls = previews.candidates({name.replace('__', '/'): commit for name, commit in refs.items()}, self.site)
        return [(v.key, v.branch, v.commit) for v in named], [(v.key, v.branch, v.pull_request, v.commit) for v in pulls]

    def test_open_pull_requests_and_named_branches(self):
        self.assertEqual(self.found(**{'refs__heads__main': a, 'refs__heads__dev': b, 'refs__heads__new': c, 'refs__pull__4__head': c, 'refs__pull__4__merge': d}),
                         ([('dev', 'dev', b)], [('pr-4', 'new', 4, c)]))

    def test_never_a_fork_nor_what_is_closed(self):
        main = {'refs__heads__main': a}
        for name, refs in {
            'the tip of no branch of this repo: a fork': {'refs__pull__5__head': e, 'refs__pull__5__merge': d},
            'merged or closed': {'refs__heads__new': c, 'refs__pull__4__head': c},
            'its branch went on, or was deleted': {'refs__heads__new': b, 'refs__pull__4__head': c, 'refs__pull__4__merge': d},
            'nothing that is not online': {'refs__pull__4__head': a, 'refs__pull__4__merge': d},
            'a branch without a pull request': {'refs__heads__new': c},
            'a ref made to look like one': {'refs__heads__refs__pull__9__merge': c, 'refs__pull__09__merge': c, 'refs__pull__09__head': c, 'refs__pull__x__merge': c},
        }.items():
            with self.subTest(name):
                self.assertEqual(self.found(**main, **refs), ([], []))

    def test_one_commit_has_one_preview(self):
        refs = {'refs__heads__main': a, 'refs__heads__dev': b, 'refs__heads__new': c, 'refs__pull__4__head': c, 'refs__pull__4__merge': d,
                'refs__pull__6__head': c, 'refs__pull__6__merge': d, 'refs__pull__7__head': b, 'refs__pull__7__merge': d}
        self.assertEqual([p[0] for p in self.found(**refs)[1]], ['pr-4'], 'two pull requests of one branch, and dev to main')
        refs |= {'refs__heads__other': e, 'refs__pull__5__head': e, 'refs__pull__5__merge': d}
        self.assertEqual([p[0] for p in self.found(**refs)[1]], ['pr-5', 'pr-4'])

    def test_names_of_a_stranger_are_text(self):
        _, pulls = self.found(**{'refs__heads__main': a, 'refs__heads__\x9b31mred': c, 'refs__pull__4__head': c, 'refs__pull__4__merge': d})
        self.assertEqual(pulls[0][1], '31mred')

    def test_who_leaves(self):
        hour = previews.PATIENCE
        leave = lambda here, wanted, pulls=(), left=None, most=2: previews.leaving(here, wanted, pulls, left or {}, most, hour * 10)  # noqa: E731
        self.assertEqual(leave(['dev', 'pr-1'], {'dev', 'pr-1'}), [])
        self.assertEqual(leave(['dev'], set()), ['dev'], 'its branch is gone, or left the config')
        self.assertEqual(leave(['pr-1'], set(), {'pr-1'}), ['pr-1'], 'open, but others are newer')
        self.assertEqual(leave(['pr-1'], set()), [], 'a conflict hides it for a while')
        self.assertEqual(leave(['pr-1'], set(), left={'pr-1': hour * 9}), ['pr-1'])
        self.assertEqual(leave(['pr-2', 'pr-1'], {'pr-7'}), ['pr-1'], 'it only waits where there is room')
        self.assertEqual(leave(['pr-1'], set(), most=0), ['pr-1'], 'turned off')


class ComposeFile(Case):
    """What goes from the compose file of a site to the one of its previews."""

    def setUp(self):
        super().setUp()
        self.config = self.configure(shop(), previews={'domain': 'example.dev'})
        self.site = self.config.site('shop')
        self.preview = Preview(self.config, self.site, 'pr-12', 'new', 12)
        self.site.runtime_env.write_text(f'PAY_KEY={SECRET}\nPORT=3000\nHOST=db.internal\n')
        self.site.build_env.write_text('NEXT_PUBLIC_API=https://api.example.com/v1\n')

    def resolved(self, build=None, **service):
        """compose.yml of the Next.js template, as `docker compose config` gives it."""
        folder = self.site.folder
        return {'name': 'site-shop', 'networks': {'edge': {'name': 'site-shop', 'external': True}}, 'secrets': {'buildenv': {'name': 'x', 'file': f'{folder}/build.env'}}, 'services': {'site': {
            'image': 'sites/shop:none', 'container_name': 'site-shop', 'restart': 'unless-stopped', 'user': '1000:1000', 'read_only': True, 'tmpfs': ['/tmp:size=64m'],
            'environment': {'PAY_KEY': SECRET, 'PORT': '3000', 'HOST': 'db.internal'}, 'security_opt': ['no-new-privileges:true'], 'cap_drop': ['ALL'], 'mem_limit': '1073741824', 'cpus': 2,
            'pids_limit': 256, 'networks': {'edge': None}, 'build': {'context': '/', 'dockerfile': f'{folder}/Dockerfile', 'secrets': [{'source': 'buildenv'}], **(build or {})}, **service}}}

    def made(self, **more):
        return preview_config(self.resolved(**more), self.site, self.preview)

    def test_nothing_of_production(self):
        made = self.made(ports=[{'target': 3000, 'published': '80'}], extra_hosts=['db:10.0.0.5'], secrets=[{'source': 'buildenv'}], configs=[{'source': 'x'}], devices=['/dev/sda'], privileged=True,
                         cap_add=['SYS_ADMIN'], pid='host', ipc='host', network_mode='host', group_add=['docker'], labels={'x': SECRET}, volumes=[{'type': 'bind', 'source': '/content', 'target': '/c', 'read_only': True}])
        service, everything = made['services']['site'], json.dumps(made)
        for word in (SECRET, 'db.internal', 'api.example.com', f'{self.site.folder}/runtime.env', f'{self.site.folder}/build.env', '/content', '10.0.0.5', '"site-shop"', 'sites/shop:'):
            self.assertNotIn(word, everything)
        self.assertEqual(set(service), {'image', 'build', 'container_name', 'restart', 'networks', 'env_file', 'environment', 'user', 'security_opt', 'cap_drop', 'pids_limit', 'cpus', 'mem_limit', 'logging',
                                        'cgroup_parent', 'oom_score_adj', 'read_only', 'tmpfs'})
        self.assertEqual(service['environment'], {'PORT': '3000', 'SITES_ENV': 'preview', 'SITES_URL': 'https://pr-12-shop.example.dev'})
        self.assertEqual((service['env_file'], made['secrets']), ([str(self.site.shared.runtime_env)], {'buildenv': {'file': str(self.site.shared.build_env)}}))
        self.assertEqual((service['cap_drop'], service['security_opt'], service['cpus'], service['mem_limit'], service['cgroup_parent']),
                         (['ALL'], ['no-new-privileges:true'], 1, 1 << 30, 'sitespreviews.slice'))
        self.assertEqual(made['networks'], {'previews': {'external': True, 'name': 'site-shop__previews'}})

    def test_what_it_writes_does_not_fill_the_disk(self):
        """Docker keeps everything a container prints, without an end, on a server that does not say otherwise."""
        self.assertEqual(self.made()['services']['site']['logging'], {'driver': 'local', 'options': {'max-size': '20m', 'max-file': '5'}})

    def test_its_build_stops_before_production_lacks_room(self):
        """At 1 GB, as for production, the next merge would be refused: a build starts with 3 GB."""
        self.preview.access = 'preview:x'
        for site, free, said in ((self.preview, 3.9, 'less than 4 GB'), (self.site, 3.9, None), (self.site, 0.9, 'less than 1 GB')):
            with mock.patch.object(Docker, 'compose', lambda *args, **kw: json.dumps(self.resolved())), mock.patch('sites.docker.run', lambda *args, **kw: '/'), \
                    mock.patch('sites.docker.run_watched', lambda args, watch, **kw: watch()), mock.patch('sites.docker.room', lambda *folders: free * (1 << 30)):  # noqa: B023
                with self.subTest((site.name, free)), self.assertRaisesRegex(StepFailed, said) if said else contextlib.nullcontext():
                    Docker().build(site, '1', '/', None)

    def test_what_it_writes_reaches_a_terminal_as_text(self):
        """OSC 52 puts words in the clipboard of whoever looks: nobody has read the code of a preview, and an app in service may have been taken over."""
        self.preview.access = 'preview:x'
        tools = self.tmp / 'tools'
        tools.mkdir()
        (tools / 'docker').write_text("#!/bin/sh\nprintf 'one\\033]52;c;cm0gLXJmIC8=\\007\\n'; printf 'two\\033[2J\\n' >&2\n")
        (tools / 'docker').chmod(0o755)
        for site in (self.preview, self.site):
            with self.subTest(site.name), mock.patch.dict(os.environ, PATH=f'{tools}:{os.environ["PATH"]}'), mock.patch.object(Docker, '_gives', return_value=True), self.quiet() as said:
                Docker().follow_logs(site, False)
            self.assertEqual(said.getvalue(), 'one\ntwo\n')

    def test_never_root(self):
        for given, used in ((None, '1000:1000'), ('', '1000:1000'), ('root', '1000:1000'), ('0', '1000:1000'), ('0:0', '1000:1000'), ('101:101', '101:101')):
            self.assertEqual(self.made(user=given)['services']['site']['user'], used)

    def test_sites_that_can_have_none(self):
        for said, more in {
            'writes in a volume': dict(volumes=[{'type': 'volume', 'source': 'data', 'target': '/data'}]),
            'its Dockerfile comes from the repo': dict(build={'dockerfile': 'Dockerfile'}),
            'Dockerfile comes from the repo': dict(build={'dockerfile': f'{self.site.folder}/../blog/Dockerfile'}),
            'reads "x" .* outside of the repo': dict(build={'additional_contexts': {'x': '/srv'}}),
            'build.privileged': dict(build={'privileged': True}),
            'holds the value of a variable of production': dict(build={'args': {'KEY': SECRET}}),
            'value of a variable': dict(command=['serve', f'--key={SECRET}']),
        }.items():
            with self.subTest(said), self.assertRaisesRegex(UserError, said):
                self.made(**more)
        self.site.runtime_env.write_text("PAY_KEY='pa$sw0rd-of-production'\n")
        with self.assertRaisesRegex(UserError, 'value of a variable'):  # as `docker compose config` writes it
            self.made(command=['serve', '--key=pa$$sw0rd-of-production'])
        two = self.resolved()
        two['services']['db'] = {}
        with self.assertRaisesRegex(UserError, 'several services'):
            preview_config(two, self.site, self.preview)
        other = self.resolved(build={'secrets': [{'source': 'npmrc'}]})
        other['secrets']['npmrc'] = {'file': '/root/.npmrc'}
        with self.assertRaisesRegex(UserError, 'another secret than build.env'):
            preview_config(other, self.site, self.preview)

    def test_the_dockerfile_must_tell_builds_apart(self):
        """Without the mark, Docker gives production what was compiled with the variables of a preview."""
        file = self.site.folder / 'Dockerfile'
        for text, right in (('FROM x\nRUN --mount=type=secret,id=buildenv npm run build\n', False), ('FROM x\nRUN --mount=type=secret,id=a x\nARG SITES_BUILD_ENV\n', False),
                            ('FROM x\nARG SITES_BUILD_ENV=""\nRUN --mount=type=secret,id=a x\n', True), ('FROM nginx\nCOPY . /\n', True)):
            file.write_text(text)
            if right:
                self.made()
            else:
                with self.subTest(text), self.assertRaisesRegex(UserError, 'needs the line "ARG SITES_BUILD_ENV"'):
                    self.made()
        for template in ('nextjs', 'node', 'static', 'html'):
            file.write_text((ENGINE / f'templates/{template}/Dockerfile').read_text())
            self.made()

    def test_its_builds_leave_nothing_to_production(self):
        previews.offer(self.site)
        marks, folders = {}, {}
        for site in (self.site, self.preview, Preview(self.config, self.site, 'pr-13', 'x', 13)):
            args = build_command(self.resolved(), site, site.image('1'), envfiles.build_revision(site))
            marks[site.name] = next(x for x in args if x.startswith('SITES_BUILD_ENV'))
            folders[site.name] = next(x for x in args if 'CACHE_MOUNT_NS' in x)
            self.assertEqual(args[args.index('--cgroup-parent') + 1], '/sitesbuild.slice' if site is self.site else '/sitesbuild.slice/sitesbuild-previews.slice')
        self.assertEqual(folders, {'shop': 'BUILDKIT_CACHE_MOUNT_NS=sites:shop', 'shop__pr-12': 'BUILDKIT_CACHE_MOUNT_NS=sites:shop__previews', 'shop__pr-13': 'BUILDKIT_CACHE_MOUNT_NS=sites:shop__previews'})
        self.assertEqual(marks['shop__pr-12'], 'SITES_BUILD_ENV=preview')
        self.site.shared.build_env.write_text(self.site.build_env.read_text())  # the same values: still another mark
        self.assertNotEqual(envfiles.build_revision(self.preview).removeprefix('preview'), envfiles.build_revision(self.site))
        self.site.build_env.write_text('')
        self.assertNotEqual(envfiles.build_revision(self.site), 'preview')

    def test_slices(self):
        self.assertEqual([cgroup(n) for n in ('sitesbuild.slice', 'sitesbuild-previews.slice')], ['/sitesbuild.slice', '/sitesbuild.slice/sitesbuild-previews.slice'])
        self.assertEqual(texts({'a': ['b', 1, {'c': None}]}), ['a', 'b', 'c'])

    def test_production_keeps_its_memory(self):
        docker = Docker()
        with mock.patch.object(Docker, 'compose', lambda *args, **kw: json.dumps(self.resolved())):
            with mock.patch('sites.docker.free_memory', lambda: 3 << 30):
                docker.fits_next_to_production(self.preview, 'x')
            with mock.patch('sites.docker.free_memory', lambda: 1.9 * (1 << 30)), self.assertRaisesRegex(Exception, 'not enough memory for one more preview: it needs 2.0 GB'):
                docker.fits_next_to_production(self.preview, 'x')


class Compose:
    """The docker program, for a site whose compose.yml is written in JSON: `compose config` gives paths as compose does (absContextPath and
    absPath in compose-go), and a build only leaves its command here."""

    def __init__(self):
        self.built, self.at_the_last_moment, self.root = None, lambda: None, '/var/lib/docker'

    def run(self, args, *, env=None, **kw):
        if args[0] == 'systemctl':
            self.at_the_last_moment()  # the command of the build is made, and not started
        if 'config' not in args:
            return f'{self.root}\n' if 'info' in args else ''
        file = pathlib.Path(args[args.index('-f') + 1])
        given = lambda found: '\ue000' if found[0] == '$$' else env.get(found[1]) or found[2]  # noqa: E731
        resolved = json.loads(re.sub(r'\$\$|\$\{(\w+):[-?]([^}]*)\}', given, file.read_text()))

        def path(value):
            if value is None or '://' in value or value.startswith(('service:', 'github.com/', 'git@')):
                return value
            return value if os.path.isabs(value) else value and os.path.normpath(file.parent / value)
        for service in resolved['services'].values():
            build = service['build']
            build['context'] = path(build['context'])
            build['additional_contexts'] = {name: path(value) for name, value in build.get('additional_contexts', {}).items()}
        return json.dumps(resolved, ensure_ascii=False).replace('\ue000', '$$')

    def run_watched(self, args, watch, **kw):
        self.built = args


class Contexts(Case):
    """A site whose compose.yml is as the test says, one preview of it, and a server whose files all belong to root."""

    def setUp(self):
        super().setUp()
        self.docker, self.server, self.owners = Compose(), self.tmp / 'srv', {}
        for name, value in {'sites.docker.run': self.docker.run, 'sites.docker.run_watched': self.docker.run_watched, 'sites.outside.about': self.about}.items():
            change = mock.patch(name, value)
            change.start()
            self.addCleanup(change.stop)
        (self.server / 'articles').mkdir(parents=True)
        self.start()

    def about(self, path):
        """lstat, on a server where root made everything but `owners`. What is above the folder of the test is of the machine that runs it."""
        found, inside = os.lstat(path), pathlib.Path(path).is_relative_to(self.tmp)
        return SimpleNamespace(st_uid=self.owners.get(str(path), 0), st_size=found.st_size, st_mode=found.st_mode if inside else 0o040755)

    def start(self, **settings):
        blog = {**SHOP, 'domain': 'blog.example.com', 'aliases': [], 'docker': {'image': 'old/web-app'}}
        self.config = self.configure({**shop(**settings), 'blog': blog}, previews={'domain': 'example.dev'})
        self.site = self.config.site('shop')
        self.preview = Preview(self.config, self.site, 'pr-12', 'new', 12)
        self.site.runtime_env.write_text(f'PAY_KEY={SECRET}\n')
        self.clone = self.preview.state / 'work/1/source'
        (self.clone / self.site.subdir).mkdir(parents=True, exist_ok=True)
        (self.site.folder / 'Dockerfile').write_text('FROM node:24-alpine AS deps\n# FROM python:3\nFROM --platform=linux/amd64 docker.io/library/nginx\nfrom deps\nFROM base\n')

    def asked(self, contexts, **more):
        """What the previews get from a compose.yml with these contexts. Writes their compose file, as previews.py does."""
        (self.site.folder / 'compose.yml').write_text(json.dumps({'services': {'site': {'image': '${SITE_IMAGE:?x}', 'build': {
            'context': '${SITE_SOURCE:-.}', 'dockerfile': f'{self.site.folder}/Dockerfile', 'secrets': [{'source': 'buildenv'}], 'additional_contexts': contexts}, **more}},
            'secrets': {'buildenv': {'file': str(self.site.build_env)}}}))
        made = Docker().preview(self.site, self.preview)
        (self.preview.folder / 'compose.yml').write_text(made)
        return json.loads(made)['services']['site']['build'].get('additional_contexts')

    def build(self):
        """The --build-context of the command, from the compose file of the preview."""
        self.docker.built = None
        Docker().build(self.preview, '1', self.clone / self.site.subdir, None, clone=self.clone)
        return [value for option, value in zip(self.docker.built, self.docker.built[1:]) if option == '--build-context']

    def refused(self, said, value, name='articles'):
        with self.subTest(value):
            with self.assertRaisesRegex(UserError, said) as found:
                self.asked({name: value})
            return str(found.exception)
        return ''


class ExtraContexts(Contexts):
    """build.additional_contexts: what a branch that nobody merged may read during its build, from the compose file of the site to the command."""
    PINNED = f'docker-image://ghcr.io/me/articles:2@sha256:{"0a" * 32}'

    def test_a_folder_of_the_commit(self):
        for folder in ('content/articles', 'a$$b', 'a b'):
            (self.clone / folder.replace('$$', '$')).mkdir(parents=True)
        self.assertEqual(self.asked({'articles': '${SITE_SOURCE:-.}/content/articles', 'all': '${SITE_SOURCE:-.}', 'price': '${SITE_SOURCE:-.}/a$$b', 'node:24': '${SITE_SOURCE:-.}/a b'}),
                         {'articles': '${SITE_SOURCE:-.}/content/articles', 'all': '${SITE_SOURCE:-.}/.', 'price': '${SITE_SOURCE:-.}/a$$b', 'node:24': '${SITE_SOURCE:-.}/a b'})
        self.assertEqual(self.build(), [f'articles={self.clone}/content/articles', f'all={self.clone}', f'price={self.clone}/a$b', f'node:24={self.clone}/a b'])
        command = ' '.join(map(str, self.docker.built))
        for word in (SECRET, str(self.site.build_env), str(self.site.runtime_env)):
            self.assertNotIn(word, command)
        self.assertIn(f'id=buildenv,src={self.site.shared.build_env}', command)

    def test_a_folder_next_to_the_one_that_is_built(self):
        """A monorepo: the folder of the site is apps/web, and the clone starts two folders above."""
        self.start(subdir='apps/web')
        (self.clone / 'packages/ui').mkdir(parents=True)
        self.assertEqual(self.asked({'ui': '${SITE_SOURCE:-.}/../../packages/ui'}), {'ui': '${SITE_SOURCE:-.}/../../packages/ui'})
        self.assertEqual(self.build(), [f'ui={self.clone}/packages/ui'])
        self.refused('outside of the repo', '${SITE_SOURCE:-.}/../../../ui')

    def test_never_a_folder_of_the_server(self):
        for value in (f'{self.server}/articles', '/', '/var/run', str(self.site.folder), '.', './articles', '../blog', str(self.site.state / 'repo.git'), str(self.site.runtime_env), './build.env',
                      '${SITE_SOURCE:-.}/..', '${SITE_SOURCE:-.}/../build.log', '${SITE_SOURCE:-.}/a/../../../../etc', '${SITE_SOURCE:-.}-other', 'local:articles', 'input:articles', '~/articles'):
            said = self.refused(r'^its build reads "articles" \(build.additional_contexts\) outside of the repo', value)
            self.assertNotIn(str(self.tmp), said)

    def test_never_an_address(self):
        """Nor what is in it: the dashboard shows the reason, and this one has a token."""
        for value in ('https://ghp_16CharsOrMore1234:x@example.com/articles.git', 'http://10.0.0.5/a.tar', 'git://example.com/a.git', 'ssh://git@example.com/a.git', 'git@github.com:me/articles.git',
                      'github.com/me/articles', 'oci-layout:///srv/articles', f'oci-layout://{self.server}/articles@sha256:{"0a" * 32}', 'Docker-Image://node', 'file:///srv', '', None):
            said = self.refused('from a place that is not the repo', value)
            for word in ('ghp_', 'example.com', '10.0.0.5', '/srv'):
                self.assertNotIn(word, said)

    def test_images(self):
        pinned = f'docker-image://node@sha256:{"0a" * 32}'
        right = {'articles': self.PINNED, 'a': pinned, 'b': 'docker-image://node:24-alpine', 'c': 'docker-image://docker.io/library/node:24-alpine', 'd': 'docker-image://nginx:latest'}
        self.assertEqual(self.asked(right), right)
        self.assertEqual(self.build(), [f'{name}={value}' for name, value in right.items()])
        for value in ('articles', 'node:22', 'node', 'python:3', 'deps', f'sha256:{"0a" * 32}', '0a' * 32, 'node@sha256:0a0a', f'node@sha256:{"0A" * 32}', f'node@sha256:{"0a" * 32}0', f'-x@sha256:{"0a" * 32}', ''):
            self.refused('an image without its digest', f'docker-image://{value}')

    def test_a_from_that_is_a_context_names_no_image(self):
        """`FROM base` reads the context "base": nothing says that production reads an image of this name."""
        self.refused('an image without its digest', 'docker-image://base', name='base')
        self.refused('an image without its digest', 'docker-image://base:latest', name='docker.io/library/base')

    def test_never_an_image_of_a_site(self):
        """Docker looks on this server first. Not with a digest, nor when the Dockerfile of the site starts from it."""
        with open(self.site.folder / 'Dockerfile', 'a') as f:
            f.write('FROM sites/shop:20260101T000000\nFROM old/web-app:latest\n')
        self.preview.images_here |= {'library/shop'}
        for name in ('shop:1', 'docker.io/library/shop', 'sites/shop:20260101T000000', 'sites/shop', f'sites/shop@sha256:{"0a" * 32}', 'docker.io/sites/shop:20260101T000000', 'index.docker.io/sites/gone:1', 'sites/shop__pr-3:1', 'old/web-app',
                     f'old/web-app:1@sha256:{"0a" * 32}', 'docker.io/old/web-app:latest'):
            self.refused('an image that this server made for a site', f'docker-image://{name}')

    def test_never_another_service_or_target(self):
        """The second one is what compose makes of the first in some places: a folder next to compose.yml."""
        for value in ('service:api', 'service:site', 'target:web', f'{self.site.folder}/target:web'):
            self.refused('make it a stage of the Dockerfile', value)

    def test_a_name_says_nothing_else(self):
        for name in ('x=/etc', '-x', '', 'a b', 'x\n', 'x,src=/etc'):
            self.refused('a name that Docker does not take', self.PINNED, name)

    def test_links_are_followed_first(self):
        """Git keeps links, and a branch can hold any. source.stay_inside refuses the commit before: this is the second lock."""
        (self.clone / 'real').mkdir()
        (self.clone / 'file').write_text('x')
        self.asked({'articles': '${SITE_SOURCE:-.}/articles'})
        link = self.clone / 'articles'
        for target, said in ((self.server / 'articles', 'outside of the repo'), ('/', 'outside of the repo'), ('..', 'outside of the repo'), ('../../../../..', 'outside of the repo'), (self.site.folder, 'outside of the repo'),
                             (self.site.build_env, 'outside of the repo'), ('file', 'this commit has no such folder'), ('articles', 'this commit has no such folder'), ('gone', 'this commit has no such folder'),
                             (None, 'this commit has no such folder'), ('real', None), ('./real/../real', None)):
            link.unlink(missing_ok=True)
            if target:
                link.symlink_to(target)
            with self.subTest(target), self.assertRaisesRegex(UserError, said) if said else contextlib.nullcontext():
                self.assertEqual(self.build(), [f'articles={self.clone}/real'], 'the folder, not the link')
            self.assertEqual(self.docker.built is None, bool(said), 'nothing is built')

    def test_a_link_on_the_way(self):
        (self.clone / 'content').symlink_to(self.server)
        self.asked({'articles': '${SITE_SOURCE:-.}/content/articles'})
        with self.assertRaisesRegex(UserError, 'outside of the repo'):
            self.build()

    def test_what_changes_after_the_check_changes_nothing(self):
        (self.clone / 'real').mkdir()
        link = self.clone / 'articles'
        link.symlink_to('real')
        self.asked({'articles': '${SITE_SOURCE:-.}/articles'})

        def swap():
            link.unlink(missing_ok=True)
            link.symlink_to(self.server / 'articles')
        self.docker.at_the_last_moment = swap
        self.assertEqual(self.build(), [f'articles={self.clone}/real'])
        self.assertEqual(os.readlink(link), str(self.server / 'articles'))

    def test_the_file_of_the_preview_is_read_like_the_first_one(self):
        """What was right when it was written may not be any more: each value is judged again when the command is made."""
        (self.clone / 'articles').mkdir()
        self.asked({'articles': '${SITE_SOURCE:-.}/articles', 'node': 'docker-image://node:24-alpine'})
        file = self.preview.folder / 'compose.yml'
        text = file.read_text()
        for value in (f'{self.server}/articles', 'https://example.com/a.git', 'docker-image://sites/blog:1', 'service:x'):
            file.write_text(text.replace('${SITE_SOURCE:-.}/articles', value))
            with self.subTest(value), self.assertRaisesRegex(UserError, 'its build reads "articles"'):
                self.build()
        file.write_text(text)
        self.assertEqual(self.build(), [f'articles={self.clone}/articles', 'node=docker-image://node:24-alpine'])
        (self.site.folder / 'Dockerfile').write_text('FROM node:26\n')
        with self.assertRaisesRegex(UserError, 'an image without its digest'):
            self.build()

    def test_production_reads_what_its_compose_file_says(self):
        (self.site.folder / 'compose.yml').write_text(json.dumps({'services': {'site': {'build': {'context': '${SITE_SOURCE:-.}', 'additional_contexts': {'articles': f'{self.server}/articles'}}}}}))
        Docker().build(self.site, '1', self.clone, None, clone=self.clone)
        self.assertIn(f'articles={self.server}/articles', self.docker.built)


class FoldersOfTheServer(Contexts):
    """previews.contexts: a folder outside of the repo, that the owner of the server lets previews read."""

    def setUp(self):
        super().setUp()
        self.folder = self.server / 'articles/shop'
        (self.folder / '2026').mkdir(parents=True)
        (self.folder / '2026/one.md').write_text('# One\n')
        (self.folder / 'index.json').write_text('{}')
        self.volume = {'type': 'bind', 'source': str(self.folder), 'target': '/content/articles', 'read_only': True}

    def allow(self, *folders, **settings):
        self.start(previews={**ON, 'contexts': [str(f) for f in folders]}, **settings)

    def shop(self, folder=None, **more):
        """The site this is for: the folder is given to the build, and mounted for the app, which a variable tells where."""
        more = {'volumes': [self.volume], 'environment': {'ARTICLES_DIR': '/content/articles', 'PAY_KEY': SECRET}, **more}
        return self.asked({'articles': str(folder or self.folder)}, **more)

    def service(self):
        return json.loads((self.preview.folder / 'compose.yml').read_text())['services']['site']

    def closed(self, said, path=None, never=()):
        with self.subTest(said, path=str(path)):
            with self.assertRaisesRegex(outside.Closed, said) as found:
                outside.look(path or self.folder, never)
            self.assertNotIn('/', str(found.exception), 'the dashboard shows the reason')
            return found.exception

    def test_closed_until_the_owner_says_so(self):
        with self.assertRaisesRegex(UserError, 'outside of the repo, .* or a folder that you open to them with: sites previews shop allow$') as found:
            self.shop()
        self.assertNotIn(str(self.server), str(found.exception))
        self.assertLess(len(str(found.exception)), 400, 'the dashboard shows 500 characters (lib/deploys.mjs), and the names of a site and of a context may be longer')
        self.asked({}, volumes=[self.volume])
        self.assertNotIn('volumes', self.service(), 'a volume that is only read is left out, as before')

    def test_the_build_and_the_app_get_it(self):
        self.allow(self.folder)
        self.site.runtime_env.write_text(f'PAY_KEY={SECRET}\nARTICLES_DIR=/content/articles\nARTICLES_FROM={self.folder}\n')  # the place is no secret
        self.assertEqual(self.shop(), {'articles': str(self.folder)})
        self.assertEqual(self.service()['volumes'], [{**self.volume, 'bind': {'create_host_path': False}}])
        self.assertEqual(set(self.service()['environment']), {'SITES_ENV', 'SITES_URL'}, 'and nothing else')
        self.assertEqual(self.build(), [f'articles={self.folder}'])

    def test_nothing_else_is_mounted(self):
        self.allow(self.folder)
        other = {**self.volume, 'source': str(self.server / 'articles'), 'target': '/all'}
        for volume in (other, {**other, 'source': '/var/run/docker.sock'}, {**self.volume, 'type': 'volume', 'source': 'data'}, {**self.volume, 'type': 'tmpfs'}, {'type': 'volume', 'target': '/x', 'read_only': True}):
            with self.subTest(volume):
                self.shop(volumes=[volume, self.volume])
                self.assertEqual([v['target'] for v in self.service()['volumes']], ['/content/articles'])
        with self.assertRaisesRegex(UserError, 'it writes in a volume'):
            self.shop(volumes=[{**self.volume, 'read_only': False}])
        with self.assertRaisesRegex(UserError, 'holds the value of a variable'):
            self.shop(volumes=[{**self.volume, 'target': f'/{SECRET}'}, self.volume], command=['x', f'--key={SECRET}'])

    def test_this_very_folder(self):
        """Not the one above, not one in it, not what another site was allowed, and not where a name used to lead."""
        for allowed, read in ((self.folder, self.server / 'articles'), (self.folder, self.folder / '2026'), (self.server / 'articles', self.folder), (f'{self.folder}-old', self.folder)):
            self.allow(allowed)
            with self.subTest(read), self.assertRaisesRegex(UserError, 'outside of the repo'):
                self.shop(read)
        self.config = self.configure({**shop(), 'blog': {**SHOP, 'domain': 'blog.example.com', 'aliases': [], 'previews': {'contexts': [str(self.folder)]}}}, previews={'domain': 'example.dev'})
        self.site = self.config.site('shop')
        with self.assertRaisesRegex(UserError, 'outside of the repo'):
            self.shop()

    def test_a_link(self):
        """Compose may name a link: what counts, and what Docker gets, is where it leads now."""
        link = self.server / 'link'
        link.symlink_to(self.folder)
        self.allow(self.folder)
        self.assertEqual(self.shop(link), {'articles': str(self.folder)})
        link.unlink()
        link.symlink_to(self.server)
        with self.assertRaisesRegex(UserError, 'outside of the repo'):
            self.shop(link)
        self.allow(link)  # by hand in the config
        with self.assertRaisesRegex(UserError, 'outside of the repo'):
            self.shop(link)
        self.closed('a link leads elsewhere', link)
        self.closed('a link leads elsewhere', f'{self.server}/articles/../articles/shop')

    def test_dollars_in_its_name(self):
        folder = self.server / 'a$b'
        folder.mkdir()
        self.allow(folder)
        self.volume['source'] = str(folder).replace('$', '$$')
        self.assertEqual(self.shop(self.volume['source']), {'articles': f'{self.server}/a$$b'})
        self.assertEqual(self.service()['volumes'][0]['source'], f'{self.server}/a$$b')
        self.assertEqual(self.build(), [f'articles={folder}'])

    def test_never_a_folder_of_the_system(self):
        for place in ('/', '/etc', '/etc/ssl', '/root', '/root/articles', '/home', '/home/me', '/opt', '/opt/sites', '/opt/sites/blog', '/opt/proxy', '/opt/tunnel', '/opt/dashboard', '/var', '/var/lib', '/var/lib/docker/volumes/x/_data',
                      '/var/backups', '/var/log', '/proc', '/proc/1', '/sys', '/dev', '/run', '/usr'):
            self.closed('a folder of the system, of Docker or of this engine, or it holds one', os.path.realpath(place))

    def test_never_a_folder_of_this_engine_or_of_docker(self):
        """Where the config puts them, not where they are by default."""
        self.allow(self.folder)
        self.docker.root = self.server / 'docker'
        never = Docker().allowed(self.site).never
        for place in (self.tmp, self.config.folder, self.site.folder, self.config.state_folder, self.config.deploys_folder, self.config.routes_folder, self.config.backups_folder, self.server, self.server / 'docker/volumes/x'):
            self.closed('of Docker or of this engine', place, never)
        outside.look(self.folder, never)

    def test_only_root_can_change_it(self):
        self.assertEqual(outside.look(self.folder)[:2], (2, 8))
        for place in (self.folder, self.server / 'articles', self.server, self.folder / '2026'):
            self.owners = {str(place): 1000}
            said = self.closed('another account than root can change', self.folder)
            self.assertEqual((said.where, str(place) in said.fix), (str(place), True))
            self.owners = {}
            for mode in (0o775, 0o757, 0o1777):
                place.chmod(mode)
                self.closed('another account than root can change', self.folder)
            place.chmod(0o755)
        self.owners = {str(self.folder / 'index.json'): 1000}
        outside.look(self.folder)  # what one file says is up to who writes it

    def test_a_folder_that_is_there(self):
        self.closed('it does not exist', self.server / 'gone')
        self.closed('it is not a folder', self.folder / 'index.json')

    def test_what_it_must_not_hold(self):
        def made(name, content=b'x'):
            file = self.folder / '2026' / name
            file.parent.mkdir(exist_ok=True)
            file.write_bytes(content) if content is not None else file.mkdir()
            return file
        for said, names in {'it holds an env file': ('.env', '.env.local', 'runtime.env', 'RUNTIME.ENV', 'build.env~', 'env', '.envrc'),
                            'it holds a key, or what is named like one': ('tls.pem', 'site.key', 'id_ed25519', 'id_rsa.old', 'x.p12', '.npmrc', '.netrc', '.git-credentials'),
                            'it holds passwords, or what is named like them': ('secrets.json', 'credentials', '.vault-token', 'Secret.yml', 'passwords.txt', 'credentials.yml.bak', 'passwords.txt~', '.htpasswd.2026-12-01', 'passwd-'),
                            'it holds a database, or what is named like one': ('dump.sql', 'app.sqlite', 'app.db-wal', 'shop.sql.gz', 'shop.sql.2026-12-01.gz', 'app.sqlite3-journal', 'app.db~')}.items():
            for name in names:
                file = made(name)
                self.assertEqual(self.closed(said).where, str(file))
                file.unlink()
        for text in (b'-----BEGIN OPENSSH PRIVATE' b' KEY-----\nx', b'\n-----BEGIN PRIVATE' b' KEY-----\n', b'{"type": "service_account", "private_key": "-----BEGIN PRIVATE' b' KEY-----\\n"}', b'PuTTY-User-Key-File-3: x'):
            file = made('notes.txt', text)
            self.closed('it holds a key$')
            file.unlink()
        for name in ('.ssh', '.aws'):
            folder = made(name, None)
            self.closed('it holds a key')
            folder.rmdir()
        repo = self.folder / '.git'
        repo.mkdir()
        self.assertIn(f'git -C {self.folder} init --separate-git-dir', self.closed('it holds a git repo').fix)
        repo.rmdir()
        repo.write_text('gitdir: /somewhere\n')  # what that command leaves
        for bare in (self.folder / '2026', self.folder):  # a repo has no name of its own: it is known by what it holds
            for name in ('HEAD', 'objects', 'refs'):
                (bare / name).mkdir()
            self.assertEqual(self.closed('it holds a git repo').where, str(bare))
            (bare / 'refs').rmdir()
            outside.look(self.folder)
            (bare / 'HEAD').rmdir(), (bare / 'objects').rmdir()
        made('how-to-make-a.key-pair.md'.replace('.key', '-key'), b'Type this:\n-----BEGIN PRIVATE' b' KEY-----\n')
        made('environment.md'), made('my-env.md')
        self.assertEqual(outside.look(self.folder).files, 6)

    def test_an_article_about_passwords_is_an_article(self):
        """Previews that read a folder are taken away when it closes: a new article must not do that."""
        names = ('secrets-des-pros', 'password-reset', 'passwords_and_you', 'credentials-explained', 'Secrets of good coffee', 'secretary', 'what-is.sql-injection', 'choose.db-or-files')
        for name in names:
            (self.folder / name).mkdir()
            (self.folder / name / f'{name}.json').write_bytes(b'{}')
        self.assertEqual(outside.look(self.folder).files, 2 + len(names))

    def test_neither_a_socket_nor_a_pipe(self):
        os.mkfifo(self.folder / 'pipe')
        self.closed('it holds something that is not a file')
        (self.folder / 'pipe').unlink()
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        os.chdir(self.folder)  # the name of a socket is short
        with socket.socket(socket.AF_UNIX) as one:
            one.bind('app')
            self.closed('it holds a socket')

    def test_its_links_are_not_followed(self):
        (self.server / 'private').mkdir()
        (self.server / 'private/.env').write_text(SECRET)
        (self.folder / 'more').symlink_to(self.server / 'private')
        (self.folder / 'turns').symlink_to(self.folder)
        self.assertEqual(outside.look(self.folder).files, 2)

    def test_it_has_an_end(self):
        with mock.patch.object(outside, 'MOST', 3):
            outside.look(self.folder)
            (self.folder / 'more').touch()
            self.closed('it holds more than 3 files')

    def test_nothing_is_mounted_in_it(self):
        """A second disk, or `mount --bind /etc /srv/articles/shop/x`: Docker would show it too."""
        said = ''.join(f'36 35 98:0 / {place} rw - ext4 /dev/sda1 rw\n' for place in ('/', str(self.folder), f'{self.folder}-old', str(self.folder / 'a b').replace(' ', '\\040')))
        with mock.patch('builtins.open', mock.mock_open(read_data=said)):
            self.assertEqual(outside.mounted()[1:], [str(self.folder), f'{self.folder}-old', f'{self.folder}/a b'])
        with mock.patch.object(outside, 'mounted', lambda: ['/', str(self.folder), f'{self.folder}-old']):
            outside.look(self.folder)
        with mock.patch.object(outside, 'mounted', lambda: [f'{self.folder}/a b']):
            self.closed('mounted in it')

    def test_what_cannot_be_read_is_closed(self):
        """Any other error would stop the timer before it removes the preview."""
        self.assertTrue(issubclass(outside.Closed, UserError))
        for name in ('head', 'mounted', 'about'):
            with mock.patch.object(outside, name, mock.Mock(side_effect=OSError(errno.EIO, 'Input/output error', str(self.folder)))):
                self.closed('it cannot be read whole')

    def test_what_is_replaced_while_it_is_read(self):
        real = self.about
        with mock.patch.object(outside, 'about', lambda path: os.lstat('/gone') if str(path).endswith('one.md') else real(path)):
            self.assertEqual(outside.look(self.folder).files, 1)

    def test_each_build_looks_again(self):
        self.allow(self.folder)
        self.shop()
        self.build()
        secret = self.folder / '2026/.env'
        secret.write_text(SECRET)
        for again in (self.build, self.shop):
            with self.assertRaisesRegex(UserError, 'previews may not read as it is now: it holds an env file .to see where: sites previews shop allow.$') as found:
                again()
            self.assertNotIn(str(self.server), str(found.exception))
        self.assertIsNone(self.docker.built)
        for said, contexts, volumes in (('its build reads "articles"', {'articles': str(self.folder)}, []), ('its app reads a volume', {}, [self.volume])):
            with self.subTest(said), self.assertRaisesRegex(UserError, f'{said}.* in a folder of this server .* it holds an env file'):
                self.asked(contexts, volumes=volumes)
        secret.unlink()
        self.build()
        for contexts, volumes in (({}, [self.volume]), ({'articles': str(self.folder)}, [])):  # what was written is of a time when it was allowed
            self.allow(self.folder)
            self.asked(contexts, volumes=volumes)
            text = (self.preview.folder / 'compose.yml').read_text()
            self.allow()
            (self.preview.folder / 'compose.yml').write_text(text)
            with self.subTest(contexts), self.assertRaisesRegex(UserError, 'outside of the repo|mounts a folder that previews may not read'):
                self.build()
            self.assertIsNone(self.docker.built)

    def test_the_list_holds_paths(self):
        for path in ('articles', '/srv/../etc', '/srv/', '/srv/a\nb', ''):
            with self.subTest(path), self.assertRaisesRegex(UserError, 'is not the path of a folder'):
                self.allow(path)

    # The command.

    def sites(self, *args, code=0, answer=None):
        config = settings.load(self.config.file)
        docker = Docker()
        docker.container = lambda site: None
        with self.quiet() as said, mock.patch('sys.stdin', mock.Mock(isatty=lambda: answer is not None)), mock.patch('builtins.input', lambda question: answer):
            self.assertEqual(cli.main(['previews', 'shop', *map(str, args)], cli.Tools(config, docker)), code, said.getvalue())
        return said.getvalue()

    def allowed(self):
        return json.loads(self.config.file.read_text())['sites']['shop'].get('previews', {}).get('contexts', [])

    def prepared(self):
        with contextlib.suppress(UserError):
            self.shop()

    def test_the_command_shows_then_asks(self):
        self.prepared()
        before = json.loads(self.config.file.read_text())
        said = self.sites('allow')
        self.assertIn(f'{self.folder}\n    closed to its previews. To let them read it: sites previews shop allow {self.folder}\n', said)
        for answer, last in ((None, 'add --yes to do it'), ('y', 'Nothing was done'), ('', 'Nothing was done')):
            said = self.sites('allow', self.folder, code=1, answer=answer)
            self.assertIn(last, said)
            self.assertIn('2 files, 8 bytes: 1 .md, 1 .json\n  2026/, index.json\n', said.replace('1 .json, 1 .md', '1 .md, 1 .json'))
            self.assertIn('Code that nobody has reviewed, from whoever can push a branch to me/shop, will be able to read all of it', said)
            self.assertEqual(json.loads(self.config.file.read_text()), before)
        said = self.sites('allow', f'{self.folder}/', answer='yes')
        self.assertEqual(self.allowed(), [str(self.folder)])
        self.assertIn('ARTICLES_DIR=/content/articles tells the app where this folder is', said)
        self.assertNotIn(SECRET, said)
        self.assertEqual(self.config.file.stat().st_mode & 0o777, 0o600)
        after = json.loads(self.config.file.read_text())
        after['sites']['shop']['previews'].pop('contexts')
        self.assertEqual((after, list(after['sites'])), (before, list(before['sites'])), 'nothing else moved')
        self.sites('allow', self.folder, '--yes')
        self.assertEqual(self.allowed(), [str(self.folder)], 'once')
        self.assertIn('its previews may read it (2 files)', self.sites('allow'))
        (self.folder / 'x.key').touch()
        said = self.sites('allow')
        self.assertIn(f'closed to previews: it holds a key, or what is named like one ({self.folder}/x.key)', said)

    def test_the_command_only_takes_what_the_site_reads(self):
        """A folder that nothing reads is a mistake today, and a way in the day compose.yml changes."""
        self.prepared()
        for folder in (self.server / 'articles', self.folder / '2026', '/etc', 'articles/shop', self.clone):
            self.assertIn('does not read the folder', self.sites('allow', folder, '--yes', code=1))
        (self.folder / '.env').touch()
        self.assertIn(f'{self.folder} stays closed to previews: it holds an env file ({self.folder}/.env)', self.sites('allow', self.folder, '--yes', code=1))
        with contextlib.suppress(UserError):
            self.shop('/etc', volumes=[{**self.volume, 'read_only': False}])
        self.assertIn('a folder of the system', self.sites('allow', os.path.realpath('/etc'), '--yes', code=1))
        self.assertIn('does not read the folder', self.sites('allow', self.folder, '--yes', code=1), 'an app that writes in it has no preview')
        self.assertEqual(self.allowed(), [])

    def test_the_command_takes_it_back(self):
        self.prepared()
        self.sites('allow', self.folder, '--yes')
        self.assertIn('were not allowed to read', self.sites('forbid', self.server, code=1))
        self.assertIn(f'They may read {self.folder}, on this server', self.sites())
        self.assertIn('leave now', self.sites('forbid', self.folder))
        self.assertEqual((self.allowed(), self.config.file.stat().st_mode & 0o777), ([], 0o600))
        self.assertIn('nothing outside of the repo', self.sites('forbid', self.folder, code=1))


class Dockers:
    """A FakeDocker for each site and each preview."""

    def __init__(self):
        self.each, self.networks, self.refuses, self.more = {}, set(), None, {}

    def of(self, site):
        return self.each.setdefault(site.name, FakeDocker())

    def __getattr__(self, name):
        return lambda site, *args, **kw: getattr(self.of(site), name)(site, *args, **kw)

    def room(self):
        return 1 << 62

    def address(self, name):
        return name

    def cap_build_cache(self, size):
        pass

    def logs(self, name, lines=200, since=None):
        return ''

    def join(self, site, proxy):
        self.networks.add(site.network)
        return True

    def preview(self, site, preview):
        if self.refuses:
            raise UserError(self.refuses)
        return json.dumps({'services': {'site': {'container_name': preview.container, **self.more}}})

    def fits_next_to_production(self, site, release):
        self.of(site).fits(site, [], release)

    def remove(self, place):
        self.each.pop(place.name, None)

    def remove_network(self, name, proxy):
        self.networks.discard(name)


class Visitors:
    def __init__(self, dockers):
        self.dockers, self.finds, self.asked = dockers, lambda where, release: None, []

    def problems_of(self, visitor, site, redirects=True):
        self.asked.append((site.name, visitor.address, visitor.headers))
        return FakeVisitors(self.dockers.of(site), self.finds).problems_of(visitor, site, redirects)

    def log_errors(self, *args):
        return []


class Life(Case):
    """With a real git repo: a pull request opens, moves, and leaves."""

    @classmethod
    def setUpClass(cls):
        cls.keys = Keys()
        cls.addClassCleanup(cls.keys.close)

    def setUp(self):
        super().setUp()
        self.github = GitHub(self.tmp, self.keys)
        self.config = self.configure(shop(), previews={'domain': 'example.dev'})
        self.site, self.docker = self.config.site('shop'), Dockers()
        self.site.runtime_env.write_text(f'PAY_KEY={SECRET}\n# LATER=\n')
        self.site.build_env.write_text('NEXT_PUBLIC_API=https://api.example.com/v1\n')
        self.visitors = Visitors(self.docker)
        self.deployer = deploy.Deployer(self.config, self.docker, self.visitors)
        self.clock = 1_700_000_000  # in the past: a date to come counts for nothing
        State(self.site).update(trusted=self.github.head)
        self.open('dev', {'page.txt': 'dev\n'}, pull=False)

    def previews(self):
        return previews.Previews(self.config, self.deployer, self.site, Repo(self.site.shared.state / 'repo.git', self.github.url, 'main'))

    def poll(self):
        with self.quiet() as said, lock(self.site.shared):
            self.previews().poll()
        return said.getvalue()

    def open(self, branch, files, pull=True, number=None):
        """A push on a branch of the repo and, the first time, its pull request."""
        g, self.clock = self.github, self.clock + 60
        g.env['GIT_COMMITTER_DATE'] = f'{self.clock} +0000'
        commit = g._commit(g._tree(g.head, files), [g.head], f'Work on {branch}')
        g.git('update-ref', f'refs/heads/{branch}', commit)
        if pull:
            if not number:
                g.number += 1
            number = number or g.number
            g.git('update-ref', f'refs/pull/{number}/head', commit)
            g.git('update-ref', f'refs/pull/{number}/merge', commit)
        return number

    def close(self, number):
        self.github.git('update-ref', '-d', f'refs/pull/{number}/merge')

    def shown(self):
        self.deployer.report()
        return self.project(self.config)['previews']

    def names(self):
        return [p['name'] for p in self.shown()['list']]

    def test_a_pull_request_from_its_first_commit_to_its_end(self):
        number = self.open('new-footer', {'page.txt': 'footer\n'})
        self.poll()
        found = self.shown()['list']
        self.assertEqual([(p['name'], p['domain'], p['branch'], p['pr'], p['status']) for p in found],
                         [('dev', 'dev-shop.example.dev', 'dev', None, 'online'), ('pr-1', 'pr-1-shop.example.dev', 'new-footer', 1, 'online')])
        self.assertEqual(found[1]['releases'][0]['title'], 'Work on new-footer')
        self.assertEqual(self.docker.of(SimpleNamespace(name='shop__pr-1')).source, {'page.txt': 'footer\n', 'notes.txt': 'a\nb\nc\nd\ne\nf\ng\n'})
        before = found[1]['current']
        self.assertEqual(self.poll(), '', 'the same commit is not built twice')
        self.open('new-footer', {'page.txt': 'better\n'}, number=number)
        self.poll()
        now = self.shown()['list'][1]
        self.assertNotEqual(now['current'], before)
        self.assertEqual(len(now['releases']), 2)
        self.assertEqual(len(self.docker.of(SimpleNamespace(name='shop__pr-1')).images), 1, 'one image is enough')

        self.close(number)
        self.poll()
        self.assertEqual(self.names(), ['dev', 'pr-1'], 'a conflict looks the same: it waits an hour')
        with mock.patch('sites.previews.now', lambda: int(time.time() * 1000) + previews.PATIENCE + 1000):
            self.poll()
        shown = self.shown()
        self.assertEqual([p['name'] for p in shown['list']], ['dev'])
        self.assertEqual([(p['name'], p['title'], p['environment'], p['log']) for p in shown['past']], [('pr-1', 'Work on new-footer', 'preview', False)] * 2)
        self.assertNotIn('shop__pr-1.yml', self.routes())
        self.assertNotIn('shop__pr-1', self.docker.each)
        self.assertFalse((self.config.deploys_folder / 'logs/shop__pr-1').exists())
        self.assertFalse((self.site.state / 'previews/pr-1').exists())

    def test_production_is_never_touched(self):
        self.open('new', {'page.txt': 'x\n'})
        self.poll()
        production = self.docker.of(self.site)
        self.assertEqual((production.calls, production.images, production.running), ([], [], None), 'the dashboard asks how it is, and that is all')
        self.assertEqual(State(self.site).history(), [])
        self.assertEqual(State(self.site).get('trusted'), self.github.head)
        self.assertEqual(set(self.routes()), {'shop__dev.yml', 'shop__pr-1.yml'})
        self.assertFalse((self.site.state / 'repo.git').exists(), 'its clone is not the one of previews')

    def test_production_does_not_wait_for_a_preview(self):
        """A preview takes minutes to build. A pull request merged meanwhile goes online as if there were none."""
        started, go = threading.Event(), threading.Event()
        preview, build = self.docker.of(SimpleNamespace(name='shop__dev')), FakeDocker.build

        def slow(*args, **kw):
            started.set()
            self.assertTrue(go.wait(30))
            return build(preview, *args, **kw)
        preview.build = slow
        production = Branch(self.config, self.deployer, self.site, Repo(self.site.state / 'repo.git', self.github.url, 'main', gnupg=self.keys.server, signers=[self.keys.ids['github']]))
        with self.quiet(), concurrent.futures.ThreadPoolExecutor(1) as pool:
            def poll():
                with lock(self.site.shared):
                    self.previews().poll()
            waiting = pool.submit(poll)
            try:
                self.assertTrue(started.wait(30))
                self.github.merge(self.github.pull_request({'page.txt': 'merged\n'}))
                with lock(self.site, wait=0):
                    production.poll()
                self.assertEqual(self.docker.of(self.site).source['page.txt'], 'merged\n')
                self.assertEqual([h['status'] for h in State(self.site).history()], ['ready'])
                self.assertFalse(waiting.done(), 'the preview is still being built')
            finally:
                go.set()
            waiting.result(30)
        self.assertEqual(self.names(), ['dev'])

    def test_the_newest_ones_when_there_are_too_many(self):
        first, second = self.open('one', {'a': '1'}), self.open('two', {'a': '2'})
        self.poll()
        self.assertEqual(self.names(), ['dev', 'pr-2', 'pr-1'])
        self.open('three', {'a': '3'})
        self.poll()
        self.assertEqual(self.names(), ['dev', 'pr-3', 'pr-2'])
        self.open('one', {'a': '1 again'}, number=first)  # the one somebody works on comes back
        self.poll()
        self.assertEqual(self.names(), ['dev', 'pr-3', 'pr-1'])

    def test_the_name_of_a_branch_never_passes_for_another(self):
        """Git allows in a name what Python takes for the end of a line: "dev" would be the code of whoever pushed the other branch."""
        for name in ('dev\u2028x', 'dev\u2028', 'dev\x85x', 'dev\u2029'):  # the second one is also the last line that GitHub says
            self.open(name, {'page.txt': 'not dev\n'}, pull=False)
        self.assertEqual(self.previews().repo.refs()['refs/heads/dev'], self.github.git('rev-parse', 'refs/heads/dev').strip())

    def test_a_date_that_cannot_be_right_comes_last(self):
        self.clock = 3_900_000_000
        self.open('mine', {'a': '1'}), self.open('mine-too', {'a': '2'})
        self.clock = 1_700_001_000
        self.open('theirs', {'a': '3'})
        self.poll()
        self.assertIn('pr-3', self.names())
        repo = self.previews().repo
        for said in ('', '99999999999999999999'):
            with mock.patch.object(repo, 'git', lambda *args: said):  # noqa: B023
                self.assertEqual(repo.time_of('x'), 0)

    def test_the_commits_of_the_past_leave_the_disk(self):
        def size():
            return sum(f.stat().st_size for f in (self.site.shared.state / 'repo.git').rglob('*') if f.is_file())
        number, sizes = None, []
        for _ in range(4):
            number = self.open('new', {'big': os.urandom(300_000).hex()}, number=number)
            self.github.git('tag', f'keep-{len(sizes)}', 'refs/heads/new')  # git copies the tags of what it copies, and keeps what they name
            self.poll()
            sizes.append(size())
        self.assertLess(sizes[-1], sizes[0] * 1.5)

    def test_what_is_not_merged_leaves_room_on_the_disk(self):
        """A production build needs 3 GB: neither the commits nor the builds of previews may take them."""
        self.open('new', {'page.txt': 'x\n'})
        with mock.patch.object(previews.shutil, 'disk_usage', lambda folder: SimpleNamespace(free=3.9 * (1 << 30))), self.assertRaisesRegex(StepFailed, 'less than 4 GB free'):
            self.poll()
        self.assertEqual(self.names(), [])
        self.docker.room = lambda: 4.9 * (1 << 30)
        self.poll()
        self.assertEqual([p['alert']['reason'] for p in self.shown()['list']], ['less than 5 GB free on the disk'] * 2)

    def test_what_is_closed_leaves_a_full_disk(self):
        """Else the room that a new commit waits for would never come back."""
        first = self.open('old', {'a': '1'})
        self.poll()
        self.close(first)
        self.poll()  # hidden: it waits an hour
        self.open('new', {'b': '2'})
        later = previews.now() + previews.PATIENCE + 1
        with mock.patch.object(previews.shutil, 'disk_usage', lambda folder: SimpleNamespace(free=3.9 * (1 << 30))):
            with self.assertRaisesRegex(StepFailed, 'less than 4 GB free'):
                self.poll()
            self.assertEqual(self.names(), ['dev', 'pr-1'])
            with mock.patch.object(previews, 'now', lambda: later), self.assertRaisesRegex(StepFailed, 'less than 4 GB free'):
                self.poll()
        self.assertEqual(self.names(), ['dev'])

    def test_a_copy_that_was_stopped_leaves_nothing(self):
        """Half a pack that stays would keep the disk under the limit, and no preview would ever be built again."""
        self.poll()
        self.open('new', {'big': os.urandom(20_000_000).hex()})
        calls, repo = [], self.previews().repo
        repo.git('config', 'fetch.unpackLimit', '1')  # as with more than 100 files: git keeps the pack as it came

        def watch():
            calls.append(1)
            if len(calls) > 1 and list((repo.path / 'objects').rglob('tmp_*')):
                raise StepFailed('no room')
        with mock.patch.object(source, 'run_watched', lambda *args, **kw: run_watched(*args, **kw, every=0.005)), self.assertRaisesRegex(StepFailed, 'no room'):
            repo.bring(list(repo.refs().values()), watch)
        time.sleep(0.3)
        self.assertEqual(list((repo.path / 'objects').rglob('tmp_*')), [])

    def test_connect_goes_on_when_previews_are_busy(self):
        self.poll()
        tools = SimpleNamespace(config=self.config, docker=self.docker, deployer=self.deployer, previews=lambda site: self.previews())
        with mock.patch('sites.cli.lock', side_effect=UserError('shop: another deployment is running')), mock.patch('sites.cli.managed', lambda site: True), \
                mock.patch('sites.cli.join', lambda *args: None), self.quiet() as said:
            code = cli.main(['connect'], tools)
        self.assertEqual(code, 0)
        self.assertIn('shop: route and network are in place', said.getvalue())

    def test_when_github_does_not_answer_nothing_changes(self):
        self.open('new', {'page.txt': 'x\n'})
        self.poll()
        moved = self.github.url.rename(self.tmp / 'away.git')
        with self.assertRaises(CommandFailed):
            self.poll()
        self.assertEqual(self.names(), ['dev', 'pr-1'])
        moved.rename(self.github.url)

    def test_a_version_that_fails(self):
        number = self.open('new', {'page.txt': 'x\n'})
        self.poll()
        good = self.shown()['list'][1]['current']
        self.visitors.finds = lambda where, release: '/ answered 500' if release != good else None
        self.open('new', {'page.txt': 'broken\n'}, number=number)
        self.poll()
        one = self.shown()['list'][1]
        self.assertEqual((one['current'], one['status'], one['alert']['kind'], one['alert']['broken']), (good, 'online', 'failed', False))
        self.assertIn('/ answered 500', one['alert']['reason'])
        self.assertEqual(self.poll(), '', 'it is not tried again every minute')
        with lock(self.site.shared):
            self.previews().again('pr-1')
        self.visitors.finds = lambda where, release: None
        self.poll()
        self.assertIsNone(self.shown()['list'][1]['alert'])

    def test_a_first_version_that_fails_has_no_address(self):
        self.visitors.finds = lambda where, release: '/ answered 500'
        self.open('new', {'page.txt': 'x\n'})
        self.poll()
        self.assertEqual([p['status'] for p in self.shown()['list']], ['stopped', 'stopped'])
        self.assertEqual(self.routes(), {})

    def test_the_password(self):
        self.poll()
        access, route = previews.access(self.site), self.routes()['shop__dev.yml']
        self.assertGreaterEqual(len(access.password), 24)
        self.assertIn(f'users: ["preview:{access.hash}"]', route)
        self.assertIn('removeHeader: true', route)
        self.assertRegex(route, r'middlewares: \[shop__dev_private, ratelimit@file, .*, shop__dev_access\]')
        self.assertIn('X-Robots-Tag: "noindex', route)
        self.assertNotIn(access.password, route)
        everything = (self.config.deploys_folder / 'state.json').read_text() + ''.join(f.read_text() for f in self.config.deploys_folder.rglob('*.log'))
        for word in (access.password, access.hash):
            self.assertNotIn(word, everything)
        # The checks of the engine come in with it. The app, asked directly, is never given it.
        asked = {(address.split(':')[0], headers.get('Authorization')) for name, address, headers in self.visitors.asked if name == 'shop__dev'}
        self.assertEqual(asked, {('trial-shop__dev', None), ('127.0.0.1', access.header)})
        self.assertEqual(os.stat(self.site.shared.state / 'state.json').st_mode & 0o777, 0o600)
        with lock(self.site.shared):
            new = previews.new_password(self.site)
            self.previews().connect()
        self.assertNotEqual(new.password, access.password)
        self.assertIn(new.hash, self.routes()['shop__dev.yml'])
        self.assertNotIn(access.hash, self.routes()['shop__dev.yml'])

    def test_traefik_reads_the_hash(self):
        """The same salt gives the same hash again: that is what Traefik does with the password it receives."""
        found = previews.new_password(self.site)
        salt = found.hash.split('$')[2]
        self.assertEqual(run(['openssl', 'passwd', '-apr1', '-salt', salt, '-stdin'], stdin=f'{found.password}\n').strip(), found.hash)

    def test_variables_are_asked_for_never_given(self):
        self.poll()
        self.assertEqual(self.shown()['missing'], ['PAY_KEY', 'LATER', 'NEXT_PUBLIC_API'])
        shared = self.site.shared
        self.assertNotIn(SECRET, shared.runtime_env.read_text() + shared.build_env.read_text())
        self.assertNotIn('api.example.com', shared.build_env.read_text())
        self.assertEqual({os.stat(f).st_mode & 0o777 for f in shared.env_files}, {0o600})
        self.assertNotIn(SECRET, self.docker.of(SimpleNamespace(name='shop__dev')).env)
        # One gets a value of its own, one is not needed, and a new one of production is offered once.
        shared.runtime_env.write_text('PAY_KEY=sk_test_1\n')
        self.site.runtime_env.write_text(f'PAY_KEY={SECRET}\nLATER=1\nMAIL_TOKEN=abc\n')
        self.poll()
        self.assertEqual(shared.runtime_env.read_text(), 'PAY_KEY=sk_test_1\n# MAIL_TOKEN=\n')
        self.assertEqual(previews.missing(self.site), ['MAIL_TOKEN', 'NEXT_PUBLIC_API'])
        self.assertEqual(previews.copied(self.site), [])
        shared.runtime_env.write_text(f"PAY_KEY='{SECRET}'\n")
        shared.build_env.write_text(self.site.build_env.read_text())
        self.assertEqual(previews.copied(self.site), ['PAY_KEY'], 'a public address may be the same')

    def test_a_value_of_production_that_comes_out_is_hidden(self):
        self.docker.of(SimpleNamespace(name='shop__dev')).broken['build'] = True
        self.docker.of(SimpleNamespace(name='shop__dev')).says = f'found {SECRET} somewhere'
        self.poll()
        one = self.shown()['list'][0]
        log = (self.config.deploys_folder / f'logs/shop__dev/{one["releases"][0]["id"]}.log').read_text()
        self.assertIn('found *** somewhere', log)

    def test_a_site_that_can_have_none_says_why(self):
        self.docker.refuses = 'its Dockerfile comes from the repo'
        with self.assertRaises(UserError):
            self.poll()
        self.assertEqual((self.shown()['problem'], self.routes()), ('its Dockerfile comes from the repo', {}))
        self.docker.refuses = None
        self.poll()
        self.assertIsNone(self.shown()['problem'])

    def test_a_build_knows_where_the_files_of_the_commit_start(self):
        """Extra contexts may be in the whole clone, not only in the folder of the site."""
        self.config = self.configure(shop(subdir='apps/web'), previews={'domain': 'example.dev'})
        self.site = self.config.site('shop')
        self.open('dev', {'apps/web/page.txt': 'x\n'}, pull=False)
        self.poll()
        source, clone = self.docker.of(SimpleNamespace(name='shop__dev')).folders
        self.assertEqual((source.relative_to(clone).as_posix(), clone.name), ('apps/web', 'source'))

    def test_a_folder_that_is_closed_takes_its_previews_away(self):
        """It is in their image and mounted in front of them. Those that do not read it stay, and GitHub has nothing to say in it."""
        folder = self.tmp / 'srv'
        folder.mkdir()
        about = lambda path: SimpleNamespace(st_uid=0, st_size=0, st_mode=os.lstat(path).st_mode if pathlib.Path(path).is_relative_to(self.tmp) else 0o040755)  # noqa: E731
        change = mock.patch('sites.outside.about', about)
        change.start()
        self.addCleanup(change.stop)
        more = ({'build': {'additional_contexts': {'x': str(folder)}}}, {'volumes': [{'type': 'bind', 'source': str(folder), 'target': '/x'}]})
        for n, reads in enumerate(more):
            self.config = self.configure(shop(previews={**ON, 'contexts': [str(folder)]}), previews={'domain': 'example.dev'})
            self.site = self.config.site('shop')
            self.docker.more = {}
            with lock(self.site.shared):
                self.previews().again()
            self.poll()
            self.docker.more = reads
            self.open(f'new-{n}', {'page.txt': f'{n}\n'})
            self.poll()
            self.assertIn(f'pr-{n + 1}', self.names())
            before = self.names()
            self.assertEqual(self.poll(), '', 'all is well: nothing moves')
            away = self.github.url.rename(self.tmp / 'away.git')
            if n:
                (folder / '.env').touch()
            else:
                self.config = self.configure(shop(), previews={'domain': 'example.dev'})
                self.site = self.config.site('shop')
            with self.assertRaises(CommandFailed), self.quiet() as said, lock(self.site.shared):
                self.previews().poll()
            self.assertEqual(self.names(), [name for name in before if name != f'pr-{n + 1}'])
            self.assertIn(f'the preview pr-{n + 1} reads a folder that is closed to previews', said.getvalue())
            self.assertNotIn(str(folder), said.getvalue())
            away.rename(self.github.url)
            self.docker.more = {}
            self.poll()
            self.assertEqual(self.names(), before, 'the ones that can do without it come back')

    def test_forbid_does_not_wait_for_the_timer(self):
        """And what the dashboard reads never says which folder it is."""
        folder = self.tmp / 'srv'
        self.config = self.configure(shop(previews={**ON, 'contexts': [str(folder)]}), previews={'domain': 'example.dev'})
        self.site = self.config.site('shop')
        self.docker.more = {'volumes': [{'type': 'bind', 'source': str(folder), 'target': '/x'}]}
        self.open('new', {'page.txt': 'new\n'})
        published = lambda: ''.join(f.read_text() for f in self.config.deploys_folder.rglob('*') if f.is_file())  # noqa: E731
        with mock.patch.object(outside, 'look', lambda path, never: outside.Found(1, 1, [], [])):
            self.poll()
            self.assertEqual(self.names(), ['dev', 'pr-1'])
            self.assertNotIn(str(folder), published())
            tools = cli.Tools(self.config, self.docker)
            tools.deployer = self.deployer
            with self.quiet() as said:
                self.assertEqual(cli.main(['previews', 'shop', 'forbid', str(folder)], tools), 0)
            self.assertIn('leave now', said.getvalue())
            self.assertEqual(previews.keys(self.site.shared), [], 'at once')
        self.config = settings.load(self.config.file)
        self.site = self.config.site('shop')
        self.assertEqual(self.site.previews['contexts'], [])
        self.docker.refuses = 'its build reads "x"'
        with self.assertRaisesRegex(UserError, 'its build reads'):
            self.poll()
        self.assertEqual(self.shown()['problem'], self.docker.refuses)
        self.assertNotIn(str(folder), published())

    def test_not_before_production(self):
        State(self.site).update(trusted=None)
        self.poll()
        self.assertEqual(self.names(), [])

    def test_a_pull_request_that_changes_nothing_of_the_site(self):
        self.config = self.configure(shop(ignore=['docs']), previews={'domain': 'example.dev'})
        self.site = self.config.site('shop')
        self.open('docs', {'docs/a.md': 'x'})
        self.open('page', {'page.txt': 'x'})
        self.poll()
        self.assertEqual(self.names(), ['dev', 'pr-2'])

    def test_turned_off_everything_leaves(self):
        self.open('new', {'page.txt': 'x\n'})
        self.poll()
        self.assertEqual(self.docker.networks, {'site-shop__previews'})
        for sites in (shop(previews={}), {}):
            with self.subTest(sites):
                self.config = self.configure(sites, previews={'domain': 'example.dev'})
                deployer = deploy.Deployer(self.config, self.docker, self.visitors)
                tools = SimpleNamespace(config=self.config, docker=self.docker, deployer=deployer, previews=lambda site: previews.Previews(self.config, deployer, site, None))
                with self.quiet():
                    self.assertEqual(cli.cmd_poll(tools, SimpleNamespace(previews=True)), 0)
                self.assertEqual((self.routes(), [name for name in self.docker.each if '__' in name], previews.keys(self.site.shared)), ({}, [], []))
            self.config = self.configure(shop(), previews={'domain': 'example.dev'})
            self.site = self.config.site('shop')
            self.deployer = deploy.Deployer(self.config, self.docker, self.visitors)
            self.poll()
            self.assertEqual(self.names(), ['dev', 'pr-1'])

    def test_a_removal_that_was_cut_starts_again(self):
        number = self.open('new', {'page.txt': 'x\n'})
        self.poll()
        with mock.patch.object(Dockers, 'remove', side_effect=CommandFailed(['docker'], 'stopped')), mock.patch('sites.previews.PATIENCE', 0), self.assertRaises(CommandFailed):
            self.close(number)
            self.poll()
        self.assertNotIn('shop__pr-1.yml', self.routes(), 'nobody comes in any more')
        with mock.patch('sites.previews.PATIENCE', 0):
            self.poll()
        self.assertEqual((self.names(), len(self.shown()['past'])), (['dev'], 1))

    def test_the_command(self):
        self.open('new', {'page.txt': 'x\n'})
        self.poll()
        tools = SimpleNamespace(config=self.config, docker=self.docker, deployer=self.deployer, previews=lambda site: self.previews())

        def sites(*args):
            with self.quiet() as said:
                code = cli.main(list(args), tools)
            return code, said.getvalue()
        code, said = sites('previews', 'shop')
        self.assertEqual(code, 0)
        self.assertIn('https://pr-1-shop.example.dev/', said)
        self.assertIn('have no value in previews: PAY_KEY, LATER, NEXT_PUBLIC_API', said)
        self.assertNotIn(previews.access(self.site).password, said)
        self.assertIn(previews.access(self.site).password, sites('previews', 'shop', 'password')[1])
        old = previews.access(self.site).password
        self.assertNotIn(old, sites('previews', 'shop', 'new-password')[1])
        self.assertIn(previews.access(self.site).hash, self.routes()['shop__pr-1.yml'])
        self.assertEqual(sites('previews', 'shop', 'redeploy', 'pr-9'), (1, 'sites: shop has no preview named pr-9. Now: dev, pr-1\n'))
        sites('previews', 'shop', 'redeploy', 'pr-1')
        self.assertIn('shop__pr-1: ', self.poll())
        self.assertIn('fake build', sites('build', 'shop', '--preview', 'pr-1')[1])
        self.assertIn('Waiting for a value: PAY_KEY', sites('env', 'shop', '--previews')[1])
        editor = self.tmp / 'editor'
        editor.write_text(f'#!/bin/sh\ncase $1 in *runtime*) echo PAY_KEY={SECRET} > "$1";; esac\n')
        editor.chmod(0o755)
        with mock.patch.dict(os.environ, EDITOR=str(editor)):
            code, said = sites('env', 'shop', 'edit', '--previews')
        self.assertEqual(code, 0)
        self.assertIn('LOOK: PAY_KEY has the value of production', said)
        self.assertNotIn(SECRET, said)
        self.assertEqual(self.site.runtime_env.read_text(), f'PAY_KEY={SECRET}\n# LATER=\n')
        self.assertEqual(self.poll().count('is live'), 2, 'both are built again with it')


class Pages(Case):
    def test_a_preview_that_lets_everyone_in_is_a_problem(self):
        site = SimpleNamespace(domain='pr-1-shop.example.dev', aliases=[], check={**settings.SITE['check'], 'sitemap': None}, access=previews.Access('secret', '$apr1$x$y'))
        for closed, said in ((True, []), (False, ['without the password, / answered 200 instead of 401'])):
            def get(visitor, host, path, tries=4):
                known = visitor.headers.get('Authorization') == 'Basic cHJldmlldzpzZWNyZXQ='
                return check.Answer(200 if known or not closed else 401, {}, b'')
            with mock.patch.object(check.Visitor, 'get', get):
                config = SimpleNamespace(proxy_address='127.0.0.1:1')
                self.assertEqual(check.problems_of(check.proxy(config, site), site)[0], said)


class Doctor(Case):
    def problems(self, config, leads=frozenset({'203.0.113.5'})):
        with mock.patch.object(doctor, 'resolve', lambda name: leads), mock.patch.object(doctor, 'public_addresses', set):
            return [p.what for p in doctor.preview_problems(config)]

    def test_the_domain_of_previews(self):
        config = self.configure(shop(), previews={'domain': 'example.dev'})
        self.assertEqual(self.problems(config), [])
        self.assertIn('lead nowhere', self.problems(config, set())[0])
        config = self.configure(shop(), previews={'domain': 'previews.example.com'})
        self.assertIn('may read and write the cookies they share', self.problems(config)[0])
        config = self.configure(shop(), previews={'domain': 'example.dev'})
        (config.routes_folder / '_dashboard.yml').write_text('rule: "Host(`deploy.example.dev`)"')  # install-dashboard refuses it, but not when the previews come after
        self.assertIn('deploy.example.dev is of the same domain', self.problems(config)[0])
        self.assertEqual([doctor.owner(x) for x in ('a.example.co.uk', 'example.com', 'deploy.abc.ai', 'x.y.example.dev')], ['example.co.uk', 'example.com', 'abc.ai', 'example.dev'])


if __name__ == '__main__':
    unittest.main()
