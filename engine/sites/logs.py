"""Build logs: hide the site's secret values, then keep the end of the log if it is too long.

The raw log only exists in the release's work folder, readable by root, and is deleted with it. What is published is
always the output of publish(), or of Live while the release is built.
"""
import base64
import codecs
import contextlib
import json
import re
import threading
import time
from urllib.parse import quote, quote_plus, unquote, urlsplit

from .shell import CommandFailed, printable
from .store import write_text

LIMIT = 200 * 1000
READ = 100 * LIMIT  # a build can write without end: only the end of its log is ever read
SHORT = 8
EVERY = 2                   # seconds between two versions of a log that is still being written
WINDOW = LIMIT + LIMIT // 2  # and how much of its end is read each time
# A terminal code, or the end of a line, of which only the beginning is written yet.
UNFINISHED = re.compile(r'(?:\x1b(?:\[[0-?]*[ -/]*|\][^\x07\x1b]*\x1b?)?|\r)\Z')


def forms(value):
    """The value, and the other shapes a program may print it in."""
    urls = {quote(value, safe=''), quote(value, safe="!'()*"), quote_plus(value, safe='*')}
    out = {value, value.strip(), *in_json(value), *urls, *(re.sub('%..', lambda code: code[0].lower(), url) for url in urls)}
    if len(value) >= SHORT:
        out |= {base64.b64encode(value.encode()).decode(), *inside_base64(value.encode())}
        out |= {line.strip() for line in value.splitlines() if len(line.strip()) >= SHORT}  # a key on several lines
    try:
        password = urlsplit(value).password  # postgres://user:password@host
    except ValueError:
        password = None
    if password:
        out |= forms(password) | forms(unquote(password))
    return {v for v in out if v}


def in_json(value):
    """The value inside a JSON text. Every language escapes the quotes, and each has its own list of other characters: "/" in PHP, <>& in Go
    and Ruby, =' too in Java, nearly all signs in .NET."""
    code = lambda c: f'\\u{ord(c[0]):04x}'  # noqa: E731
    for text in (json.dumps(value)[1:-1], json.dumps(value, ensure_ascii=False)[1:-1]):
        yield from (text, text.replace('/', '\\/'), re.sub('[<>&]', code, text), re.sub("[<>&=']", code, text))
    yield re.sub('[^ -~]|["\'&+<>`]', lambda c: f'\\u{ord(c[0]):04X}', value.replace('\\', '\\\\'))


def inside_base64(value):
    """What base64 makes of this value when other text stands around it, as in "user:value" or "NAME=value": four letters for three bytes, so
    they depend on where the value starts. The letters that also hold a piece of that other text are left out."""
    for before in range(3):
        text = base64.b64encode(bytes(before) + value).decode()
        sure = text[(0, 2, 3)[before]:len(text) - (0, 3, 2)[(before + len(value)) % 3]]
        yield from (sure, sure.replace('+', '-').replace('/', '_'))


def shapes(values):
    """Every form of every value, the longest first."""
    return sorted({f for v in values for f in forms(v)}, key=len, reverse=True)


def finder(text, every):
    """What finds these shapes in this text, or None. Most of them are not in it: asking that first, one by one, is many
    times faster than one search for all of them."""
    parts = [re.escape(v) if len(v) >= SHORT else rf'(?<![A-Za-z0-9]){re.escape(v)}(?![A-Za-z0-9])' for v in every if v in text]
    return re.compile('|'.join(parts)) if parts else None


def clean(text, values):
    """The text with every value replaced by ***. A value under 8 characters is replaced where it stands alone, so
    DEBUG=1 does not turn every 1 inside a number into stars."""
    text = printable(text)
    found = finder(text, shapes(values))
    return found.sub('***', text) if found else text


def sentence(problem, values):
    """A problem in one line for the dashboard and the journal. Docker repeats lines of an env file when it complains. Its whole answer is
    cleaned before it is cut: the text of the exception is cut first, and could start with the second half of a value."""
    output = isinstance(problem, CommandFailed)
    text = ' '.join(clean(problem.output if output else str(problem), values).split())
    return f'{problem.program} failed: {text[-450:]}' if output else text[:500]  # a command says why at the end


def clean_so_far(raw, values):
    """clean() for a log that is still being written. Its end may be the first half of a value, or of a terminal code: it is
    held back until the rest comes. What this returns is always the beginning of what clean() gives for the whole log."""
    return hide_so_far(printable(UNFINISHED.sub('', raw)), shapes(values))


def hide_so_far(text, every, stars=lambda match: '***'):
    """The same for a text without terminal codes and the shapes of the values. `stars`: what takes the place of one."""
    end = min((start_of(v, text) for v in every), default=len(text))
    out, done, found = [], 0, finder(text, every)
    for match in found.finditer(text) if found else ():
        if match.end() > end:
            end = min(end, match.start())
            break
        out += [text[done:match.start()], stars(match)]
        done = match.end()
    return ''.join(out) + text[done:end]


def start_of(value, text):
    """Where the end of the text could be the start of this value. The length of the text when it cannot. A whole value
    counts too: what follows it decides whether a short one stands alone."""
    at = text.find(value[0], max(0, len(text) - len(value)))
    while at >= 0:
        if value.startswith(text[at:]):
            return at
        at = text.find(value[0], at + 1)
    return len(text)


def cap(text, limit=LIMIT):
    """At most `limit` bytes. The end is kept: that is where a build says why it failed."""
    data = text.encode('utf8')
    if len(data) <= limit:
        return text
    note = '[the beginning of this log was cut]\n'
    return note + data[-(limit - len(note)):].decode('utf8', 'ignore')


def read(path):
    """The end of a raw log. What is cut here is far from what publish() keeps: half a secret at the edge is never shown."""
    with open(path, 'rb') as f:
        f.seek(max(0, f.seek(0, 2) - READ))
        return f.read().decode('utf8', 'replace')


def publish(raw, target, values):
    """Clean first, cut after: cutting first could leave half a secret at the edge."""
    _write(clean(raw, values), target)


def _write(cleaned, target):
    target.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    write_text(target, cap(cleaned), 0o644)


class Live:
    """The log of a release while it is built: cleaned like the final one, replaced in one move, every two seconds at most.

    It has a thread of its own, because a deployment spends its time waiting for commands. Whatever goes wrong here is
    dropped: the deployment never sees it, and publish() writes the whole log at the end. `values` is called each time: a
    person may change the env files by hand meanwhile."""

    def __init__(self, raw, target, values):
        self.raw, self.target, self.values = raw, target, values
        self.size, self.over = None, threading.Event()
        self.thread = threading.Thread(target=self._follow, daemon=True)

    def show(self):
        with contextlib.suppress(Exception):
            size, text = self._read()
            if size == self.size:
                return
            values = self.values()  # read after the text: they are at least as new as it is
            shown = clean_so_far(text, values)
            if size > WINDOW:  # it starts anywhere, maybe in the middle of a value
                shown = shown[max(map(len, shapes(values)), default=0) + 100:]
            _write(shown, self.target)
            self.size = size

    def _read(self):
        """(size of the raw log, its end). A character of which only some bytes are written is left for the next time."""
        if not self.raw.exists():
            return 0, ''
        with open(self.raw, 'rb') as f:
            size = f.seek(0, 2)
            f.seek(max(0, size - WINDOW))
            return size, codecs.getincrementaldecoder('utf8')('replace').decode(f.read(WINDOW))

    def _follow(self):
        pause = EVERY
        while not self.over.wait(pause):
            start = time.monotonic()
            self.show()
            pause = max(EVERY, 20 * (time.monotonic() - start))  # a slow server is left to the build

    def __enter__(self):
        with contextlib.suppress(Exception):
            self.thread.start()
        return self

    def __exit__(self, *error):
        """Waits for the version being written, or it could replace the final log."""
        self.over.set()
        if self.thread.is_alive():
            self.thread.join()
