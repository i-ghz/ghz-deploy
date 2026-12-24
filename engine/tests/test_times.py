"""How long each step took, read in a build log."""
import unittest

from support import ENGINE
from sites import times

LOG = """shop 20260102T000000, commit bbbbbbb A change (#7)

== copy the commit
-- copy the commit: 1.3 s

== build
#0 building with "default" instance using docker driver

#1 [internal] load build definition from Dockerfile
#1 DONE 0.1s

#8 [deps 3/5] RUN apk add --no-cache libc6-compat
#8 CACHED

#9 [deps 5/5] RUN --mount=type=cache,id=packages,target=/packages     if [ -f pnpm-lock.y...
#9 1.204 npm warn deprecated
#9 ...

#10 [prod 5/5] RUN --mount=type=cache,id=packages,target=/packages     if [ -f pnpm-lock.y...
#10 DONE 41.0s

#9 [deps 5/5] RUN --mount=type=cache,id=packages,target=/packages     if [ -f pnpm-lock.y...
#9 60.112 added 900 packages
#9 DONE 62.5s

#11 [build 1/3] COPY . .
#11 DONE 0.8s

#12 [build 2/3] RUN --mount=type=secret,id=buildenv,target=/app/.env.production.local ...
#12 5.000 == a title of the app
#12 DONE 90.2s

#13 [build 3/3] RUN mkdir -p /out public .next/cache
#13 DONE 0.3s

#14 exporting to image
#14 exporting layers 3.9s done
#14 DONE 4.2s
-- build: 160.0 s

== try it aside
-- try it aside: 9.8 s
"""


class Times(unittest.TestCase):
    def test_summary(self):
        self.assertEqual(times.summary(LOG).splitlines(), [
            '',
            '== how long it took',
            '    1.3 s  copy the commit',
            '  160.0 s  build',
            '          install: 62.5 s',
            '          compile: 90.5 s',
            '          export: 4.2 s',
            '    9.8 s  try it aside'])

    def test_from_the_cache(self):
        log = '-- build: 3.0 s\n#1 [deps 5/5] RUN npm ci\n#1 CACHED\n#2 [prod 5/5] RUN npm ci\n#2 CACHED\n#3 [build 2/3] RUN npm run build\n#3 DONE 2.0s\n'
        self.assertIn('          install: nothing to do, it comes from the cache\n          compile: 2.0 s', times.summary(log))
        self.assertEqual(times.inside_the_build(log), {'install': None, 'compile': 2.0})

    def test_the_dockerfile_of_someone_else(self):
        for stage, command, wanted in (('stage-0', 'RUN npm ci', 'install'), ('', 'RUN yarn install && yarn build', 'install'), ('builder', 'RUN pnpm run build', 'compile'),
                                       ('', 'RUN apt-get install -y curl', 'install'), ('', 'RUN mkdir /x', None), ('deps', 'RUN --mount=...', 'install')):
            self.assertEqual(times.part(stage, command), wanted, command)
        self.assertEqual(times.inside_the_build('#1 [3/7] RUN npm ci\n#1 DONE 5.0s\n#2 [4/7] RUN npm install x\n#2 DONE 1.0s\n'), {'install': 6.0})

    def test_a_build_that_failed(self):
        self.assertEqual(times.inside_the_build('#1 [deps 5/5] RUN npm ci\n#1 DONE 5.0s\n#2 [build 2/3] RUN npm run build\n#2 ERROR: process did not complete\n'), {'install': 5.0})

    def test_the_stages_of_the_template_have_the_names_that_are_read(self):
        text = (ENGINE / 'templates/nextjs/Dockerfile').read_text()
        for stage in ('deps', 'prod', 'build'):
            self.assertIn(f' AS {stage}\n', text)

    def test_nothing_to_read(self):
        self.assertEqual(times.summary(''), '')


if __name__ == '__main__':
    unittest.main()
