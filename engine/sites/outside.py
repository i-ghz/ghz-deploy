"""A folder of this server that the previews of a site may read, outside of its repo: `previews.contexts` in the config, empty by default.

A preview is code that nobody merged, so this file looks for a reason to say no: what the folder is, who else than root can change it, what is
in it. It only reads, and it is asked when the folder is allowed, at each build, and each minute while a preview reads it.
A reason never holds a path, as the dashboard shows it. `where` does: it is for the terminal of root.
"""
import collections
import contextlib
import os
import pathlib
import re
import shlex
import stat
from typing import NamedTuple

from .errors import UserError

# With those of the config and of Docker. Never one of them, a folder in one of them, or a folder that holds one.
NEVER = ('/boot', '/dev', '/etc', '/home', '/opt/cloudflared', '/opt/dashboard', '/opt/proxy', '/opt/sites', '/opt/tunnel', '/proc', '/root', '/run', '/sys', '/usr',
         '/var/backups', '/var/lib', '/var/log', '/var/run', '/var/spool')
GIT = {'HEAD', 'objects', 'refs'}  # a repo is known by what it holds: a bare one has any name
HISTORY = 'it holds a git repo, and its history may hold what was taken out since'
MOST = 20_000  # files and folders. It is read each minute
HEAD = 4096    # bytes read of each file, to know a key by its first words
ENV = re.compile(r'env|.*\.env(?:[\W_].*)?|\.env.*', re.I | re.S)  # also the copy an editor or a person leaves: runtime.env.save
KEY = re.compile(r'.*\.(?:pem|key|p12|pfx|jks|keystore|ppk|kdbx|gpg)(?:[\W_].*)?|id_(?:rsa|dsa|ecdsa|ed25519).*|'
                 r'\.(?:netrc|pgpass|npmrc|pypirc|htpasswd|git-credentials|ssh|aws|gnupg|docker|kube)', re.I | re.S)
# The whole name and its ends (credentials.yml.bak), not a name that starts with the word: an article can be called password-reset.json.
END = r'(?:\.[\w-]+)*[~-]?'
SECRET = re.compile(r'\.?(?:secrets?|credentials?|passwords?|passwd|htpasswd|vault-token)' + END, re.I)
BASE = re.compile(r'.*\.(?:sql|sqlite3?|db3?|dump|rdb)(?:-(?:wal|shm|journal))?' + END, re.I | re.S)
KEY_TEXT = re.compile(rb'\s*(?:-----BEGIN [A-Z0-9 ]*PRIVATE KEY|PuTTY-User-Key-File|Bag Attributes)|[^\0]*"private_key"\s*:\s*"-----BEGIN')


class Closed(UserError):
    """Previews may not read this folder. `fix` is what to type, when something can be."""

    def __init__(self, reason, where, fix=''):
        super().__init__(reason)
        self.where, self.fix = str(where), fix


class Found(NamedTuple):
    files: int
    size: int
    kinds: list   # [(end of the names, how many)], the most frequent first
    top: list     # the names right in it


def about(path):
    return os.lstat(path)


def within(path, folder):
    return pathlib.PurePath(path).is_relative_to(folder)


def loose(found):
    """True when another account than root can change what this folder holds, or take it away."""
    return found.st_uid != 0 or bool(found.st_mode & (stat.S_IWGRP | stat.S_IWOTH))


def wrong(name, found):
    """Why a folder that holds this stays closed, or None. `found` is what lstat says of it."""
    kind = stat.S_IFMT(found.st_mode)
    if kind == stat.S_IFDIR and name.lower().endswith('.git'):
        return HISTORY
    if ENV.fullmatch(name):
        return 'it holds an env file'
    if KEY.fullmatch(name):
        return 'it holds a key, or what is named like one'
    if SECRET.fullmatch(name):
        return 'it holds passwords, or what is named like them'
    if BASE.fullmatch(name):
        return 'it holds a database, or what is named like one'
    if kind == stat.S_IFSOCK:
        return 'it holds a socket'
    if kind not in (stat.S_IFDIR, stat.S_IFREG, stat.S_IFLNK):  # a link is not followed here, nor by Docker
        return 'it holds something that is not a file'
    return 'another account than root can change a folder in it' if kind == stat.S_IFDIR and loose(found) else None


def look(path, never=()):
    """What this folder holds. Closed when previews may not read it, and when this server cannot tell."""
    path = str(path)
    try:
        judge(path, never)
        return walk(path)
    except OSError as e:  # a disk that fails, a file that became a link
        raise Closed('it cannot be read whole', e.filename or path) from None


def judge(path, never):
    """Where it is, and who can change it."""
    if not path.startswith('/') or os.path.realpath(path) != path:
        raise Closed('it is not where its path says: a link leads elsewhere', path)
    for place in map(os.path.realpath, (*NEVER, *never)):
        if within(path, place) or within(place, path):
            raise Closed('it is a folder of the system, of Docker or of this engine, or it holds one', place)
    way = pathlib.PurePath(path)
    for part in (*reversed(way.parents), way):
        try:
            found = about(part)
        except FileNotFoundError:
            raise Closed('it does not exist', part) from None
        if not stat.S_ISDIR(found.st_mode):
            raise Closed('it is not a folder', part)
        if loose(found):
            raise Closed('another account than root can change it, or a folder above it', part, 'chown root:root {0} && chmod go-w {0}'.format(shlex.quote(str(part))))
    for place in mounted():
        if place != path and within(place, path):
            raise Closed('another disk or folder is mounted in it', place)


def walk(path):
    """All that is in it."""
    waiting, seen, files, size, kinds, top = [path], 0, 0, 0, collections.Counter(), []
    gone = contextlib.suppress(FileNotFoundError)  # it was just replaced: something may publish in it while this reads
    while waiting:
        here, repo = waiting.pop(), set(GIT)
        with gone, os.scandir(here) as entries:
            for entry in entries:
                seen += 1
                if seen > MOST:
                    raise Closed(f'it holds more than {MOST:,} files', path)
                with gone:
                    found = about(entry.path)
                    file, folder = stat.S_ISREG(found.st_mode), stat.S_ISDIR(found.st_mode)
                    why = wrong(entry.name, found) or ('it holds a key' if file and KEY_TEXT.match(head(entry.path)) else None)
                    if why:
                        raise Closed(why, entry.path, fix(why, path, entry.path))
                    if folder:
                        waiting.append(entry.path)
                    if file:
                        files, size = files + 1, size + found.st_size
                        kinds[pathlib.PurePath(entry.name).suffix.lower() or 'without an end'] += 1
                    if here == path:
                        top.append(entry.name + '/' * folder)
                    repo.discard(entry.name)
                    if not repo:
                        raise Closed(HISTORY, here)
    return Found(files, size, kinds.most_common(5), sorted(top))


def fix(why, path, where):
    if 'git repo' in why and where == f'{path}/.git':  # git goes on working there: a file says where the rest is
        return f'git -C {shlex.quote(path)} init --separate-git-dir <a new folder that no site reads>'
    return 'chown -R root:root {0} && chmod -R go-w {0}'.format(shlex.quote(where)) if 'account' in why else ''


def head(path):
    file = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        return os.read(file, HEAD)
    finally:
        os.close(file)


def mounted():
    """Where something is mounted on this server. A system that does not say has nothing."""
    try:
        with open('/proc/self/mountinfo', encoding='utf8', errors='surrogateescape') as f:
            return [re.sub(r'\\([0-7]{3})', lambda code: chr(int(code[1], 8)), line.split(' ')[4]) for line in f]
    except OSError:
        return []


class Allowed:
    """The folders that the previews of one site may read. A folder is in it when its owner allowed this very path, and nothing is said of what
    it holds before look(). Made again for each build and each minute."""

    def __init__(self, paths=(), never=()):
        self.paths, self.never, self.seen = frozenset(paths), never, {}

    def __contains__(self, path):
        return path in self.paths

    def look(self, path):
        if path not in self.paths:
            raise Closed('it is not allowed', path)
        if path not in self.seen:
            self.seen[path] = look(path, self.never)
        return self.seen[path]
