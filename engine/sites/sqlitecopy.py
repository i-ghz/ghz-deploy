"""Copies one SQLite base that an app may be writing in. A program of its own, that backup.py starts for each base:

    python3 -I sqlitecopy.py <open folder of the base> <its name> <user> <group> <the copy> <most bytes> <seconds>

SQLite opens by itself the files that stand next to a base (-wal, -shm, -journal), makes them when they are missing, and follows links. In the
folder of an app that someone took over, root would then write wherever a link leads. So this process shuts itself in the folder of the base
(chroot) and becomes the owner of the base before it opens it: it can do what the app can, and what it leaves there belongs to the app.

The base is opened to be read, never to be written: the last program that closes a base writes in it what the -wal held, and one that finds the
-journal of an app that died puts the base back. Both are for the app to do. So a base with such a -journal does not open here, and backup.py copies
the two files as they are.

Nothing here asks SQLite a question about the base (a PRAGMA, a SELECT): it would read the schema first, which an app can make so long that it takes all
the memory. The copy only reads pages.

The copy is opened before that, in a folder that only root can enter. SQLite then writes in it without asking for its path again: it has no journal,
and is not synced here.

The copy is what the base was at one moment. An app that uses the WAL mode never waits. In the other modes nobody writes while the base is read, so a
large one is read a little at a time, and from its beginning again each time the app wrote in it. When that never ends, it is read in one go.
"""
import contextlib
import os
import resource
import signal
import sqlite3
import stat
import sys
from urllib.parse import quote

SMALL = 64 * 1024 ** 2  # read in one go: it takes less than a second
PAGES, PAUSE = 2000, 0.01
RESTARTS = 5
ONE_GO = 60             # seconds an app may wait to write, at the very most. Then the system ends this process, which frees the base


class Again(Exception):
    """The app writes faster than its base is read."""


def confine(folder, uid, gid):
    """Nothing outside of this folder exists any more, and root is gone. Returns the path the folder has from now on."""
    os.fchdir(folder)
    if os.geteuid():  # the tests: only root can do this
        return os.getcwd()
    os.chroot('.')
    os.setgroups([])
    os.setgid(gid)
    os.setuid(uid)
    return '/'


def limits(most, seconds):
    """A pipe with the name of a -journal, a base that stays locked: nothing here waits for ever. Nor writes more than the base can hold."""
    signal.alarm(seconds)
    resource.setrlimit(resource.RLIMIT_FSIZE, (most, most))


def header(base):
    """(does it use the WAL mode, its size)."""
    for side in ('-wal', '-shm', '-journal'):  # SQLite opens them by their name, and opening a device is enough to act on it
        with contextlib.suppress(FileNotFoundError):
            if not stat.S_ISREG(os.lstat(base + side).st_mode):
                raise OSError(f'its {side} is not a file')
    file = os.open(base, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    try:
        return os.pread(file, 2, 18) == b'\2\2', os.fstat(file).st_size
    finally:
        os.close(file)


def private(path):
    copy = sqlite3.connect(path, isolation_level=None)
    for setting in ('journal_mode=off', 'synchronous=off', 'locking_mode=exclusive'):
        copy.execute(f'pragma {setting}')
    return copy


def patiently():
    """Watches a copy made a little at a time, and gives up when it starts again too often."""
    left, again = None, 0

    def watch(status, remaining, total):
        nonlocal left, again
        again += left is not None and remaining > left
        left = remaining
        if again > RESTARTS:
            raise Again
    return watch


def main(folder, name, uid, gid, path, most, seconds):
    limits(int(most), int(seconds))
    copy, second = private(path), private(f'{path}.2')
    file = os.path.join(confine(int(folder), int(uid), int(gid)), name)
    os.close(int(folder))
    wal, size = header(file)
    base = sqlite3.connect(f'file:{quote(os.fsencode(file))}?mode=ro', uri=True, isolation_level=None)
    used = 1
    if wal or size <= SMALL:
        base.backup(copy, sleep=0.05)
    else:
        try:
            base.backup(copy, pages=PAGES, sleep=PAUSE, progress=patiently())
        except Again:
            signal.alarm(ONE_GO)
            base.backup(second, sleep=0.05)
            used = 2
    base.close()
    second.close()
    copy.close()
    print(used)


if __name__ == '__main__':
    try:
        main(*sys.argv[1:])
    except (sqlite3.Error, OSError, ValueError) as e:
        sys.exit(f'{type(e).__name__}: {e}')
