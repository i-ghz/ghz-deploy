"""What is asked of Docker: the exact commands, without Docker. What it does with them can only be seen on a server."""
import contextlib
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
from unittest import mock

from support import ENGINE, SHOP, Case
from sites import proxy
from sites.docker import Docker, build_command, copies_config, health, memory_limit, trial_config
from sites.errors import StepFailed
from sites.shell import CommandFailed

SECRET = 'my_live_51HxYzVerySecret'
OLD = '20260102T000000'
GROUP_A, GROUP_B = ['copy-shop-a1', 'copy-shop-a2'], ['copy-shop-b1', 'copy-shop-b2']


class Program:
    """Stands for the docker program: remembers each call, answers what the test put in `answers` (start of command: text)."""

    def __init__(self, answers=None):
        self.answers, self.calls = answers or {}, []

    def __call__(self, args, input=None, env=None, **kw):
        self.calls.append(dict(args=args, line=' '.join(map(str, args)), stdin=input, env=env or {}))
        for start, answer in self.answers.items():
            if start in self.calls[-1]['line']:
                if isinstance(answer, Exception):
                    return subprocess.CompletedProcess(args, 1, '', str(answer))
                return subprocess.CompletedProcess(args, 0, answer if isinstance(answer, str) else json.dumps(answer), '')
        return subprocess.CompletedProcess(args, 0, '', '')

    def popen(self, args, **kw):
        done = self(args)
        return mock.Mock(wait=lambda timeout=None: done.returncode)

    def lines(self):
        return [c['line'] for c in self.calls]


def container(image=f'sites/shop:{OLD}', id='sha256:1', project='site-shop', service='site', networks=('site-shop',), **state):
    return [{'Image': id, 'State': {'Running': True, **state},
             'Config': {'Image': image, 'Labels': {'com.docker.compose.project': project, 'com.docker.compose.service': service}},
             'NetworkSettings': {'Networks': {n: {'IPAddress': '172.20.0.2'} for n in networks}}}]


class Commands(Case):
    def program(self, answers=None):
        program = Program(answers)
        for name, stand_in in (('run', program), ('Popen', program.popen)):
            patch = mock.patch(f'sites.shell.subprocess.{name}', stand_in)
            patch.start()
            self.addCleanup(patch.stop)
        return program

    def shop(self, **docker):
        return self.configure({'shop': {**SHOP, 'docker': docker}}).site('shop')

    def test_put_in_service(self):
        site, program = self.shop(), self.program()
        Docker().up(site, OLD)
        call = program.calls[0]
        self.assertEqual(call['line'], f'docker compose -p site-shop -f {site.folder}/compose.yml up -d --no-build --pull never --no-deps '
                                       '--wait --wait-timeout 180 site')
        self.assertEqual(call['env']['SITE_IMAGE'], f'sites/shop:{OLD}')

    def test_the_first_time_the_other_services_start_too(self):
        site, program = self.shop(), self.program()
        Docker().up(site, OLD, first=True)
        self.assertNotIn('--no-deps', program.lines()[0])
        self.assertTrue(program.lines()[0].endswith('--wait-timeout 180'))

    def test_a_site_that_kept_the_names_of_the_tool_before(self):
        site = self.shop(project='web', service='app', container='web-app-1', network='edge-web', image='old/web-app')
        program = self.program({'inspect web-app-1': container(f'old/web-app:{OLD}')})
        self.assertEqual(Docker().container(site), {'release': OLD, 'status': 'online'})
        Docker().up(site, OLD)
        self.assertIn(' -p web ', program.lines()[-1])
        self.assertTrue(program.lines()[-1].endswith(' app'))
        self.assertEqual(program.calls[-1]['env']['SITE_IMAGE'], f'old/web-app:{OLD}')
        text = (site.folder / 'compose.yml').read_text()
        for line in ('\n  app:\n', 'container_name: web-app-1\n', 'name: edge-web\n'):
            self.assertIn(line, text)
        self.assertEqual((site.folder / 'compose.yml').read_text().count('{{'), 0)

    def test_nobody_inherits_the_image_of_the_shell(self):
        """A SITE_IMAGE left in the shell of a person must not reach compose."""
        site, program = self.shop(), self.program()
        with mock.patch.dict('os.environ', {'SITE_IMAGE': 'evil'}):
            Docker().compose(site, 'ps')
        self.assertNotIn('SITE_IMAGE', program.calls[0]['env'])

    def built(self, **build):
        return {'services': {'site': {'build': {'context': '/work/source', **build}}}, 'secrets': {'buildenv': {'file': '/opt/sites/shop/build.env'}, 'vault': {'environment': 'X'}}}

    def test_build(self):
        site = self.shop()
        program = self.program({' config ': self.built(dockerfile='/opt/sites/shop/Dockerfile', secrets=[{'source': 'buildenv'}], args={'EXTRA': 'content messages', 'CI': None, 'PRICE': '5$$ $$$$'},
                                                       additional_contexts={'articles': '/srv/articles'}, target='web', network=None)})
        Docker().build(site, OLD, '/work/source', None)
        config, start, _, build = program.calls
        self.assertEqual((config['env']['SITE_SOURCE'], config['env']['SITE_IMAGE']), ('/work/source', f'sites/shop:{OLD}'))
        self.assertEqual(start['line'], 'systemctl start sitesbuild.slice')
        self.assertEqual(build['args'][:3], ['docker', 'buildx', 'build'])
        for option, value in (('-t', f'sites/shop:{OLD}'), ('-f', '/opt/sites/shop/Dockerfile'), ('--secret', 'id=buildenv,src=/opt/sites/shop/build.env'), ('--build-arg', 'EXTRA=content messages'), ('--build-arg', 'PRICE=5$ $$'),
                              ('--build-arg', 'CI'), ('--build-context', 'articles=/srv/articles'), ('--target', 'web')):
            self.assertIn((option, value), list(zip(build['args'], build['args'][1:])))
        self.assertEqual(build['args'][-1], '/work/source')

    def test_a_build_is_always_limited(self):
        """The "/" counts: without it BuildKit puts the build under system.slice, next to the sites, without a limit."""
        args = build_command(self.built(), self.shop(), 'x:1')
        self.assertEqual(args[args.index('--cgroup-parent') + 1], '/sitesbuild.slice')
        self.assertEqual(args[args.index('-f') + 1], '/work/source/Dockerfile')
        program = self.program({' config ': self.built(), 'systemctl start': CommandFailed(['systemctl'], 'Unit sitesbuild.slice not found')})
        with self.assertRaises(CommandFailed):
            Docker().build(self.shop(), OLD, '/work/source', None)
        self.assertFalse([line for line in program.lines() if 'buildx' in line])

    def test_a_build_that_fills_the_disk_is_stopped(self):
        """The sites in service and the database of the dashboard write on that disk too."""
        from sites import docker, shell
        free, log = iter([5 << 30, 2 << 30, 1 << 29]), self.tmp / 'log'
        real = subprocess.Popen
        self.program({' config ': self.built()})
        writes = [sys.executable, '-c', f'import time\nfor i in range(600):\n open({str(self.tmp / "written")!r}, "a").write("x"); time.sleep(0.05)']
        started = []
        with open(log, 'w') as out, mock.patch('sites.shell.subprocess.Popen', lambda args, **kw: started.append(real(writes, **kw)) or started[0]), \
                mock.patch.object(docker, 'room', lambda *folders: next(free)), \
                mock.patch.object(docker, 'run_watched', lambda *args, **kw: shell.run_watched(*args, **kw, every=0.2)), \
                self.assertRaisesRegex(StepFailed, 'less than 1 GB free'):
            Docker().build(self.shop(), OLD, '/work/source', out)
        self.assertIsNotNone(started[0].returncode, 'the command is over, not left behind')
        written = (self.tmp / 'written').stat().st_size
        time.sleep(0.2)
        self.assertEqual((self.tmp / 'written').stat().st_size, written)

    def test_a_long_command_ends_with_its_reason(self):
        from sites.shell import run_watched
        def python(code, **kw):
            with open(self.tmp / 'log', 'w') as log:
                run_watched([sys.executable, '-c', code], lambda: None, **{'log': log, 'timeout': 20, 'every': 0.1, **kw})
            return (self.tmp / 'log').read_text()
        self.assertEqual(python('print("built")'), 'built\n')
        with self.assertRaises(CommandFailed):
            python('raise SystemExit(3)')
        with self.assertRaisesRegex(CommandFailed, 'no answer after 0.3 seconds'):
            python('import time; time.sleep(30)', timeout=0.3)
        with self.assertRaisesRegex(CommandFailed, 'is not installed'), open(self.tmp / 'log', 'w') as log:
            run_watched(['no-such-program'], lambda: None, log=log, timeout=1)

    def test_room_is_the_one_of_the_fullest_disk(self):
        from sites.docker import room
        usage = {'/': 10, str(self.tmp): 3}
        with mock.patch('sites.docker.shutil.disk_usage', lambda f: mock.Mock(free=usage[str(f)])):
            self.assertEqual(room('/', self.tmp, '/no/such/folder', ''), 3)
        self.assertEqual(room('/no/such/folder'), float('inf'))

    def test_old_builds_make_room(self):
        program = self.program()
        Docker().cap_build_cache('6GB')
        self.assertEqual(program.lines(), ['docker builder prune -f --max-used-space 6GB --min-free-space 5GB'])

    def test_a_change_of_build_env_is_compiled(self):
        """Docker does not see that the content of a secret changed: with the same code it gave back the old pages."""
        site = self.shop()

        def flags(dockerfile, *mark):
            (self.tmp / 'Dockerfile').write_text(dockerfile)
            args = build_command({'services': {'site': {'build': {'context': str(self.tmp)}}}}, site, 'x:1', *mark)
            return [a for a in args if a == '--no-cache' or 'SITES_BUILD_ENV' in a]
        template = (ENGINE / 'templates/nextjs/Dockerfile').read_text()
        self.assertEqual(flags(template, 'abc', True), ['SITES_BUILD_ENV=abc'], 'only the compile step is done again')
        self.assertEqual(flags(template, 'abc', False), ['SITES_BUILD_ENV=abc'])
        for theirs in ('FROM node\nRUN npm run build\n', '# ARG SITES_BUILD_ENV\n', 'ARG SITES_BUILD_ENVIRONMENT\n', 'ARG A\nRUN echo SITES_BUILD_ENV\n', ''):
            with self.subTest(theirs):
                self.assertEqual(flags(theirs, 'abc', True), ['--no-cache'])
                self.assertEqual(flags(theirs, 'abc', False), [], 'the cache serves the rest of the time')
        self.assertEqual(flags('from x\n  arg A=1 sites_build_env SITES_BUILD_ENV=""\n', 'abc', True), ['SITES_BUILD_ENV=abc'])

    def test_the_template_reads_the_mark_where_it_compiles(self):
        text = (ENGINE / 'templates/nextjs/Dockerfile').read_text()
        stage = text.split('AS build')[1].split('\nFROM ')[0]
        self.assertLess(stage.index('COPY . .'), stage.index('ARG SITES_BUILD_ENV'), 'after the copy, so what comes before stays in the cache')
        self.assertRegex(stage, r'ARG SITES_BUILD_ENV=""\n(#.*\n)*RUN --mount=type=secret,id=buildenv\S+ \\\n    --mount=type=cache,id=next-\$\{SITES_BUILD_ENV\},\S+ \\\n    : "\$SITES_BUILD_ENV"; ')
        self.assertIn('run build', stage)

    def test_each_site_has_its_own_build_folders(self):
        """The Dockerfile names them, and the repo of a site may write its own Dockerfile."""
        def space(image):
            return next(a for a in build_command(self.built(), self.shop(image=image), f'{image}:1') if 'CACHE_MOUNT_NS' in a)
        self.assertEqual(space('sites/shop'), 'BUILDKIT_CACHE_MOUNT_NS=sites:shop')
        # Docker joins it to the name with a "/": without one inside, no site can write a name that falls in the folder of another.
        self.assertEqual(len({space(image) for image in ('web', 'web/app', 'web-app')}), 3)
        self.assertNotIn('/', space('a/b/c'))

    def test_a_step_done_for_a_site_is_not_reused_for_another(self):
        """Not only its folders: BuildKit gives the result of a step to whoever asks for the same one, and leaves the name of the folders out."""
        def host(image):
            return next(a for a in build_command(self.built(), self.shop(image=image), f'{image}:1') if a.startswith('BUILDKIT_SANDBOX_HOSTNAME='))
        self.assertEqual(len({host(image) for image in ('sites/shop', 'sites/blog', 'web', 'web/app', 'web-app')}), 5)
        self.assertRegex(host('a/long/name/for/an/image/of/a/site/that/ran/here/before'), r'^BUILDKIT_SANDBOX_HOSTNAME=[a-z0-9-]{1,63}$')

    def compile(self, app, mark='', build='exit 0'):
        """Runs the compile command of the Next.js template in a folder, as Docker does. `build` is what `npm run build` does."""
        text = (ENGINE / 'templates/nextjs/Dockerfile').read_text()
        command = text.split('ARG SITES_BUILD_ENV=""')[1].split('\nRUN ')[1].split('\n# ')[0].replace('\\\n', ' ')
        command = ' '.join(word for word in command.split() if not word.startswith('--mount'))
        tools = self.tmp / 'tools'
        tools.mkdir(exist_ok=True)
        for name, does in (('node', 'echo "${NODE:-v24.1.0}"'), ('npm', f'cd {app}; {build}')):
            (tools / name).write_text(f'#!/bin/sh\n{does}\n')
            (tools / name).chmod(0o755)
        (app / '.next/cache').mkdir(parents=True, exist_ok=True)
        return subprocess.run(['/bin/sh', '-c', command.replace('/app', str(app))], cwd=app, capture_output=True, text=True,
                              env={'PATH': f'{tools}:/usr/bin:/bin:/sbin', 'SITES_BUILD_ENV': mark})

    @unittest.skipUnless(shutil.which('sha256sum'), 'needs sha256sum')
    def test_what_the_template_keeps_between_two_builds(self):
        app = self.tmp / 'app'
        app.mkdir()
        (app / 'package.json').write_text('{}')
        (app / 'package-lock.json').write_text('1')
        cache = app / '.next/cache'
        fill = 'mkdir -p .next/cache/webpack .next/cache/fetch-cache; date > .next/cache/webpack/pack; touch .next/cache/fetch-cache/answer .next/cache/.tsbuildinfo .next/cache/.rscinfo .next/cache/.previewinfo'

        def kept(build='exit 0'):
            """What the next build finds, when it starts."""
            done = self.compile(app, build=f'ls -A .next/cache > {self.tmp}/found; {build}')
            return done.returncode, sorted((self.tmp / 'found').read_text().split())
        self.assertEqual(kept(fill), (0, []))
        self.assertEqual(kept(fill), (0, ['.rscinfo', '.tsbuildinfo', 'webpack']), 'the answers of other servers are asked again')
        (app / 'page.tsx').write_text('new')
        self.assertEqual(kept(fill), (0, ['.rscinfo', '.tsbuildinfo', 'webpack']), 'Next.js sees by itself which files changed')
        for name in ('package-lock.json', 'next.config.mjs', '.babelrc', 'tsconfig.json'):
            (app / name).write_text('changed')
            self.assertEqual(kept(fill), (0, []), name)
        self.assertEqual(kept(f'{fill}; exit 1'), (1, ['.rscinfo', '.tsbuildinfo', 'webpack']))
        self.assertFalse((cache / 'made-with').exists())
        self.assertEqual(kept(fill), (0, []), 'a build that failed leaves nothing for the next one')
        (cache / 'made-with').unlink()  # and the same when it was cut
        self.assertEqual(kept(fill), (0, []))

    def test_ports_of_the_server_that_containers_may_use(self):
        from sites.errors import UserError
        self.configure(firewall={'hostPorts': ['5432']})
        for port in ('0', '70000', '22 -j ACCEPT', '٣'):
            with self.subTest(port), self.assertRaises(UserError):
                self.configure(firewall={'hostPorts': [port]})

    def test_a_build_this_engine_does_not_know(self):
        for build, said in ((dict(privileged=True), 'build.privileged'), (dict(secrets=[{'source': 'vault'}]), 'vault is not a file'), (dict(context=''), 'no build.context')):
            with self.subTest(said), self.assertRaises(StepFailed) as caught:
                build_command(self.built(**build), self.shop(), 'x:1')
            self.assertIn(said, str(caught.exception))

    def test_trial(self):
        site = self.shop()
        resolved = {'name': 'x', 'networks': {'edge': {'name': 'site-shop'}}, 'secrets': {'buildenv': {'file': '/x'}}, 'services': {'site': {
            'image': f'sites/shop:{OLD}', 'build': {'context': '.'}, 'container_name': 'site-shop', 'restart': 'unless-stopped', 'networks': {'edge': None},
            'ports': ['80:80'], 'depends_on': {}, 'environment': {'KEY': SECRET}, 'read_only': True, 'cap_drop': ['ALL'], 'user': '1000:1000',
            'volumes': [{'type': 'bind', 'source': '/content', 'target': '/content', 'read_only': True}]}}}
        program = self.program({' config ': resolved})
        self.assertTrue(Docker().start_trial(site, OLD, None))
        call = program.calls[-1]
        self.assertEqual(call['line'], 'docker compose -p trial-shop -f - up -d --no-build --pull never --wait --wait-timeout 180')
        trial = json.loads(call['stdin'])
        self.assertEqual(set(trial), {'services', 'secrets'})
        service = trial['services']['site']
        self.assertEqual((service['container_name'], service['restart']), ('trial-shop', 'no'))
        for gone in ('networks', 'ports', 'build', 'depends_on'):
            self.assertNotIn(gone, service)
        for kept in ('read_only', 'cap_drop', 'user', 'volumes'):
            self.assertEqual(service[kept], resolved['services']['site'][kept])
        # The values of runtime.env go through stdin: never in the list of processes, never on the disk.
        self.assertNotIn(SECRET, ' '.join(program.lines()))
        self.assertIn(SECRET, call['stdin'])

    def test_what_cannot_be_tried_aside(self):
        service = {'image': 'x'}
        self.assertIsNotNone(trial_config({'services': {'site': {**service, 'volumes': [{'type': 'tmpfs'}]}}}, 'site', 't'))
        self.assertIsNone(trial_config({'services': {'site': {**service, 'volumes': [{'type': 'bind', 'source': '/data'}]}}}, 'site', 't'))
        self.assertIsNone(trial_config({'services': {'site': service, 'db': service}}, 'site', 't'))

    def test_two_releases_with_the_same_content(self):
        site = self.shop()
        self.program({'image ls': f'sha256:1 20260103T000000\nsha256:1 {OLD}\nsha256:2 20260101T000000\n'})
        self.assertEqual(Docker().releases(site), ['20260101T000000', OLD, '20260103T000000'])

    def test_a_tag_of_someone_else_is_not_a_release(self):
        """Cleaning removes every release that is not kept: "latest" must not be in the list."""
        site = self.shop(image='web-app')
        self.program({'image ls': f'sha256:1 latest\nsha256:2 {OLD}\nsha256:3 <none>\nsha256:4 v1.2\n'})
        self.assertEqual(Docker().releases(site), [OLD])

    def test_a_container_started_by_the_id_of_its_image(self):
        site = self.shop()
        self.program({'inspect': container('sha256:1', id='sha256:1'), 'image ls': f'sha256:1 {OLD}\n'})
        self.assertEqual(Docker().container(site)['release'], OLD)

    def test_naming_the_image_that_runs(self):
        """Docker keeps the name the container was started with. "latest" must not hide the release either."""
        site = self.shop(image='web-app')
        for started_as in ('web-app', 'web-app:latest', 'web-app@sha256:1', 'sha256:1', 'other:latest'):
            with self.subTest(started_as):
                tags = ['sha256:1 latest', 'sha256:2 20260105T000000']
                program = self.program({'inspect': container(started_as, id='sha256:1'), 'image ls': '\n'.join(tags)})
                self.assertNotIn(Docker().container(site)['release'], (OLD, '20260105T000000'))
                Docker().name_running_image(site, OLD)
                self.assertEqual(program.lines()[-1], f'docker image tag sha256:1 web-app:{OLD}')
                program.answers['image ls'] = '\n'.join([*tags, f'sha256:1 {OLD}'])
                self.assertEqual(Docker().container(site)['release'], OLD)

    def test_the_volumes_of_a_site(self):
        site = self.shop()
        mounts = [{'type': 'volume', 'source': 'data', 'target': '/data'}, {'type': 'volume', 'source': 'cache', 'target': '/cache'}, {'type': 'volume', 'target': '/none'}, {'type': 'tmpfs', 'target': '/tmp'},
                  {'type': 'bind', 'source': '/srv/photos', 'target': '/photos'}, {'type': 'bind', 'source': '/srv/content', 'target': '/content', 'read_only': True},
                  {'type': 'bind', 'source': f'{site.folder}/uploads', 'target': '/uploads'}]
        running = [{'Type': 'volume', 'Name': 'shop_data', 'Destination': '/data'}, {'Type': 'volume', 'Name': 'a1' * 32, 'Destination': '/none'},
                   {'Type': 'volume', 'Name': 'b2' * 32, 'Destination': '/from-the-image'}, {'Type': 'bind', 'Source': '/srv/photos', 'Destination': '/photos'}]
        program = self.program({' config ': {'services': {'site': {'volumes': mounts}, 'db': {}}, 'volumes': {'data': {'name': 'shop_data'}, 'cache': {'name': 'everyones', 'external': True}}},
                                ' ps ': 'c1\nc2\n', 'inspect c1': [{'Mounts': running}], 'inspect c2': CommandFailed(['docker'], 'Error: No such container: c2')})
        self.assertEqual(Docker().volumes(site), ({'shop_data': 'data', 'everyones': 'cache'}, ['/srv/photos'], ['/none', '/from-the-image']))
        self.assertIn(' --profile * config ', program.lines()[0], 'a service behind a profile has data too')
        self.assertEqual(program.calls[0]['env']['SITE_IMAGE'], 'sites/shop:none', 'compose does not read the file without one')

    def test_a_site_that_leaves(self):
        mounts = [{'Type': 'volume', 'Name': 'b2' * 32, 'Destination': '/from-the-image'}]
        answers = {'volume ls': 'site-shop_data\n', ' ps ': 'c1\n', 'inspect c1': [{'Mounts': mounts}], 'inspect site-shop': container(),
                   'image ls': f'sha256:1 {OLD}\nsha256:2 20260105T000000\nsha256:3 latest\n', f'image rm sites/shop:{OLD}': CommandFailed(['docker'], 'image is being used')}
        program = self.program(answers)
        self.assertEqual(Docker().take_down(self.shop()), ['b2' * 32, 'site-shop_data'])
        self.assertEqual(len(Docker().remove_images(self.shop())), 2, 'what stays is said')
        lines = program.lines()
        for part in ('compose -p site-shop down', 'compose -p copy-shop-a down', 'compose -p copy-shop-b down', 'compose -p trial-shop down', 'rm -f site-shop', 'image rm sites/shop:20260105T000000'):
            self.assertTrue(any(part in line for line in lines), part)
        self.assertFalse([line for line in lines if 'down' in line and (' -v' in line or '--volumes' in line) or 'volume rm' in line or 'latest' in line], 'its data stays')

    def test_a_site_that_leaves_a_project_older_than_itself(self):
        """Compose is told which services are those of the site: the project may hold others."""
        site = self.shop(project='stack', container='web')
        program = self.program({'inspect web': CommandFailed(['docker'], 'Error: No such container: web')})
        program.answers.update({'volume ls': 'stack_data\nstack_of-another-service\n', ' config ': {'services': {'web': {'volumes': [
            {'type': 'volume', 'source': 'data', 'target': '/data'}, {'type': 'volume', 'source': 'shared', 'target': '/shared'}]}}, 'volumes': {'data': {'name': 'stack_data'}, 'shared': {'name': 'theirs', 'external': True}}}})
        self.assertEqual(Docker().take_down(site), ['stack_data'], 'the person is told to erase these: not the data of another service, nor of another project')
        self.assertTrue([line for line in program.lines() if line.startswith(f'docker compose -p stack -f {site.folder}/compose.yml --profile * down')])
        self.assertFalse([line for line in program.lines() if line.startswith('docker compose -p stack down') or 'rm -f' in line])

    def test_a_volume(self):
        about = {'Name': 'shop_data', 'Mountpoint': '/x'}
        program = self.program({'volume inspect shop_data': [about], 'volume inspect gone': CommandFailed(['docker'], 'Error response from daemon: get gone: no such volume'),
                                'volume inspect stuck': CommandFailed(['docker'], 'Cannot connect')})
        self.assertEqual((Docker().volume('shop_data'), Docker().volume('gone')), (about, None))
        with self.assertRaises(CommandFailed):
            Docker().volume('stuck')
        self.assertEqual(Docker().make_volume(self.shop(), 'shop_data', 'data'), about)
        self.assertEqual(program.lines()[-2], 'docker volume create --label com.docker.compose.project=site-shop --label com.docker.compose.volume=data shop_data')

    def test_every_service_stops_and_starts(self):
        site, program = self.shop(), self.program()
        Docker().stop(site)
        self.assertEqual(program.lines()[-1], 'docker compose -p site-shop stop --timeout 30', 'without its file, which may be what was lost')
        Docker().up(site, OLD, first=True, recreate=True)
        self.assertRegex(program.lines()[-1], r'up -d --no-build --force-recreate --wait --wait-timeout 180$')

    def test_no_container(self):
        site = self.shop()
        self.program({'inspect': CommandFailed(['docker'], 'Error response from daemon: No such container: site-shop')})
        self.assertIsNone(Docker().container(site))

    def test_docker_does_not_answer(self):
        """Not the same as "no container": nothing may be decided from it."""
        site = self.shop()
        self.program({'inspect': CommandFailed(['docker'], 'Cannot connect to the Docker daemon')})
        with self.assertRaises(CommandFailed):
            Docker().container(site)

    def test_an_app_that_stops_by_itself(self):
        self.program({'inspect': container(networks=())})
        with self.assertRaises(StepFailed):
            Docker().address('trial-shop')

    def test_status(self):
        for state, wanted in (({'Running': True}, 'online'), ({'Running': True, 'Health': {'Status': 'starting'}}, 'online'), ({'Running': False}, 'down'),
                              ({'Running': True, 'Health': {'Status': 'unhealthy'}}, 'down'), ({'Running': True, 'Restarting': True}, 'down')):
            self.assertEqual(health(state), wanted, state)

    def test_the_proxy_joins_the_network_of_a_site(self):
        site = self.shop()
        program = self.program({'inspect traefik': container(networks=['edge'])})
        self.assertTrue(Docker().join(site, 'traefik'))
        self.assertEqual(program.lines()[-1], 'docker network connect site-shop traefik')
        program = self.program({'inspect traefik': container(networks=['edge', 'site-shop'])})
        self.assertTrue(Docker().join(site, 'traefik'))
        self.assertEqual(Docker().joined('traefik'), {'edge', 'site-shop'})
        self.assertFalse([line for line in program.lines() if 'connect' in line or 'create' in line])
        self.program({'inspect traefik': container(Running=False)})
        self.assertFalse(Docker().join(site, 'traefik'))
        self.assertEqual(Docker().joined('traefik'), set())

    # Going on with the container of another tool.

    def test_why_a_container_is_not_ours(self):
        site = self.shop(project='web', service='app', container='web-app-1', network='edge-web')
        good = {'services': {'app': {'container_name': 'web-app-1', 'networks': {'edge': None}}}, 'networks': {'edge': {'name': 'edge-web'}}}
        real = dict(project='web', service='app', networks=['edge-web'])

        def why(resolved=good, **found):
            self.program({'inspect': container(**{**real, **found}), ' config ': resolved})
            return Docker().why_not_ours(site)
        self.assertIsNone(why())
        self.assertIn('compose project other, the config says web', why(project='other'))
        self.assertIn('compose project None', why(project=None))
        self.assertIn('compose service web, the config says app', why(service='web'))
        self.assertIn('not in the network edge-web, but in bridge', why(networks=['bridge']))
        self.assertIn('no container named web-app-1 is running', why(Running=False))
        self.assertIn('has no service app with container_name', why({'services': {'app': {'container_name': 'x'}}}))
        self.assertIn('does not put app in the network edge-web', why({**good, 'networks': {'edge': {'name': 'site-shop'}}}))


class Groups(Case):
    """Several copies of a site. Its one container is in Commands."""

    def setUp(self):
        super().setUp()
        patch = mock.patch('sites.config.os.cpu_count', lambda: 8)
        patch.start()
        self.addCleanup(patch.stop)
        self.site = self.configure({'shop': {**SHOP, 'copies': 2}}).site('shop')

    def program(self, answers):
        program = Program(answers)
        for name in ('sites.shell.subprocess.run', 'sites.docker.subprocess.run'):
            patch = mock.patch(name, program)
            patch.start()
            self.addCleanup(patch.stop)
        return program

    def resolved(self, **site):
        return {'name': 'x', 'networks': {'edge': {'name': 'site-shop'}}, 'secrets': {'buildenv': {'file': '/x'}}, 'services': {'site': {
            'image': f'sites/shop:{OLD}', 'build': {'context': '.'}, 'container_name': 'site-shop', 'restart': 'unless-stopped', 'networks': {'edge': None},
            'environment': {'KEY': 'secret-value'}, 'read_only': True, 'cap_drop': ['ALL'], 'user': '1000:1000', 'mem_limit': str(1 << 30), 'cpus': 2, 'pids_limit': 256,
            'tmpfs': ['/tmp:size=64m'], 'security_opt': ['no-new-privileges:true'], **site}}}

    def serve(self, names):
        self.site.route.write_text(proxy.routes(self.site, names)['shop.yml'])

    def test_one_container_asks_nothing_more(self):
        """The default. The same questions to Docker as before a site could have copies."""
        site, program = self.configure({'shop': SHOP}).site('shop'), self.program({'inspect': container()})
        self.assertIsNone(Docker().beside(site, OLD))
        self.assertEqual(program.calls, [])
        self.assertEqual(Docker().container(site), {'release': OLD, 'status': 'online'})
        self.assertEqual(program.lines(), ['docker container inspect site-shop'])

    def test_start(self):
        program = self.program({' config ': self.resolved()})
        self.assertEqual(Docker().beside(self.site, OLD), GROUP_A)
        Docker().start_beside(self.site, GROUP_A, OLD)
        call = program.calls[-1]
        self.assertEqual(call['line'], 'docker compose -p copy-shop-a -f - up -d --no-build --pull never --remove-orphans --wait --wait-timeout 180')
        config = json.loads(call['stdin'])
        self.assertEqual(list(config['services']), GROUP_A)
        self.assertEqual(config['networks'], {'edge': {'name': 'site-shop', 'external': True}}, 'the network of the site is never made or removed')
        for name, service in config['services'].items():
            wanted = {**self.resolved()['services']['site'], 'container_name': name}
            wanted.pop('build')
            self.assertEqual(service, wanted, 'same image, limits, rights, variables, network and restart as the one container')
        self.assertNotIn('secret-value', ' '.join(program.lines()))

    def test_the_other_group_then_back_to_one(self):
        self.program({' config ': self.resolved()})
        self.serve(GROUP_A)
        self.assertEqual(Docker().beside(self.site, OLD), GROUP_B)
        self.serve(GROUP_B)
        self.assertEqual(Docker().beside(self.site, OLD), GROUP_A)
        self.site.side_by_side = False
        self.assertEqual(Docker().beside(self.site, OLD), ['site-shop'])

    def test_what_only_one_container_can_have(self):
        for what in (dict(volumes=[{'type': 'bind', 'source': '/data', 'target': '/data'}]), dict(ports=[{'target': 3000, 'published': '80'}]),
                     dict(networks={'edge': {'ipv4_address': '10.0.0.2'}}), dict(network_mode='host')):
            with self.subTest(what):
                self.program({' config ': self.resolved(**what)})
                self.assertIsNone(Docker().beside(self.site, OLD))
        two = self.resolved()
        two['services']['db'] = {'image': 'postgres'}
        self.assertIsNone(copies_config(two, 'site', GROUP_A))
        self.assertIsNotNone(copies_config(self.resolved(volumes=[{'type': 'bind', 'source': '/content', 'read_only': True}]), 'site', GROUP_A))

    def test_leave(self):
        """What the route names is never in the list."""
        for serving, stopped in ((GROUP_A, ['copy-shop-b', 'site-shop']), (GROUP_B, ['copy-shop-a', 'site-shop']), (['site-shop'], ['copy-shop-a', 'copy-shop-b'])):
            with self.subTest(serving):
                program = self.program({'inspect': container()})
                self.serve(serving)
                Docker().leave(self.site)
                lines = [line for line in program.lines() if 'inspect' not in line]
                self.assertEqual(lines, [line for name in stopped for line in (
                    ['docker stop -t 30 site-shop', 'docker rm site-shop'] if name == 'site-shop' else [f'docker compose -p {name} down --timeout 30'])])

    def test_status(self):
        def state(**answers):
            self.program({f'inspect copy-shop-{name}': found or CommandFailed(['docker'], 'Error: No such container: x') for name, found in answers.items()})
            return Docker().container(self.site)
        good, sick = container(), container(Health={'Status': 'unhealthy'})
        self.serve(GROUP_A)
        self.assertEqual(state(a1=good, a2=good), {'release': OLD, 'status': 'online'})
        self.assertEqual(state(a1=sick, a2=good), {'release': OLD, 'status': 'online'})
        self.assertEqual(state(a1=None, a2=good), {'release': OLD, 'status': 'online'})
        self.assertEqual(Docker().copies(self.site), {'copy-shop-a1': 'down', 'copy-shop-a2': 'online'})
        self.assertEqual(state(a1=sick, a2=sick), {'release': OLD, 'status': 'down'})
        self.assertIsNone(state(a1=None, a2=None))

    def test_memory(self):
        self.assertEqual([memory_limit(s) for s in ({'mem_limit': '1024'}, {'deploy': {'resources': {'limits': {'memory': '2048'}}}}, {})], [1024, 2048, 1 << 30])
        self.program({' config ': self.resolved()})
        with mock.patch('sites.docker.free_memory', lambda: 2 << 30):
            Docker().fits(self.site, GROUP_A, OLD)
        with mock.patch('sites.docker.free_memory', lambda: (2 << 30) - 1), self.assertRaisesRegex(StepFailed, r'2 x mem_limit is 2\.0 GB, the server has 2\.0 GB left. Nothing was started'):
            Docker().fits(self.site, GROUP_A, OLD)

    def test_logs(self):
        program = self.program({})
        patch = mock.patch('sites.docker.subprocess.Popen', lambda args, **kw: contextlib.nullcontext(mock.Mock(stdout=program(args).stdout.splitlines())))
        patch.start()
        self.addCleanup(patch.stop)
        with mock.patch.object(Docker, '_gives', lambda docker, name, lines: True):
            Docker().follow_logs(self.site, True)
            self.serve(GROUP_B)
            Docker().follow_logs(self.site, False)
        self.assertEqual(program.lines(), ['docker logs --timestamps --tail 200 -f site-shop', 'docker compose -p copy-shop-b logs --timestamps --tail 200'])
        with mock.patch.object(Docker, '_gives', lambda docker, name, lines: lines <= 30 or name.endswith('b1')):  # a hole in the log of one copy
            Docker().follow_logs(self.site, False)
        self.assertEqual(program.lines()[-1], 'docker compose -p copy-shop-b logs --timestamps --tail 25')

    def test_logs_without_end(self):
        """The code of a preview chooses how much it writes while it is checked, and root reads it: 20000 messages may hold 320 MB."""
        (self.tmp / 'docker').write_text('#!/bin/sh\nhead -c 40000000 /dev/zero | tr "\\0" x\necho\necho the end >&2\n')
        (self.tmp / 'docker').chmod(0o755)
        with mock.patch.dict(os.environ, PATH=f'{self.tmp}:{os.environ["PATH"]}'):
            said = Docker().logs('site-shop', since='2026-01-02T00:00:00Z')
        self.assertLess(len(said), 20_000_000)
        self.assertTrue(said.endswith('the end\n'))

    def test_logs_are_read_from_a_folder_of_the_system(self):
        """compose reads the files of the folder where it runs: a person may be in the folder of a repo."""
        (self.tmp / 'docker').write_text('#!/bin/sh\npwd >> "$SEEN"\n')
        (self.tmp / 'docker').chmod(0o755)
        with mock.patch.dict(os.environ, {'PATH': f'{self.tmp}:{os.environ["PATH"]}', 'SEEN': str(self.tmp / 'seen')}):
            for names in ([], GROUP_B):
                self.serve(names) if names else None
                Docker().follow_logs(self.site, False)
            Docker().logs('site-shop')
        self.assertEqual(set((self.tmp / 'seen').read_text().split()), {'/'})


if __name__ == '__main__':
    unittest.main()
