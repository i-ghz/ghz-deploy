"""`sites backup`: one encrypted file with what this server would lose. restore.py puts it back.

    about.json          when, which server, its sites and their volumes
    etc/                /etc/sites: the config, the keys that read GitHub, after-backup
    sites/<site>/       its folder: compose.yml, env files, data
    state/<site>/       its history and its state
    routes/             the route files of the proxy
    volumes/<name>/     what the sites write
    also/<n>/           what `backups.also` lists
    end.json            what could not be copied well

It is a tar, encrypted by gpg for a public key while it is written: nothing of it is in clear on the disk, but the copy of a SQLite base, for a moment,
in a folder of root. It is not compressed, so what comes out is never larger than the file.

The files of a site are read by root and written by the site, that someone may have taken over. So nothing is opened by its path: each folder is
opened from the one above, links are kept as links, and only a plain file is read, the one that was listed. No site is stopped, and no lock is taken: a
deployment never waits for a backup.
"""
import contextlib
import errno
import fcntl
import io
import json
import os
import pathlib
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
from types import SimpleNamespace
from typing import NamedTuple, Optional

from . import deploy, envfiles, events, logs, releases, status
from .config import NO_FILES
from .errors import StepFailed, UserError
from .shell import CommandFailed, printable, run
from .store import read_json, write_json, write_text

VERSION = 1
FILE = re.compile(r'sites-(\d{8}T\d{6})\.tar\.gpg')
WORK = '.work-'               # the folder of a backup or a restore that runs. One that stayed was cut: the next one removes it
CHUNK = 1024 ** 2
EVERY = 64 * CHUNK            # written between two looks at the room left
ROOM = deploy.ROOM            # stays free on the disk: a deployment needs it to start
LEAST = ROOM - 1024 ** 3      # and what stops a backup that is being written
MOST_FILES = 10_000_000
DEEPEST, LONGEST = 64, 2000   # folders in one another, and bytes in a path
MOST_NAMES = 2_000_000        # in one folder: they are remembered while it is read
BASES = 1000                  # SQLite bases copied one by one, for each root. An app could make a million of them
LOST = 600                    # seconds spent for nothing on the bases of one root: an app could keep each of them locked until the end of the night
TRIES = 3                     # for a file that changes while it is read
OLD = 48 * 3600_000           # a backup is made every night: two are missing
ENDS_SOON = 30 * 86400_000
SENDING = 6 * 3600            # seconds that after-backup may take
COPIER = pathlib.Path(__file__).with_name('sqlitecopy.py')

SQLITE = b'SQLite format 3\0'
SIDES = ('-wal', '-shm', '-journal')  # what SQLite keeps next to a base
SERVERS = {'PG_VERSION': 'Postgres', 'ibdata1': 'MySQL or MariaDB', 'WiredTiger': 'MongoDB'}  # a file that each of them has in its folder

FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
READ = os.O_RDONLY | os.O_NONBLOCK | os.O_NOCTTY | os.O_CLOEXEC  # a pipe would wait for someone to write in it
O_PATH, OPEN_FILES = getattr(os, 'O_PATH', None), '/proc/self/fd'  # Linux
GONE = (errno.ENOENT, errno.ELOOP, errno.ENOTDIR, errno.ENXIO, errno.ESTALE)  # it is not what was listed any more


class Busy(UserError):
    """Another backup, or a restore, is running."""


class NoRoom(StepFailed):
    """The disk would be full."""


class Closed(Exception):
    """gpg stopped reading: what it wrote says why."""


class Root(NamedTuple):
    """One folder of the archive, and where it comes from."""
    name: str
    path: pathlib.Path
    leave: tuple = ()          # names left out, directly in it
    only: Optional[tuple] = None  # names taken, directly in it. Those that do not exist are not missed
    maybe: bool = False        # it may not exist yet


class Said:
    """Sentences about files. An app chooses the names of its files, and could make millions: the first ones are enough."""
    MOST = 20

    def __init__(self, lines=()):
        self.lines, self.more = list(lines), 0

    def add(self, line):
        if len(self.lines) < self.MOST:
            self.lines.append(line)
        else:
            self.more += 1

    def all(self):
        return [*self.lines, *([f'and {self.more} more'] if self.more else [])]


def shown(path):
    """The path of a stranger in one line."""
    return re.sub(r'\s', ' ', printable(path))[:300]


def size(count):
    for unit, name in ((1024 ** 3, 'GB'), (1024 ** 2, 'MB'), (1024, 'KB')):
        if count >= unit:
            return f'{count / unit:.1f} {name}'
    return f'{count} bytes'


# What goes in.

def content(config, docker):
    """(about.json, the roots of the archive, what a person should look at)."""
    out = [Root('etc', config.folder.resolve(), leave=('gnupg',))]  # GitHub's signing key: install.sh puts it back
    look, volumes, sites = [], {}, {}
    without = set(config.backups['without'])
    for site in config.sites.values():
        out += [Root(f'sites/{site.name}', site.folder.resolve()), Root(f'state/{site.name}', site.state, only=('state.json', 'history.json'), maybe=True)]
        try:
            named, outside, unnamed = docker.volumes(site)
            found = {name: docker.volume(name) for name in named if name not in without}
        except CommandFailed as e:  # without them the backup would lack what matters most, and take the place of a good one
            raise StepFailed(f'the volumes of {site.name} cannot be read: {logs.sentence(e, envfiles.values(site))}') from None
        sites[site.name] = {'settings': config.data['sites'][site.name], 'volumes': {}}
        for name, about in found.items():
            if not about:
                continue  # never started
            if about.get('Driver') != 'local' or (about.get('Options') or {}).get('device'):
                look.append(f'{site.name}: the volume {name} keeps its files somewhere else than Docker does, so it is not in the backup')
                continue
            volumes[name] = Root(f'volumes/{name}', pathlib.Path(about['Mountpoint']))
            sites[site.name]['volumes'][name] = named[name]
        listed = [pathlib.PurePath(path) for path in (*without, *config.backups['also']) if path.startswith('/')]
        look += [f'{site.name} writes in {shown(path)}, which is not in the backup: add it to backups.also in {config.file}, or to backups.without'
                 for path in outside if holds_files(path) and not any(pathlib.PurePath(path).is_relative_to(known) for known in listed)]
        look += [f'{site.name} keeps {shown(path)} in a volume without a name, which is not in the backup: give it one in {site.folder / "compose.yml"}'
                 for path in unnamed]
    out += [Root('routes', config.routes_folder.resolve()), *volumes.values()]
    out += [Root(f'also/{n}', pathlib.Path(path)) for n, path in enumerate(config.backups['also'])]
    about = {'version': VERSION, 'at': int(time.time() * 1000), 'server': config.server_name, 'app': config.app.id if config.app else '',
             'previews': config.previews_domain, 'folder': str(config.sites_folder), 'sites': sites, 'also': config.backups['also']}
    return about, out, look


def holds_files(path):
    """Not the socket of Docker, nor what the system shows as files."""
    parts = pathlib.PurePath(path).parts
    return len(parts) > 1 and parts[1] not in NO_FILES and parts[1:3] != ('var', 'run')


def left_out(config, look):
    """What no walk enters: the backups themselves, and the paths of `backups.without`. As (disk, number), so another path to it changes nothing.
    Never through a link: an app may write in a folder on the way, and its link would leave out in silence whatever it leads to."""
    about = os.stat(config.backups_folder)
    out = {(about.st_dev, about.st_ino)}
    for path in (w for w in config.backups['without'] if w.startswith('/')):
        here = os.open('/', FOLDER)
        try:
            *folders, last = pathlib.PurePath(path).parts[1:]
            for name in folders:
                before, here = here, os.open(name, FOLDER, dir_fd=here)
                os.close(before)
            about = os.stat(last, dir_fd=here, follow_symlinks=False)
            link = stat.S_ISLNK(about.st_mode)
            out.add((about.st_dev, about.st_ino))
        except OSError:  # not there, or a link on the way
            link = os.path.exists(path)
        finally:
            os.close(here)
        if link:
            look.append(f'{path} of backups.without is a link, or goes through one: what it leads to is not left out. Name the real path')
    return out


# Reading the files of a stranger.

def opened(folder, name, listed):
    """The file of this name, open, if it is the plain file that was listed. Else None. With O_PATH, what the name leads to is looked at before it is
    really opened: opening a device is enough to act on it, and a container can put one in place of a file."""
    first = os.open(name, (READ if O_PATH is None else O_PATH | os.O_CLOEXEC) | os.O_NOFOLLOW, dir_fd=folder)
    keep = False
    try:
        about = os.fstat(first)
        if not stat.S_ISREG(about.st_mode) or (about.st_dev, about.st_ino) != (listed.st_dev, listed.st_ino):
            return None
        keep = O_PATH is None
        return first if keep else os.open(f'{OPEN_FILES}/{first}', READ)
    finally:
        if not keep:
            os.close(first)


def steady(before, after):
    return (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns)


class Exactly:
    """A file, for the number of bytes that its header promised: a file that became shorter ends with zeros, or everything after it in the
    archive would be read at the wrong place."""

    def __init__(self, file):
        self.file, self.short = file, False

    def read(self, count):
        data = self.file.read(count)
        if len(data) < count:
            self.short = True
            data += bytes(count - len(data))
        return data


def copied_base(folder, name, about, copy, watch):
    """The path of a whole copy of a SQLite base, made by sqlitecopy.py. StepFailed says why there is none."""
    limit = 60 + about.st_size // 5_000_000
    wal = 0
    with contextlib.suppress(OSError):  # there is none, or this name would be too long
        wal = os.stat(f'{name}-wal', dir_fd=folder, follow_symlinks=False).st_blocks * 512  # what it takes, not the size it says
    most = (about.st_size + wal) * 9 // 8 + CHUNK  # a -wal of a few bytes can say that its base has 4 billion pages
    watch(most)
    command = [sys.executable, '-I', str(COPIER), str(folder), name, str(about.st_uid), str(about.st_gid), str(copy), str(most), str(limit)]
    end = time.monotonic() + limit + 90  # it stops by itself before that, unless someone stopped it: it belongs to the user of the app
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, pass_fds=[folder], cwd='/', umask=0o077)
    try:
        while True:
            try:
                out, said = process.communicate(timeout=2)
                break
            except subprocess.TimeoutExpired:
                watch()
                if time.monotonic() > end:
                    raise StepFailed('it takes too long') from None
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()
    if process.returncode < 0:
        raise StepFailed('an app keeps it locked, or it takes too long')
    if process.returncode:
        raise StepFailed(shown(said.decode('utf8', 'replace').strip().splitlines()[-1] if said.strip() else 'no reason was given')[:200])
    return copy if out.strip() == b'1' else copy.with_name(f'{copy.name}.2')


class Archive:
    """The tar being written. Without `out`, nothing is read and nothing is written: it only says how large it would be."""

    def __init__(self, skip, out=None, work=None, watch=None, look=()):
        self.skip, self.work, self.watch = skip, work, watch
        self.tar = tarfile.open(fileobj=out, mode='w', format=tarfile.PAX_FORMAT, encoding='utf8', errors='surrogateescape', copybufsize=CHUNK) if out else None
        self.files, self.entries, self.bases, self.lost, self.weights, self.counts = 0, 0, {}, {}, {}, {}
        self.look, self.changed, self.servers = Said(look), Said(), set()
        self.root = None

    # One thing at a time.

    def put(self, path, about, kind, data=None, count=0, link=''):
        self.entries += 1
        self.counts[self.root] = self.counts.get(self.root, 0) + 1
        self.files += kind == tarfile.REGTYPE
        if self.entries > MOST_FILES:
            raise StepFailed(f'there are more than {MOST_FILES} files, most of them in {max(self.counts, key=self.counts.get)}')
        if not self.tar:
            self.weights[self.root] = self.weights.get(self.root, 0) + 1024 + (count + 511) // 512 * 512
            return
        info = tarfile.TarInfo(path)
        info.type, info.size, info.linkname = kind, count, link
        info.mode, info.uid, info.gid, info.mtime = stat.S_IMODE(about.st_mode), about.st_uid, about.st_gid, min(max(0, int(about.st_mtime)), 1 << 33)
        self.tar.addfile(info, data)
        self.tar.members.clear()  # it remembers every file otherwise

    def text(self, name, value):
        data = (json.dumps(value, indent=2, ensure_ascii=False) + '\n').encode('utf8', 'replace')
        self.put(name, SimpleNamespace(st_mode=0o600, st_uid=0, st_gid=0, st_mtime=time.time()), tarfile.REGTYPE, io.BytesIO(data), len(data))

    # Folders.

    def add(self, root):
        self.root = root.name
        try:
            about = os.lstat(root.path)
        except FileNotFoundError:
            if root.maybe:
                return
            raise StepFailed(f'{root.path} does not exist: is its disk there? A backup without it would take the place of a good one') from None
        if (about.st_dev, about.st_ino) in self.skip:
            return
        if not stat.S_ISDIR(about.st_mode) and not stat.S_ISREG(about.st_mode):
            raise StepFailed(f'{root.path} is neither a file nor a folder. If it is a link, name what it leads to')
        alone = stat.S_ISREG(about.st_mode)
        try:
            here = os.open(root.path.parent if alone else root.path, FOLDER & ~os.O_NOFOLLOW if alone else FOLDER)
            try:
                if alone:
                    return self.entry(here, root.path.name, root.name, 1)
                self.put(root.name, os.fstat(here), tarfile.DIRTYPE)
                if root.only is None:
                    return self.inside(here, root.name, 1, root.leave)
                for name in root.only:
                    with contextlib.suppress(FileNotFoundError):
                        os.stat(name, dir_fd=here, follow_symlinks=False)
                        self.entry(here, name, f'{root.name}/{name}', 1, set())
            finally:
                os.close(here)
        except OSError as e:
            raise StepFailed(f'{root.path} cannot be read: {e.strerror}') from None

    def inside(self, here, path, depth, leave=()):
        done = set(leave)
        with os.scandir(here) as entries:
            for entry in entries:
                base = next((entry.name[:-len(side)] for side in SIDES if entry.name.endswith(side)), None)
                if base and base not in done and exists(here, base):
                    self.once(here, base, path, depth, done)  # first: it says what becomes of the files next to it
                self.once(here, entry.name, path, depth, done)

    def once(self, here, name, path, depth, done):
        """Never the same name twice in a folder: the system lists again one that is replaced meanwhile, and `sites restore` refuses such an archive."""
        if name in done:
            return
        if len(done) >= MOST_NAMES:
            raise StepFailed(f'there are more than {MOST_NAMES} files in one folder, {shown(path)}')
        done.add(name)
        self.entry(here, name, f'{path}/{name}', depth, done)

    def entry(self, here, name, path, depth, done=None):
        """`done`: the names of this folder that are dealt with. None for a file that stands alone in backups.also."""
        try:
            about = os.stat(name, dir_fd=here, follow_symlinks=False)
            if (about.st_dev, about.st_ino) in self.skip:
                return
            if depth > DEEPEST or len(os.fsencode(path)) > LONGEST:
                return self.look.add(f'{shown(path)[:100]}... is too deep, or its path too long: it is not in the backup')
            if stat.S_ISDIR(about.st_mode):
                folder = os.open(name, FOLDER, dir_fd=here)
                try:
                    self.put(path, os.fstat(folder), tarfile.DIRTYPE)
                    self.inside(folder, path, depth + 1)
                finally:
                    os.close(folder)
            elif stat.S_ISLNK(about.st_mode):
                self.put(path, about, tarfile.SYMTYPE, link=os.readlink(name, dir_fd=here))
            elif stat.S_ISREG(about.st_mode):
                self.file(here, name, path, about, depth, done)
            # A pipe, a socket or a device holds nothing to copy.
        except OSError as e:
            if e.errno == errno.EAGAIN:  # a lease (fcntl): the system lets nobody else open the file for a while
                return self.look.add(f'{shown(path)}: its app keeps everyone else from opening it, so it is not in the backup')
            if e.errno not in GONE:
                raise StepFailed(f'{shown(path)} cannot be read: {e.strerror}') from None
            self.changed.add(f'{shown(path)} disappeared while it was read')

    # Files.

    def file(self, here, name, path, about, depth, done):
        if name in SERVERS and self.tar and self.root not in self.servers:
            self.servers.add(self.root)
            self.look.add(f'{self.root} holds the files of a database server ({SERVERS[name]}). A copy made while it runs may not open: add a dump. '
                          'How: engine/README.md, "Backups"')
        if not self.tar:
            return self.put(path, about, tarfile.REGTYPE, count=about.st_size)
        for left in reversed(range(TRIES)):
            file = opened(here, name, about)
            if file is None:  # replaced since it was listed, as an app does to write a file in one move
                about = os.stat(name, dir_fd=here, follow_symlinks=False)
                if not stat.S_ISREG(about.st_mode):
                    break
                continue
            with os.fdopen(file, 'rb') as data:
                if os.pread(file, len(SQLITE), 0) == SQLITE:
                    return self.base(data, here, name, path, depth, done)
                if self.plain(data, path, last=not left):
                    return None
        self.changed.add(f'{shown(path)} was replaced each time it was read: it is not in the backup')

    def plain(self, data, path, last=True):
        """False when the file changed while it was read, and can be tried again."""
        about = os.fstat(data.fileno())
        if about.st_size <= CHUNK:
            held = os.pread(data.fileno(), CHUNK + 1, 0)
            whole = steady(about, os.fstat(data.fileno())) and len(held) == about.st_size
            if not whole and not last:
                return False
            self.put(path, about, tarfile.REGTYPE, io.BytesIO(held), len(held))
        else:
            reader = Exactly(data)
            self.put(path, about, tarfile.REGTYPE, reader, about.st_size)
            whole = steady(about, os.fstat(data.fileno())) and not reader.short
        if not whole:
            self.changed.add(f'{shown(path)} changed while it was read')
        return True

    def base(self, data, here, name, path, depth, done):
        """A SQLite base, whole even when an app writes in it."""
        about, start = os.fstat(data.fileno()), time.monotonic()
        self.bases[self.root] = self.bases.get(self.root, 0) + 1
        beside = done if done is not None else set()
        beside.add(f'{name}-shm')  # SQLite makes it again
        try:
            if self.bases[self.root] > BASES:
                raise StepFailed(f'there are more than {BASES} bases')
            if self.lost.get(self.root, 0) > LOST:
                raise StepFailed('the ones before took too long')
            copy = copied_base(here, name, about, self.work / 'base', self.watch)
            with open(copy, 'rb') as whole:
                self.put(path, about, tarfile.REGTYPE, whole, os.fstat(whole.fileno()).st_size)
            beside.update(name + side for side in SIDES)  # what they hold is in the copy. Next to it, they would only spoil it
        except NoRoom:
            raise
        except StepFailed as e:
            self.lost[self.root] = self.lost.get(self.root, 0) + time.monotonic() - start
            self.look.add(f'{shown(path)}: this SQLite base could not be copied as one ({e}). Its files were copied as they are, and may not open'
                          + ('' if done is not None else '. What SQLite keeps next to it is not in the backup: in backups.also, name its folder'))
            self.plain(data, path)
            for side in ('-wal', '-journal') if done is not None else ():
                if exists(here, name + side):
                    self.once(here, name + side, path.rpartition('/')[0], depth, done)
        finally:
            for left in self.work.glob('base*'):
                left.unlink()


def exists(here, name):
    try:
        os.stat(name, dir_fd=here, follow_symlinks=False)
        return True
    except OSError:
        return False


# The key.

def encrypting(key, home, out):
    """The recipient is read in a file, so no keyring is involved: the one of root, or the one that says which merges are GitHub's."""
    return ['gpg', '--homedir', str(home), '--batch', '-q', '--no-options', '--trust-model', 'always', '--compress-algo', 'none',
            '--recipient-file', str(key), '-o', str(out), '--encrypt']


def about_key(file):
    """(its mark, its name, the time it ends or None) for a public key that can encrypt. UserError says what is wrong with any other."""
    how = 'On your computer: gpg --armor --export NAME'
    with tempfile.TemporaryDirectory(prefix='sites-key-') as home:
        try:
            lines = [line.split(':') for line in run(['gpg', '--homedir', home, '--batch', '-q', '--no-options', '--with-colons', '--show-keys', str(file)]).splitlines()]
        except CommandFailed as e:
            if 'is not installed' in e.output:
                raise
            raise UserError(f'there is no public key in that. {how}') from None
        if any(line[0] in ('sec', 'ssb') for line in lines):
            raise UserError(f'that is a private key: it must never be on this server, or whoever takes the server reads every backup. Give the public one. {how}')
        keys = [line for line in lines if line[0] == 'pub']
        if len(keys) != 1:
            raise UserError(f'there must be one public key in that, and there are {len(keys)}. {how}')
        mark = next(line[9] for line in lines if line[0] == 'fpr')
        name = next((printable(line[9]) for line in lines if line[0] == 'uid'), '') or 'no name'
        if keys[0][1] == 'e':
            raise UserError(f'the key {name} has ended: no backup can be made with it. Make a new one: engine/README.md, "Backups"')
        try:
            run(encrypting(file, home, f'{home}/trial'), stdin='trial', timeout=30)
        except CommandFailed as e:
            raise UserError(f'gpg cannot encrypt for the key {name}: {" ".join(e.output.split())[:200]}. Make a new one: engine/README.md, "Backups"') from None
    ends = [int(line[6]) for line in lines if line[0] == 'pub' and line[6].isdigit()]
    parts = [line[6] for line in lines if line[0] == 'sub' and 'e' in line[11] and line[1] not in ('e', 'r')]
    if parts and all(part.isdigit() for part in parts):
        ends.append(max(map(int, parts)))
    return mark, name, min(ends) * 1000 if ends else None


def set_key(config, text):
    """Keeps the public key that the next backups are made for. Returns what about_key() says of it, and of the one before or None."""
    if 'PRIVATE KEY' in text:
        raise UserError('that is a private key: it must never be on this server, or whoever takes the server reads every backup. '
                        'Give the public one. On your computer: gpg --armor --export NAME')
    aside = config.backup_key.with_name('backup-key.new')
    write_text(aside, text)
    try:
        new = about_key(aside)
        try:
            old = about_key(config.backup_key) if config.backup_key.exists() else None
        except UserError:
            old = None
        os.replace(aside, config.backup_key)
    finally:
        aside.unlink(missing_ok=True)
    return new, old


# One backup.

@contextlib.contextmanager
def one_at_a_time(config):
    """For a backup or a restore. What a cut left in the folder of the backups goes away: it may be in clear."""
    config.state_folder.mkdir(mode=0o755, parents=True, exist_ok=True)
    with open(config.state_folder / 'backup.lock', 'w', opener=lambda name, flags: os.open(name, flags, 0o600)) as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Busy('a backup or a restore is already running') from None
        config.backups_folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        about = os.lstat(config.backups_folder)
        if about.st_uid != os.geteuid() or about.st_mode & 0o022 or not stat.S_ISDIR(about.st_mode):
            raise UserError(f'{config.backups_folder} must be a folder that belongs to root, where nobody else writes: chown root:root and chmod 700')
        for left in config.backups_folder.glob(f'{WORK}*'):
            shutil.rmtree(left)
        yield


def need_room(folder, least, why='The disk of the backups is almost full'):
    free = shutil.disk_usage(folder).free
    if free < least:
        raise NoRoom(f'{why}: {size(free)} free where {folder} is, and {size(least)} are needed')


class Pipe:
    """The way into gpg, as the file that tarfile writes in. The room left on the disk is looked at on the way."""

    def __init__(self, out, watch):
        self.out, self.watch, self.bytes, self.next = out, watch, 0, 0

    def tell(self):
        return self.bytes

    def write(self, data):
        if self.bytes >= self.next:
            self.watch()
            self.next = self.bytes + EVERY
        try:
            self.out.write(data)
        except BrokenPipeError:
            raise Closed from None
        self.bytes += len(data)
        return len(data)


@contextlib.contextmanager
def encrypted(key, work, out, watch):
    """The file to write the archive in. What goes in it comes out encrypted, in `out`."""
    with open(work / 'gpg.log', 'w+b') as said:
        process = subprocess.Popen(encrypting(key, work, out), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=said, cwd='/', umask=0o077, bufsize=CHUNK)
        try:
            with contextlib.suppress(Closed, BrokenPipeError):
                yield Pipe(process.stdin, watch)
                process.stdin.close()
            process.wait()
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            with contextlib.suppress(OSError):
                process.stdin.close()
        said.seek(0)
        why = ' '.join(said.read(5000).decode('utf8', 'replace').split())
    if process.returncode:
        raise StepFailed(f'gpg did not go to the end: {printable(why)[-300:] or "no reason was given"}')


def existing(config):
    """The backups that are here, the last one first. Only a whole one has this name."""
    folder = config.backups_folder
    return sorted((f for f in folder.iterdir() if FILE.fullmatch(f.name) and f.is_file() and not f.is_symlink()), reverse=True) if folder.is_dir() else []


def prune(config, new=None):
    """Keeps the last ones. The last good one stays whatever the clock says, now or that day: `new`, or the one that backup.json names."""
    found, last = existing(config), new or pathlib.Path((read_json(config.backup_file, {}).get('last') or {}).get('file', ''))
    others = [f for f in found if f != last]
    for f in others[config.backups['keep'] - (last in found):]:
        f.unlink()


def make(config, docker):
    """One backup, from the first file to its final name. Returns what backup.json says of it. The ones before stay as they are until it is whole."""
    if not config.backup_key.exists():
        raise UserError('no key yet: a backup is encrypted for a key that you make on your own computer. How: engine/README.md, "Backups"')
    with one_at_a_time(config):
        about_key(config.backup_key)
        prune(config)  # `keep` was lowered to make room
        about, roots, look = content(config, docker)
        folder, skip = config.backups_folder, left_out(config, look)
        weight = Archive(skip)
        for root in roots:
            weight.add(root)
        total = sum(weight.weights.values())
        largest = max(weight.weights, key=weight.weights.get)
        need_room(folder, total + ROOM, f'This backup would take {size(total)}, {size(weight.weights[largest])} of it for {largest}. {len(existing(config))} are kept. To make room: backups.keep and backups.without in {config.file}')

        def watch(more=0):
            need_room(folder, LEAST + more)
        with tempfile.TemporaryDirectory(prefix=WORK, dir=folder) as work:
            work = pathlib.Path(work)
            with encrypted(config.backup_key, work, work / 'archive', watch) as out:
                archive = Archive(skip, out, work, watch, look)
                archive.text('about.json', about)
                for root in roots:
                    archive.add(root)
                archive.text('end.json', {'files': archive.files, 'look': archive.look.all(), 'changed': archive.changed.all()})
                archive.tar.close()
            name, at = releases.new_id({FILE.fullmatch(f.name)[1] for f in existing(config)})
            file = folder / f'sites-{name}.tar.gpg'
            with open(work / 'archive', 'rb') as whole:  # on the disk before it has a name: a power cut never leaves half of one
                os.fsync(whole.fileno())
                count = os.fstat(whole.fileno()).st_size
            os.replace(work / 'archive', file)
        prune(config, file)
    return {'file': str(file), 'at': at, 'bytes': count, 'files': archive.files, 'look': archive.look.all(), 'changed': archive.changed.all()}


# Sending it elsewhere.

def unsafe(file):
    """Why root must not run this file, or None. Whoever can change it, or its folder, would be root."""
    for f in (file, file.parent):
        about = os.lstat(f)
        if not (stat.S_ISREG if f == file else stat.S_ISDIR)(about.st_mode):
            return f'{f} is not a {"file" if f == file else "folder"}, or it is a link'
        if about.st_uid != os.geteuid():
            return f'{f} does not belong to root'
        if about.st_mode & 0o022:
            return f'others than root can change {f}'
    return None if os.access(file, os.X_OK) else f'{file} cannot be run: chmod 700 {file}'


def send(config, file):
    """Runs /etc/sites/after-backup with the path of the backup. True when it did, None when there is none. What it writes goes where the output of
    this command goes, the journal or the terminal, and nowhere else: it may name what opens the other side."""
    hook = config.after_backup
    if not os.path.lexists(hook):
        return None
    why = unsafe(hook)
    if why:
        raise StepFailed(f'the backup was made, but not sent: {why}')
    sys.stdout.flush()
    try:
        # systemd gives no HOME: a program that finds its settings there would work by hand, and not at night.
        code = subprocess.run([str(hook), str(file)], stdin=subprocess.DEVNULL, cwd='/', timeout=SENDING, env={**os.environ, 'HOME': os.path.expanduser('~')}).returncode
    except subprocess.TimeoutExpired:
        raise StepFailed(f'the backup was made, but {hook} was stopped after {SENDING // 3600} hours: it may not have been sent') from None
    except OSError as e:
        raise StepFailed(f'the backup was made, but {hook} does not start: {e.strerror}') from None
    if code:
        raise StepFailed(f'the backup was made, but {hook} ended with {code}: it may not have been sent')
    return True


# How it went.

def remember(config, **values):
    with contextlib.suppress(OSError):  # a full disk
        write_json(config.backup_file, {**read_json(config.backup_file, {}), **values})


def reason(error):
    if isinstance(error, SystemExit):
        return 'it was stopped before the end'
    text = str(error) if isinstance(error, (StepFailed, UserError, CommandFailed)) else f'{type(error).__name__}: {error}'
    return ' '.join(printable(text).split())[:500]


def backup(config, docker):
    """`sites backup`. Returns (what was made or None, sent, what went wrong or None). What goes wrong is remembered, and said by
    events.backup_failed(). A Ctrl+C is not a failure: a person is there."""
    done = sent = None
    try:
        done = make(config, docker)
        remember(config, last=done)
        sent = send(config, done['file'])
        remember(config, failed=None)
        events.backup_worked(config)
        return done, sent, None
    except Busy:
        raise
    except (Exception, SystemExit) as e:  # noqa: BLE001
        why = reason(e)
        remember(config, failed={'at': int(time.time() * 1000), 'reason': why})
        events.backup_failed(config, why)
        if isinstance(e, SystemExit):
            raise
        return done, sent, why


def attention(config, now=None):
    """[(what a person should know, what to type)], for `sites` and `sites doctor`. Nothing while backups are not turned on."""
    if not config.backups['auto']:
        return []
    now, state, how = now or int(time.time() * 1000), read_json(config.backup_file, {}), 'journalctl -u sites-backup -n 50, then: sites backup'
    last, failed, out = state.get('last'), state.get('failed'), []
    if not config.backup_key.exists():
        return [('backups are turned on, and have no key: none is made', 'engine/README.md, "Backups"')]
    if failed:
        out.append((f'the last backup did not end well: {failed["reason"]}', how))
    if not last:
        out.append(('no backup was made yet', 'sites backup'))
    elif now - last['at'] > OLD:
        out.append((f'the last good backup was made {status.ago(last["at"], now / 1000)}', how))
    return out


def problems(config):
    """What `sites doctor` adds: what the last backup lacks, a key that ends, a program that root must not run."""
    out = attention(config)
    if config.backup_key.exists():
        try:
            mark, name, ends = about_key(config.backup_key)
            if ends and ends - time.time() * 1000 < ENDS_SOON:
                out.append((f'the key of the backups ({name}) ends on {time.strftime("%Y-%m-%d", time.gmtime(ends / 1000))}: no backup can be made after that',
                            f"on your computer: gpg --quick-set-expire {mark} never && gpg --quick-set-expire {mark} never '*'. Then give its public half again: sites backup key"))
        except UserError as e:
            out.append((str(e), 'engine/README.md, "Backups"'))
    if os.path.lexists(config.after_backup):
        why = unsafe(config.after_backup)
        if why:
            out.append((f'backups are not sent: {why}', f'chown root:root {config.after_backup}; chmod 700 {config.after_backup}'))
    last = read_json(config.backup_file, {}).get('last') if config.backups['auto'] else None
    return out + [(f'the last backup: {line}', f'nano {config.file}, or engine/README.md, "Backups"') for line in (last or {}).get('look', [])]
