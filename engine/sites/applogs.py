"""What the app of a site writes, readable on the dashboard while a page shows it.

A page that is open asks again and again (requests.py). Each request only says until when a log is wanted, in app-logs.json, where only
root writes. One process follows all of them, and ends with the last one:

    ask()       a log is wanted for HOLD more. MOST at the same time, for the whole server: one more takes the place of the oldest
    tend()      at each pass of `sites requests`: starts that process, or removes what one that was killed left behind
    follow()    that process (sites-requests@logs). It reads, writes one file per log, waits, and starts again
    shown()     the lines of one container, from what Docker gave. This is where nothing secret may pass

Nothing here takes the lock of a site or one of the places of AT_ONCE: a log can be read during a deployment. The files are in app-logs/,
in the folder that the dashboard reads. An app may write anything about its visitors, so no other user of the server can open them.
"""
import fcntl
import hashlib
import json
import os
import re
import time

from . import config as settings, envfiles, logs, previews, proxy
from .config import Preview
from .shell import CommandFailed, printable
from .store import State, alone, read_json, write_json, write_text

HOLD = 90_000           # ms that one request keeps a log. A page asks every 30 seconds
MOST = 5                # logs followed at the same time
EVERY, SHARE = 2, 10    # seconds between two looks, and how many times longer than a look the pause is: a tenth of one CPU
LONGEST = 30            # seconds of a pause, also when Docker does not answer: a file must not be over before the next look
RUN = 45 * 60           # seconds one process lasts: systemd stops its unit after an hour
LINES, LINE, SIZE = 500, 2000, 200_000  # of a file: its lines, the characters of a line, the bytes of all of them
TAIL = LINES            # messages read of each container
READ = 1024 * 1024      # bytes kept of each of its two outputs

STAMP = re.compile(rb'(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{9}Z) ')
PIECE = 16 * 1024       # Docker keeps a longer line in pieces of this size
ROTATED = 512 * 1024    # so many bytes in so few messages: Docker may have removed the beginning of this log
BREAK = re.compile('[\n\u2028\u2029]')
# What Unicode says shows nothing (Default_Ignorable_Code_Point), and what changes the order of the text: a line could look like another.
INVISIBLE = re.compile('[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u202a-\u202e\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0'
                       '\ufff0-\ufffb\U0001bca0-\U0001bca3\U0001d173-\U0001d17a\U000e0000-\U000e0fff]')


# Which logs are wanted.

def name_of(project, preview=None):
    """The name of a log here, and of its file. As for the build logs: a name of a site has no "_"."""
    return f'{project}__{preview}' if preview else project


def find(config, name):
    """The site or the preview of this name when it exists on this server and its log may be shown, else None."""
    project, _, key = name.partition('__')
    site = config.sites.get(project)
    if not site or 'logs' not in config.requests_allow:
        return None
    if not key:
        return site
    return Preview(config, site, key, '') if site.has_previews and key in previews.keys(site.shared) else None


def list_of(config):
    return config.state_folder / 'app-logs.json'


def guard(config):
    return alone(config.state_folder / 'app-logs.lock')


def follower(config):
    """The process that follows holds the lock of this file while it lives. The system frees it when it dies."""
    return config.state_folder / 'app-logs.follower'


def folder(config):
    return config.deploys_folder / 'app-logs'


def now_ms():
    return int(time.time() * 1000)


def wanted(config):
    """{name: until when}. A time too far away was written before the clock was put right."""
    now = now_ms()
    return {name: until for name, until in read_json(list_of(config), {}).items() if now < until <= now + HOLD and find(config, name)}


def ask(config, asked):
    """Each log of {name: who asks} is wanted for HOLD more. Returns why one of them is refused, or None."""
    no = None
    with guard(config):
        held = wanted(config)
        before = set(held)
        for name in asked:
            if not find(config, name):
                no = f'there is no {name} here, or this server does not allow "logs" (requests.allow in its config)'
                continue
            if name not in held and len(held) >= MOST:  # the page of that one was closed: an open page asks again and again
                del held[min(held, key=held.get)]
            held[name] = now_ms() + HOLD
        for name in held.keys() - before:
            print(f'the log of {name} is shown on the dashboard, asked by {asked[name] or "?"}', flush=True)
        if held:
            write_json(list_of(config), held)
    return no


def followed(config):
    try:
        with open(follower(config)) as f:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
            return False
    except BlockingIOError:
        return True
    except FileNotFoundError:
        return False


def tend(config, launch):
    """One look at a file while nobody reads a log. Also called when nothing is allowed any more."""
    if not list_of(config).exists():
        return
    with guard(config):  # the process that follows needs it to end: it cannot leave between the question and the answer
        if followed(config):
            return
        if not wanted(config):
            return clear(config)
    try:
        launch('logs')
    except CommandFailed as e:
        print(f'the logs that the dashboard asks for cannot be followed: {e}', flush=True)


def clear(config):
    """Removes every log, then what says that there may be some."""
    for f in folder(config).iterdir() if folder(config).is_dir() else ():
        f.unlink(missing_ok=True)
    list_of(config).unlink(missing_ok=True)


# Following them.

def follow(tools):
    """Until nobody wants a log any more. The files leave with this process. When it is killed, tend() removes them."""
    config, seen, end = tools.config, {}, time.monotonic() + RUN
    with open(follower(config), 'w', opener=lambda name, flags: os.open(name, flags, 0o600)) as f:
        with guard(config):  # or it could meet the look that followed() takes at it, and leave for nothing
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
        try:
            while time.monotonic() < end:
                start = time.monotonic()
                config = settings.load(config.file)  # "logs" may have left it, or a site
                now = wanted(config)
                if not now:
                    break
                look(config, tools.docker, now, seen)
                time.sleep(min(LONGEST, max(EVERY, SHARE * (time.monotonic() - start))))
        finally:
            with guard(config):
                again = wanted(config)  # asked at the last moment, or RUN is over: the next pass starts another process
                clear(config)
                if again:
                    write_json(list_of(config), again)
                fcntl.flock(f, fcntl.LOCK_UN)


def look(config, docker, now, seen):
    """Writes the file of each log. `seen` remembers what each one was made from: the same thing is not cleaned and written again."""
    here = folder(config)
    here.mkdir(mode=0o750, parents=True, exist_ok=True)
    os.chown(here, -1, config.requests_folder.stat().st_gid)  # the group of the dashboard: it writes in that folder
    here.chmod(0o750)
    for f in here.glob('*.json'):
        if f.stem not in now:
            f.unlink(missing_ok=True)
            seen.pop(f.stem, None)
    for name, until in now.items():
        mark, made = seen.get(name) or (None, {})
        site = find(config, name)
        if not site:  # a preview that left since `now` was read: the next look removes its file
            continue
        new, made = read(docker, site, mark, made)
        if new != mark or until != made.get('until'):
            made['until'] = until
            write_text(here / f'{name}.json', json.dumps(made, ensure_ascii=False), 0o644)
        seen[name] = new, made


def read(docker, site, mark=None, made=None):
    """(mark, what the file says) of one log. Nothing changed since `mark`: the same `made` comes back."""
    project, _, preview = site.name.partition('__')
    names, found, raw, problem = proxy.serving(site), {}, {}, None
    try:
        # Before its first start, a container with the name of a site is somebody else's.
        found = docker.look(names) if preview or State(site).get('trusted') else {}
        status = {name: status_of(found.get(name)) for name in names}
    except CommandFailed as e:
        status, problem = dict.fromkeys(names, 'unknown'), e
    for name in filter(found.get, names):
        try:
            raw[name] = docker.end_of_log(name, TAIL, READ)
        except CommandFailed as e:
            if 'no such container' in e.output.lower():  # a deployment has just replaced it
                status[name] = 'absent'
            else:
                problem = e
    values = values_of(site, found.values())  # read after the text: at least as new as it is
    message = sentence(problem, values) if problem else None
    facts = repr((status, message, sorted(values), [sizes for _, sizes, _ in raw.values()])).encode()
    new = hashlib.sha256(b'\n'.join([facts, *(output for outputs, *_ in raw.values() for output in outputs)])).hexdigest()
    if new == mark:
        return mark, made
    every = shapes(values)
    lines, cut = together([(copy_of(site, name), *shown(outputs, sizes, every, hole)) for name, (outputs, sizes, hole) in raw.items()])
    return new, {'version': 1, 'project': project, 'preview': preview or None, 'status': next(s for s in STATUS if s in status.values()), 'message': message,
                 'copies': [{'name': copy_of(site, name), 'status': status[name]} for name in names if copy_of(site, name)], 'cut': cut, 'lines': lines}


STATUS = ('running', 'restarting', 'stopped', 'unknown', 'absent')  # of several copies, the first one that is there speaks for the site


def status_of(found):
    state = found['State'] if found else {}
    return 'absent' if not found else 'restarting' if state.get('Restarting') else 'running' if state.get('Running') and not state.get('Paused') else 'stopped'


def copy_of(site, name):
    """What the page calls a copy: "a1" for copy-shop-a1. None for the one container a site has by default."""
    return name.rpartition('-')[2] if site.letter(name) else None


# From what Docker gives to what may be read. Everything below takes values and returns values.

def values_of(site, containers):
    """The values of the env files, and those that the containers were started with: during `sites env edit`, the files already say something
    else, or do not have the variable any more. The others come from the compose file or the image. One counts when its name is the one of a
    secret, or when it is long and not a path: a short one is "production" or a version."""
    out, names = envfiles.values(site), {name for path in site.env_files for name in envfiles.names(path)}
    for found in containers:
        for name, _, value in (one.partition('=') for one in found['Config'].get('Env') or ()):
            secret = previews.SECRET.search(name.upper()) or len(value) >= 16 and value[0] != '/'
            if value and (name in names or secret and not previews.PUBLIC.match(name)):
                out.add(value)
    return out


def plain(line):
    """One line that can only be read: no terminal code, no control, direction or invisible character."""
    return INVISIBLE.sub('', BREAK.sub(' ', printable(line.rstrip('\r'))))


def shapes(values):
    """What to look for in lines that went through plain(): a value goes through it too. No line break around it, or the last line would
    always look like the beginning of a value."""
    found = {'\n'.join(map(plain, shape.split('\n'))).strip('\n') for shape in logs.shapes(values)}
    return sorted(found - {''}, key=len, reverse=True)


def sentence(problem, values):
    """Docker says why at the end. When its last line is one of the app, it did not say."""
    if STAMP.match(problem.output.encode()):
        return 'docker logs stopped before its end'
    return plain(logs.sentence(problem, values))


def messages(raw):
    """([(time, message)], pieces) of one output of `docker logs --timestamps`. Docker writes the time again before each piece of a line longer
    than 16 KB: it could be in the middle of a value, so it is taken away. All of this in bytes: a character may be cut in two there."""
    out, pieces, last = [], 0, b''
    *whole, rest = raw.split(b'\n')
    for line in [*whole, rest] if rest else whole:
        parts = STAMP.split(line)  # ['', time, piece, time, piece...], or something else first when the beginning was cut
        at, text = None, [parts[0]]
        for time_of, piece in zip(parts[1::2], parts[2::2]):
            if at is None and not text[0]:
                at, text, pieces = time_of, [piece], pieces + 1
            elif at is not None and time_of == at:
                text.append(piece)
                pieces += 1
            elif at is not None and time_of > at:  # the app stopped without ending its line, then started again
                out.append((at, b''.join(text)))
                at, text, pieces = time_of, [piece], pieces + 1
            else:
                text += [time_of, b' ', piece]  # the app wrote it
        if at:
            out.append((at, b''.join(text)))
            last = piece
    if rest and out and last and len(last) % PIECE == 0:
        out.pop()  # the next piece of this line is not written yet: this one may end with the first half of a value
    return [(at.decode(), text.decode('utf8', 'replace')) for at, text in out], pieces


def shown(outputs, sizes, every, hole=False):
    """([(time, text)], were there more before?) of one container, without any value."""
    read = [messages(raw) for raw in outputs]
    cut = hole or sum(pieces for _, pieces in read) >= TAIL or sum(sizes) >= ROTATED
    lines = []
    for (found, _), (other, _), size in zip(read, read[::-1], sizes):
        # Docker cuts both outputs at the same moment. The second line of the other one came after it, so a line that is later still is
        # whole. Without this, an app that writes a lot on one output would never show the only error of the other one.
        whole = size <= READ and found and len(other) > 1 and found[0][0] > other[1][0]
        lines += hidden(found, every, cut, 0 if whole else 1)
    return lines, cut


def hidden(found, every, cut, half):
    """The messages of one output, as text, with stars instead of the values. A value may be on several lines: they are searched together.
    The last lines are left out while they may be the beginning of one. When the log is `cut`, so are the first `half` line, which may be the
    second half of one, and those that are the end of a value."""
    text = ''.join(f'{plain(message)}\n' for _, message in found)
    safe = logs.hide_so_far(text, every, lambda match: '***' + '\n***' * match[0].count('\n'))
    lines = [(at, line) for (at, _), line in zip(found, safe.split('\n')[:-1])]
    return lines[max(half, end_of_value(text, every, half)):] if cut else lines


def end_of_value(text, every, half):
    """How many of the first lines are the last lines of a value on several lines, of which the first ones were cut. After `half` too."""
    lines = 0
    for shape in every:
        for line_break in re.finditer('\n', shape):
            end = shape[line_break.end():]
            for start in (0, text.find('\n') + 1 if half else 0):
                if text.startswith(end, start):
                    lines = max(lines, text.count('\n', 0, start + len(end)) + 1)
    return lines


def together(parts):
    """(lines of the file, were there more before?) from [(copy, lines, cut)], in the order of time. As many lines are read of each copy as are
    kept of all: before the first one kept, a copy that writes a lot would look silent."""
    lines = sorted((at, copy or '', n, text) for copy, found, _ in parts for n, (at, text) in enumerate(found))
    out, size = [], 0
    for at, copy, _, text in reversed(lines[-LINES:]):
        text = text if len(text) <= LINE else f'{text[:LINE]} [{len(text) - LINE} more characters]'
        size += len(text.encode()) + len(at)
        if size > SIZE:
            break
        out.append({'at': at, 'copy': copy or None, 'text': text})
    return out[::-1], any(cut for _, _, cut in parts) or len(out) < len(lines)
