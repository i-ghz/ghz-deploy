"""The page checks, against a real little web server."""
import contextlib
import http.server
import threading
import time
import unittest
from unittest import mock

from support import SHOP, Case
from sites import check

PAGE = '<html><head><link href="/app.css?v=1"><script src="/app.js"></script><script src="//cdn.example.com/x.js"></script></head></html>'


class Server(http.server.ThreadingHTTPServer):
    """Answers what `pages` says: {(host, path): (status, headers, body)}, or a list of answers given one after the other."""
    daemon_threads = True

    def __init__(self):
        self.pages, self.asked = {}, []
        super().__init__(('127.0.0.1', 0), Handler)
        threading.Thread(target=self.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True).start()

    def put(self, path, body='', status=200, host='www.example.com', **headers):
        self.pages[host, path] = (status, {'Content-Type': 'text/html', **{k.replace('_', '-'): v for k, v in headers.items()}}, body)


class Drip(str):
    """A body, or headers, sent one letter at a time, without end."""


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.asked.append((self.headers['Host'], self.path))
        answer = self.server.pages.get((self.headers['Host'], self.path), (404, {}, 'nothing here'))
        if isinstance(answer, list):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        status, headers, body = answer
        if isinstance(body, Drip):
            self.wfile.write(b'HTTP/1.1 200 OK\r\ncontent-length: 40000000\r\n' + (b'\r\n' if 'page' in body else b''))
            with contextlib.suppress(OSError):
                while True:
                    self.wfile.write(b'x')
                    time.sleep(0.05)
            return
        body = body.encode()
        self.send_response(status)
        for name, value in {'Content-Length': str(len(body)), **headers}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class Pages(Case):
    def setUp(self):
        super().setUp()
        self.server = Server()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.server.put('/', PAGE)
        self.server.put('/app.css', 'a{}', Content_Type='text/css')
        self.server.put('/app.js', 'x()', Content_Type='text/javascript')
        for path in ('/', '/some/page?x=1&y=a%20b'):
            self.server.put(path, status=301, host='example.com', Location=f'https://www.example.com{path}')

    def problems(self, redirects=True, **rules):
        site = self.configure({'shop': {**SHOP, 'check': rules}}).site('shop')
        self.counts = None
        visitor = check.Visitor(f'127.0.0.1:{self.server.server_port}', pause=0)
        found, self.counts = check.problems_of(visitor, site, redirects)
        return found

    def test_a_site_that_works(self):
        self.assertEqual(self.problems(), [])
        self.assertEqual(self.counts, {'pages': 1, 'files': 2, 'redirects': 2})

    def test_a_page_with_an_error(self):
        self.server.put('/about', 'x', status=500)
        self.assertEqual(self.problems(pages=['/', '/about', '/missing']), ['/about answered 500', '/missing answered 404'])

    def test_a_script_that_is_missing(self):
        del self.server.pages['www.example.com', '/app.js']
        self.assertEqual(self.problems(), ['/app.js (used by the pages) answered 404'])

    def test_a_page_cut_in_the_middle(self):
        self.server.put('/', '<html><body>')
        self.assertEqual(self.problems(), ['/ is cut before its end'])

    def test_an_answer_that_never_ends(self):
        """One byte now and then is never late for the timeout of a connection. Without a limit, no other site is deployed meanwhile."""
        for where in ('in its page', 'in its headers'):
            with self.subTest(where), mock.patch.object(check, 'ANSWER', 0.3):
                self.server.put('/', Drip(where))
                before = time.monotonic()
                self.assertEqual(self.problems(redirects=False), ['/ answered nothing'])
                self.assertLess(time.monotonic() - before, 5)

    def test_a_site_that_is_slow_everywhere(self):
        """Each answer is in time, but there is always one more: a sitemap may list thousands of others."""
        asked = []

        def slow(connection, method, path, **kw):
            asked.append(path)
            time.sleep(0.02)
            raise ConnectionError('x')
        self.server.put('/sitemap.xml', '<sitemapindex>' + ''.join(f'<loc>https://www.example.com/{i}.xml</loc>' for i in range(200)))
        real = check.http.client.HTTPConnection.request
        with mock.patch.object(check, 'CHECKS', 0.3), mock.patch.object(check.http.client.HTTPConnection, 'request',
                                                                      lambda c, method, path, **kw: (real if path == '/sitemap.xml' else slow)(c, method, path, **kw)):
            found = self.problems(sitemap='/sitemap.xml')
        self.assertRegex(found[0], 'the checks were stopped')
        self.assertLess(len(asked), 100)

    def test_what_it_keeps_in_memory(self):
        """The first file is slow, the others are large: they do not pile up behind it."""
        waiting, seen = threading.Semaphore(0), []

        class Slow(check.Visitor):
            def get(self, host, path, tries=4):
                if path == '/':
                    return check.Answer(200, {'content-type': 'text/html'}, ('</html>' + ''.join(f'<a href="/{i:02}.js">' for i in range(40))).encode())
                if path == '/00.js':
                    waiting.acquire(timeout=0.3)
                    seen.append(len(asked))
                asked.append(path)
                return check.Answer(200, {}, b'x')
        asked, site = [], self.configure({'shop': {**SHOP, 'check': {'sitemap': None}}}).site('shop')
        self.assertEqual(check.problems_of(Slow('127.0.0.1:1'), site, False)[0], [])
        self.assertLess(seen[0], 4)

    def test_a_page_that_lists_too_many_files(self):
        """Five thousand are asked for, not the million a page can name."""
        self.addCleanup(setattr, check, 'FILES', check.FILES)
        check.FILES = 20
        self.server.put('/', '<html>' + ''.join(f'<script src="/{i}.js"></script>' for i in range(500)) + f'<script src="/{"x" * 3000}.js"></script></html>')
        self.problems(sitemap=None)
        self.assertEqual(self.counts['files'], 20)

    def test_what_a_site_may_write_on_the_terminal(self):
        self.server.put('/sitemap.xml', '<loc>https://www.example.com/\x1b]52;c;ZWNobyBvd25lZA==\x07a</loc>')
        self.assertEqual(self.problems(sitemap='/sitemap.xml', redirects=False), ['/a answered 404'])

    def test_an_internal_port(self):
        self.server.put('/', PAGE + 'https://www.example.com:3000/x')
        self.assertEqual(self.problems(), ['/ shows an address with an internal port'])

    def test_redirects(self):
        self.server.put('/', status=302, host='example.com', Location='https://www.example.com/')
        self.assertIn('example.com/ answered 302', self.problems()[0])
        self.assertEqual(self.problems(redirects=False), [])

    def test_headers(self):
        self.server.put('/', PAGE, X_Frame_Options='DENY')
        self.assertEqual(self.problems(headers=['x-frame-options', 'Strict-Transport-Security']), ['the home page does not send the header Strict-Transport-Security'])

    def test_sitemap(self):
        self.server.put('/sitemap.xml', '<sitemapindex><loc>https://www.example.com/a.xml</loc></sitemapindex>')
        self.server.put('/a.xml', '<loc> https://www.example.com/one </loc><loc>https://www.example.com/caf\u00e9</loc><loc>https://old.example.com/x</loc>')
        self.server.put('/one', '<html></html>')
        self.server.put('/caf%C3%A9', '<html></html>')
        self.assertEqual(self.problems(sitemap='/sitemap.xml'), ['/a.xml lists addresses of another domain: old.example.com'])
        self.assertEqual(self.counts['pages'], 3)

    def test_no_sitemap(self):
        self.assertIn('set check.sitemap to null', self.problems(sitemap='/sitemap.xml')[0])

    def test_a_large_sitemap(self):
        urls = [f'/p{n}' for n in range(500)]
        self.server.put('/sitemap.xml', ''.join(f'<loc>https://www.example.com{u}</loc>' for u in urls))
        for u in urls:
            self.server.put(u, '<html></html>')
        self.assertEqual(self.problems(sitemap='/sitemap.xml', maxPages=10), [])
        self.assertEqual(self.counts['pages'], 11)
        self.assertIn(('www.example.com', '/p450'), self.server.asked, 'taken over the whole list')

    def test_busy_then_fine(self):
        good = self.server.pages['www.example.com', '/']
        self.server.pages['www.example.com', '/'] = [(502, {}, ''), (429, {}, ''), good]
        self.assertEqual(self.problems(), [])

    def test_nobody_answers(self):
        answer = check.Visitor('127.0.0.1:1', pause=0).get('www.example.com', '/', tries=2)
        self.assertEqual(answer.status, 0)

    # What a hostile page can do to the checks, which run as root.

    def test_hostile_sitemap(self):
        start = time.monotonic()
        self.server.put('/sitemap.xml', '<loc>' + ' ' * 2_000_000)
        self.assertIn('0 address(es)', self.problems(sitemap='/sitemap.xml')[0])
        self.server.put('/sitemap.xml', '<loc>https://[x/</loc>')
        self.assertIn('is not an address', self.problems(sitemap='/sitemap.xml')[0])
        self.assertLess(time.monotonic() - start, 5)

    def test_hostile_page(self):
        """Another host, a line break in a request, letters that HTTP does not have: nothing leaves this one address."""
        self.server.put('/', '<html><script src="/a&#13;&#10;Host: evil.js"></script><link href="/\u00e9 .css"><script src="//evil.example.net/x.js"></script></html>')
        self.assertEqual(len(self.problems()), 2)
        self.assertEqual({host for host, _ in self.server.asked}, {'www.example.com', 'example.com'})
        self.assertIn(('www.example.com', '/a%0D%0AHost:%20evil.js'), self.server.asked)

    def test_an_endless_page(self):
        self.addCleanup(setattr, check, 'LARGEST', check.LARGEST)
        check.LARGEST = 1000
        self.server.put('/', '<html>' + 'x' * 100_000)
        self.assertEqual(self.problems(), ['/ is cut before its end'])


class Log(Case):
    def test_errors_the_app_wrote(self):
        site = self.configure({'shop': SHOP}).site('shop')

        class Docker:
            def logs(self, name, since=None):
                return 'ready\n Error: EROFS: read-only file system\nEROFS again\n'

            def look(self, names):
                return {}
        self.assertEqual(check.log_errors(Docker(), site, 'x', None), ['2 error(s) in its log, for instance: Error: EROFS: read-only file system'])
        site.runtime_env.write_text('DATABASE_URL=postgres://shop:hunter2hunter2@db.example.com/shop\n')
        for before in range(140, 200, 7):  # a line is cut at 200 characters: not in the middle of a value, whose first half nothing would recognise
            Docker.logs = lambda docker, name, since=None: f'EROFS {"x" * before} postgres://shop:hunter2hunter2@db.example.com/shop\n'  # noqa: B023
            self.assertNotIn('postgres', check.log_errors(Docker(), site, 'x', None)[0])
        site.check['logErrors'] = ''
        self.assertEqual(check.log_errors(Docker(), site, 'x', None), [])


if __name__ == '__main__':
    unittest.main()
