"""Check that a site works the way a visitor uses it: its pages, the scripts and styles they need, its redirects.

The same checks run against a new version aside (its container), through the proxy, and from the Internet.
"""
import concurrent.futures
import contextlib
import html
import http.client
import re
import socket
import ssl
import threading
import time
from typing import NamedTuple
from urllib.parse import quote, urlsplit

from . import applogs, logs, proxy as proxies  # here, proxy() is a visitor
from .shell import printable

ASSET = re.compile(r'(?:src|href)="(/(?!/)[^"?]{1,2000}\.(?:js|css|woff2))["?]')
FILES = 5000  # scripts and styles of a site that are asked for: a page made to list a million would fill the memory
LOC = re.compile(r'<loc>([^<]*)</loc>')
LARGEST = 50 * 1000 * 1000  # bytes read of one answer
BUSY = (429, 502, 503, 504)
ANSWER, CHECKS = 60, 10 * 60  # seconds for one answer, and for all those of a site: one that never ends would hold back every other site


class Answer(NamedTuple):
    status: int       # 0: no answer
    headers: dict
    body: bytes

    @property
    def text(self):
        return self.body.decode('utf8', 'replace')


class Visitor:
    """Sends requests to one address, whatever the domain asked for. Without an address: over HTTPS, through DNS."""

    def __init__(self, address=None, headers=None, pause=2):
        self.address, self.headers, self.pause, self.end = address, headers or {}, pause, None

    def get(self, host, path, tries=4):
        """The answer, without following redirects. Tries again when the server is busy or does not answer."""
        path = quote(path, safe="/%:@!$&'()*+,;=~?")  # a page may be written with accents or spaces
        for left in reversed(range(tries)):
            if self.end and time.monotonic() > self.end:
                return Answer(0, {}, b'no time left')
            try:
                c = http.client.HTTPConnection(self.address, timeout=20) if self.address else \
                    http.client.HTTPSConnection(host, timeout=20, context=ssl.create_default_context())
                try:
                    with at_most(ANSWER, c):
                        c.request('GET', path, headers={'Host': host, 'User-Agent': 'sites-check', 'Accept': '*/*', **self.headers})
                        r = c.getresponse()
                        answer = Answer(r.status, {k.lower(): v for k, v in r.getheaders()}, r.read(LARGEST))
                finally:
                    c.close()
            except (OSError, http.client.HTTPException) as e:
                answer = Answer(0, {}, str(e).encode())
            if not left or answer.status not in (0, *BUSY):
                return answer
            time.sleep(self.pause)


@contextlib.contextmanager
def at_most(seconds, connection):
    """The timeout of a connection is the one between two bytes: an answer sent byte by byte would last for days."""
    connection.connect()
    late, wire = threading.Event(), connection.sock

    def hang_up():
        late.set()
        with contextlib.suppress(OSError):
            socket.socket.shutdown(wire, socket.SHUT_RDWR)
    timer = threading.Timer(seconds, hang_up)
    timer.daemon = True
    timer.start()
    try:
        yield
    finally:
        timer.cancel()
    if late.is_set():
        raise TimeoutError(f'still answering after {seconds} seconds')


def container(docker, site, name):
    # The proxy says "https" to the app: say the same, or an app that forces https would only redirect.
    return Visitor(f'{docker.address(name)}:{site.port}', {'X-Forwarded-Proto': 'https'})


def proxy(config, site=None):
    """Like a visitor of this site. For a preview, one who has the password."""
    return Visitor(config.proxy_address, {'Authorization': site.access.header} if site and site.access else None)


def internet():
    return Visitor()


def group(visitor, site):
    """The group of copies the proxy sends visitors to, as the proxy itself says it: "a", "b", or empty for none."""
    return next((letter for letter in 'ab' if visitor.get(site.domain, proxies.mark(site, letter), tries=1).status == 418), '')


def spread(items, most):
    """At most `most` items, taken evenly over the whole list."""
    return items if len(items) <= most else [items[i * len(items) // most] for i in range(most)]


def in_groups(pool, ask, paths):
    """pool.map() keeps every answer that comes before the one it waits for, up to 50 MB each. Here, four at most."""
    for i in range(0, len(paths), 4):
        yield from pool.map(ask, paths[i:i + 4])


def sitemap(visitor, site, path, problems, depth=0):
    """Paths listed in a sitemap, and in the sitemaps it points to."""
    answer = visitor.get(site.domain, path)
    try:
        found = [urlsplit(html.unescape(u).strip()) for u in LOC.findall(answer.text)]
    except ValueError as e:
        problems.append(f'{path} lists something that is not an address: {e}')
        return []
    if answer.status != 200 or not found:
        problems.append(f'{path} answered {answer.status} with {len(found)} address(es). '
                        'A site without a sitemap: set check.sitemap to null in config.json')
        return []
    elsewhere = sorted({u.netloc for u in found if u.netloc != site.domain})
    if elsewhere:
        problems.append(f'{path} lists addresses of another domain: {", ".join(elsewhere[:3])}')
    paths = [u.path or '/' for u in found if u.netloc == site.domain]
    if '<sitemapindex' in answer.text and depth == 0:
        return [p for child in paths for p in sitemap(visitor, site, child, problems, 1)]
    return paths


def instead(site, path, answer):
    """What to write in the config when a page that works does not answer 200: it is the first thing many people meet."""
    if path not in site.check['pages']:
        return ''
    if 300 <= answer.status < 400:
        try:
            to = urlsplit(answer.headers.get('location') or '')
        except ValueError:
            return ''
        if to.netloc not in ('', site.domain):
            return f': it leads to {to.geturl()[:200]}'
        if not to.path.startswith('/') or to.path == path:
            return ''
        return f': it leads to {to.path[:200]}. If that is right, list that page instead of {path} in check.pages of config.json'
    if path == '/' and answer.status in (401, 403, 404):
        return '. If that is right, list a page that answers 200 instead of / in check.pages of config.json'
    return ''


def problems_of(visitor, site, redirects=True):
    """(what is wrong, how many things were checked). An empty list means the site works."""
    problems, rules, visitor.end = [], site.check, time.monotonic() + CHECKS
    counts = dict(pages=0, files=0, redirects=0)
    pages = list(rules['pages'])
    if rules['sitemap']:
        listed = list(dict.fromkeys(sitemap(visitor, site, rules['sitemap'], problems)))
        pages += spread(listed, rules['maxPages'])
    pages = list(dict.fromkeys(pages))

    files = set()
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        ask = lambda path: visitor.get(site.domain, path)  # noqa: E731
        for path, answer in zip(pages, in_groups(pool, ask, pages)):
            counts['pages'] += 1
            if answer.status != 200:
                problems.append(f'{path} answered {answer.status or "nothing"}{instead(site, path, answer)}')
                continue
            if 'text/html' in answer.headers.get('content-type', ''):
                if '</html>' not in answer.text.lower():
                    problems.append(f'{path} is cut before its end')
                for found in ASSET.finditer(answer.text):
                    if len(files) >= FILES:
                        break
                    files.add(html.unescape(found[1]))
            if re.search(re.escape(site.domain) + r':\d+', answer.text):
                problems.append(f'{path} shows an address with an internal port')
        files = sorted(files)
        for path, answer in zip(files, in_groups(pool, ask, files)):
            counts['files'] += 1
            if answer.status != 200 or not answer.body:
                problems.append(f'{path} (used by the pages) answered {answer.status or "nothing"}')

    if rules['headers']:
        sent = visitor.get(site.domain, '/').headers
        problems += [f'the home page does not send the header {h}' for h in rules['headers'] if h.lower() not in sent]

    if 'Authorization' in visitor.headers:
        status = Visitor(visitor.address).get(site.domain, '/', tries=1).status
        if status != 401:
            problems.append(f'without the password, / answered {status or "nothing"} instead of 401')

    # The proxy answers for the other domains, not the container.
    for other in site.aliases if redirects else []:
        for path in ('/', '/some/page?x=1&y=a%20b'):
            counts['redirects'] += 1
            answer, want = visitor.get(other, path), f'https://{site.domain}{path}'
            if answer.status not in (301, 308) or answer.headers.get('location') != want:
                problems.append(f'{other}{path} answered {answer.status or "nothing"} to {answer.headers.get("location")}, expected {want}')
    if time.monotonic() > visitor.end:
        problems.insert(0, f'the checks were stopped after {CHECKS // 60} minutes')
    visitor.end = None
    return [printable(p) for p in problems], counts  # a path of its sitemap could hold the codes that drive a terminal


def log_errors(docker, site, name, since):
    """Errors the app wrote in its log while it was being checked, for instance a page it could not store."""
    pattern = site.check['logErrors']
    said = docker.logs(name, since=since) if pattern else ''
    count = sum(1 for line in said.splitlines() if re.search(pattern, line))
    if not count:
        return []
    # Hidden before it is cut: nothing would recognise the first half of a value.
    hidden = logs.clean(said, applogs.values_of(site, docker.look([name]).values()))
    first = next((line.strip() for line in hidden.splitlines() if re.search(pattern, line)), '')
    return [f'{count} error(s) in its log, for instance: {first[:200]}']


def now():
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


def summary(counts, problems):
    checked = f'{counts["pages"]} pages, {counts["files"]} files, {counts["redirects"]} redirects checked, {len(problems)} problem(s)'
    return '\n'.join([checked, *(f' - {p}' for p in problems[:30])])
