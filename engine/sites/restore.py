"""`sites restore <file>`: puts back what `sites backup` wrote, on this server or on a new one.

    open         the whole file, in a folder that only root can enter. gpg writes what it reads before it finds out that the file was cut or changed:
                 nothing is read until it has said that all of it is good
    look         every line of the archive, before one file is written
    ask          what it is, and what would be done here
    take out     next to where things go, on the same disk
    put in place by giving them their name. If anything fails, what was there comes back

The private key never comes here: it would open every backup, those of next year too. The computer that has it says the key of this one file (each has
its own, that gpg made), and that is all this server gets.

The archive is read as if a stranger had made it. The key that encrypts is not a secret, so a file that opens proves nothing about who wrote it. That
is why no file is taken out by tarfile itself, why a site that comes back is never started here, and why a person is asked first.
"""
import contextlib
import json
import math
import os
import pathlib
import re
import shlex
import shutil
import stat
import subprocess
import tarfile
import tempfile
import time
from typing import NamedTuple

from . import backup, config as settings, github, move, newsite, proxy, releases, status
from .backup import CHUNK, EVERY, FOLDER, LEAST, need_room, shown, size
from .deploy import uninterrupted
from .errors import StepFailed, UserError
from .shell import printable
from .store import State, lock, read_json, write_json, write_text

SESSION = re.compile(r'(?<![\w.:])[0-9]{1,3}(?:\.[0-9]{1,3})?:[0-9A-Fa-f]{32,64}(?![\w:])')  # what gpg --show-session-key says: 9.2:4F1A...
HEADER = 64 * 1024         # no path and no link of our archives needs a longer one
MOST_TEXT = 4 * CHUNK      # about.json, end.json, and the files that are read whole
READ_WHOLE = re.compile(rf'state/.*|etc/config\.json|etc/keys/.*|etc/{re.escape(github.KEY)}', re.S)
DEEPEST, LONGEST = backup.DEEPEST + 8, backup.LONGEST + 300
NEW, BEFORE = '.restore-', '.before-'  # what is being taken out, and what was there before
ROOTS = {'etc': 1, 'routes': 1, 'sites': 2, 'state': 2, 'volumes': 2, 'also': 2}  # how many names make the name of a root
OF_ROOT = ('compose.yml', 'Dockerfile', 'before-switch', *newsite.ENV)  # in the folder of a site: what root runs or reads
PATH = re.compile(r'/[^\x00-\x1f\x7f-\x9f]{1,2000}')


class Refused(UserError):
    """This is not an archive of ours, or someone changed it."""

    def __init__(self, why):
        super().__init__(f'this backup is refused: {shown(why)}. Nothing was changed')


def must(ok, why):
    if not ok:
        raise Refused(why)


# Opening the file.

def session_key(text):
    """The key of one file, in what gpg wrote on the computer that has the private key."""
    found = set(SESSION.findall(text))
    if len(found) != 1:
        raise UserError("there is no key of a backup in that. It is the line of gpg that says: session key: '9.2:4F1A...'")
    return found.pop()


def decrypt(file, key, work):
    """The archive in clear, in `work`. What gpg says is never shown: some versions write the key in it."""
    count, out = file.stat().st_size, work / 'archive'
    need_room(work, count + LEAST, f'Opening this backup takes {size(count)} more')
    # It is not compressed, so it cannot hold more than its own size: a file made to fill the disk stops there.
    command = ['gpg', '--homedir', str(work), '--batch', '-q', '--no-options', '--no-autostart', '--max-output', str(count),
               '--override-session-key-fd', '0', '-o', str(out), '--decrypt', str(file)]
    try:
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd='/', umask=0o077)
    except FileNotFoundError:
        raise UserError('gpg is not installed: apt-get install gnupg') from None
    try:
        with contextlib.suppress(BrokenPipeError), process.stdin as way:
            way.write(f'{key}\n'.encode())
        while process.poll() is None:
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(2)
            need_room(work, LEAST)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    if process.returncode:
        raise UserError(f'gpg does not open {file} with this key: it is the key of another backup, or the file was cut or changed on its way. '
                        'The same command on your computer says which. Nothing was changed')
    return out


# Reading the archive of a stranger.

class Headers:
    """The archive as tarfile sees it. It reads a header of the size that this header announces: here, never more than a real one needs."""

    def __init__(self, file):
        self.seek, self.tell, self.file = file.seek, file.tell, file

    def read(self, count=-1):
        must(0 <= count <= HEADER, 'one of its headers is too large')
        return self.file.read(count)


class Line(NamedTuple):
    """One line of the archive, once it is known to be harmless: `root` is a key of about.json, `parts` the path below it."""
    root: str
    parts: list
    info: tarfile.TarInfo


def lines(file):
    """Every line, checked. Nothing here trusts tarfile to refuse anything."""
    file.seek(0)
    try:
        tar = tarfile.open(fileobj=Headers(file), mode='r:', encoding='utf8', errors='surrogateescape')
        while True:
            info = tar.next()
            if info is None:
                return
            tar.members.clear()  # it remembers every file otherwise
            yield checked(info)
    except (tarfile.TarError, OSError, RecursionError, ValueError, OverflowError, IndexError, KeyError, TypeError) as e:
        raise Refused(f'it cannot be read ({type(e).__name__})') from None


def checked(info):
    kind, name = info.type, info.name[:100]
    must(kind in (tarfile.REGTYPE, tarfile.DIRTYPE, tarfile.SYMTYPE) and not info.issparse(), f'{name} is not a file, a folder or a link')
    must(info.size >= 0 if kind == tarfile.REGTYPE else info.size == 0, f'{name} has a wrong size')
    must(all(0 <= owner < 2 ** 32 - 1 for owner in (info.uid, info.gid)) and info.mode >= 0, f'{name} has a wrong owner')
    must(math.isfinite(info.mtime) and 0 <= info.mtime < 2 ** 34, f'{name} has a wrong date')
    parts = info.name.split('/')
    must('\0' not in info.name and len(parts) <= DEEPEST and len(os.fsencode(info.name)) <= LONGEST, f'{name} is too deep, or too long')
    must(all(part not in ('', '.', '..') and len(os.fsencode(part)) <= 255 for part in parts), f'{name} is not a path')
    count = ROOTS.get(parts[0], len(parts))
    must(len(parts) >= count, f'{name} is not a part of a backup')
    return Line('/'.join(parts[:count]), parts[count:], info)


def text_of(file, line):
    must(line.info.isreg() and line.info.size <= MOST_TEXT, f'{line.info.name} is too large')
    try:
        return json.loads(os.pread(file.fileno(), line.info.size, line.info.offset_data))
    except (ValueError, RecursionError):
        raise Refused(f'{line.info.name} is not JSON') from None


class Inside(NamedTuple):
    about: dict
    end: dict      # what was not copied well
    weights: dict  # {root: [files, everything, bytes]}


def look(file):
    """Reads the whole archive once, and writes nothing. Refuses anything that `sites backup` does not write."""
    about, end, weights, count, has_app = None, None, {}, 0, False
    for line in lines(file):
        must(end is None, 'something comes after its end')
        if about is None:
            must(line.info.name == 'about.json', 'it does not start as a backup')
            about = about_of(text_of(file, line))
            known = {'etc', 'routes', *(f'{kind}/{name}' for name in about['sites'] for kind in ('sites', 'state')),
                     *(f'volumes/{name}' for site in about['sites'].values() for name in site['volumes']), *(f'also/{n}' for n in range(len(about['also'])))}
        elif line.info.name == 'end.json':
            end = end_of(text_of(file, line))
        else:
            must(line.root in known, f'{line.info.name} is not a part of a backup')
            must(line.info.size <= MOST_TEXT or not READ_WHOLE.fullmatch(line.info.name), f'{line.info.name} is too large')
            must(line.parts or line.info.isdir() or line.info.isreg() and line.root.startswith('also/'), f'{line.info.name} is not a folder')
            weight = weights.setdefault(line.root, [0, 0, 0])
            weight[0] += line.info.isreg()
            weight[1] += 1
            weight[2] += (line.info.size + 4095) // 4096 * 4096 + 4096
            count += 1
            must(count <= backup.MOST_FILES, 'it holds too many files')
            has_app |= line.info.name == f'etc/{github.KEY}'
    must(end is not None, 'its end is missing')
    return Inside(about if has_app else {**about, 'app': ''}, end, weights)


def about_of(about):
    """about.json, once every part has the type it must have. The names in it become paths, and names in Docker."""
    must(isinstance(about, dict), 'about.json is wrong')
    if about.get('version') != backup.VERSION:
        raise UserError('this was written by another version of the engine: update this server first. Nothing was changed')
    must(all(type(about.get(key)) is kind for key, kind in (('at', int), ('server', str), ('app', str), ('previews', str), ('folder', str), ('sites', dict), ('also', list))), 'about.json is wrong')
    must(0 <= about['at'] < 2 ** 43 and (not about['app'] or github.ID.fullmatch(about['app'])), 'about.json is wrong')
    must(all(isinstance(path, str) and PATH.fullmatch(path) for path in (about['folder'], *about['also'])), 'about.json names a wrong path')
    for name, site in about['sites'].items():
        must(settings.NAME.fullmatch(name) and isinstance(site, dict) and isinstance(site.get('settings'), dict) and isinstance(site.get('volumes'), dict), 'about.json names a wrong site')
        must(all(isinstance(key, str) and all(settings.DOCKER['volume'].fullmatch(v) for v in (volume, key)) for volume, key in site['volumes'].items()), 'about.json names a wrong volume')
    return about


def end_of(end):
    must(isinstance(end, dict) and all(isinstance(end.get(key), list) and all(isinstance(text, str) for text in end[key]) for key in ('look', 'changed')), 'end.json is wrong')
    return {key: [shown(text) for text in end[key][:backup.Said.MOST + 1]] for key in ('look', 'changed')}


# Taking it out.

def stays(parts, target):
    """Does this link lead somewhere under its own root? Every ".." must come first: what follows is then below a real folder, or below another link
    that stays inside too."""
    steps = [step for step in target.split('/') if step not in ('', '.')]
    up = next((n for n, step in enumerate(steps) if step != '..'), len(steps))
    return bool(target) and target[0] != '/' and '\0' not in target and len(os.fsencode(target)) <= 4095 and '..' not in steps[up:] and up < len(parts)


def in_folder_of_site(parts, info):
    """(user, group, mode) in the folder of a site. What root runs or reads there belongs to root, whatever the archive says. The folders below hold the
    data of the app, and keep its user."""
    name = parts[0] if parts else ''
    if not parts or name == 'previews' or len(parts) == 1 and not info.isdir():
        return 0, 0, info.mode & (0o700 if name == 'previews' or move.SECRET.fullmatch(name) else 0o755)
    return in_data(parts, info)


def in_data(parts, info):
    """A program that runs as another user must find its files as they were. Never one that gives the rights of its owner to who runs it."""
    return info.uid, info.gid, info.mode & (0o3777 if info.isdir() else 0o777)


def for_root(parts, info):
    return 0, 0, info.mode & 0o700


def give(file, owner, mtime):
    """The owner first: changing it takes some rights away."""
    uid, gid, mode = owner
    if os.geteuid() == 0:
        os.fchown(file, uid, gid)
    os.fchmod(file, mode)
    os.utime(file, (mtime, mtime))


class Tree:
    """One root of the archive, being written in the folder `top`, which must not exist. Each folder is opened from the one above and stays open while
    its files are written: a path never leads through a link, and a line that is not where `sites backup` writes it is refused."""

    def __init__(self, top, owner, left):
        self.top, self.owner, self.left = top, owner, left
        self.open, self.written = [], 0

    def add(self, line, archive):
        parts, info = line.parts, line.info
        why = self.second_opinion(info, parts)
        if info.issym() and (why or not stays(parts, info.linkname) or self.owner is in_folder_of_site and len(parts) == 1 and parts[0] in OF_ROOT):
            return self.left.add(f'{info.name} -> {info.linkname}')  # never a refusal: an app makes the links it wants, and would lose the backup of every site
        must(not why, f'{info.name}: {why}')
        if not parts:
            must(not self.open, f'{info.name} is there twice')
            return self.root(info, archive)
        while len(self.open) > len(parts):
            self.close()
        must([name for name, *_ in self.open[1:]] == parts[:-1] and self.open, f'{info.name} is not in its folder')
        self.write(self.open[-1][1], parts[-1], parts, info, archive)

    def second_opinion(self, info, parts):
        """What tarfile finds wrong with this line, or None."""
        try:
            tarfile.data_filter(info.replace(name='/'.join(parts) or '.', deep=False), str(self.top))
        except (tarfile.FilterError, OSError) as e:  # OSError: it follows a link, and finds a name that is too long or a loop
            return type(e).__name__

    def root(self, info, archive):
        parent = os.open(self.top.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            self.write(parent, self.top.name, [], info, archive)
        finally:
            os.close(parent)

    def write(self, folder, name, parts, info, archive):
        try:
            if info.isdir():
                os.mkdir(name, 0o700, dir_fd=folder)
                self.open.append((name, os.open(name, FOLDER, dir_fd=folder), self.owner(parts, info), info.mtime))
            elif info.issym():
                os.symlink(info.linkname, name, dir_fd=folder)
                if os.geteuid() == 0:
                    os.chown(name, *self.owner(parts, info)[:2], dir_fd=folder, follow_symlinks=False)
            else:
                file = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=folder)
                try:
                    self.fill(file, info, archive)
                    give(file, self.owner(parts, info), info.mtime)
                finally:
                    os.close(file)
        except FileExistsError:
            raise Refused(f'{info.name} is there twice') from None

    def fill(self, file, info, archive):
        done = 0
        while done < info.size:
            data = os.pread(archive.fileno(), min(CHUNK, info.size - done), info.offset_data + done)
            must(data, f'{info.name} is cut')
            view = memoryview(data)
            while view:
                view = view[os.write(file, view):]
            if self.written // EVERY != (self.written + len(data)) // EVERY:
                need_room(self.top.parent, LEAST)
            self.written += len(data)
            done += len(data)

    def close(self):
        """A folder gets its owner and its rights once nothing more goes in it."""
        _, folder, owner, mtime = self.open.pop()
        try:
            give(folder, owner, mtime)
        finally:
            os.close(folder)

    def end(self):
        while self.open:
            self.close()


def take_out(archive, places):
    """Writes the roots of `places`, {root: (folder to make, whose files they are)}. Returns the links that were left out."""
    left, trees = backup.Said(), {}
    try:
        for line in lines(archive):
            if line.root in places:
                if line.root not in trees:
                    for tree in trees.values():
                        tree.end()
                    trees[line.root] = Tree(*places[line.root], left)
                trees[line.root].add(line, archive)
    finally:
        for tree in trees.values():
            tree.end()
    return left.all()


# What to do here.

class Plan(NamedTuple):
    """What would be done. Making it changes nothing."""
    new: list        # names of the sites that this server does not have
    old: list        # names of those whose data is replaced
    left: list       # names of those that are here, and stay as they are
    more: dict       # settings of the config that this server does not have yet: the GitHub App, the domain of previews
    volumes: dict    # {name of a site: {volume: its name in compose.yml}}
    fewer: list      # names of the sites that ran more copies than this server can
    whole: bool      # everything else goes in a folder of its own


def fitted(chosen):
    """The settings of a site, with no more copies than the CPUs of this server allow."""
    most = max(1, min(settings.MOST_COPIES, os.cpu_count() or 1))
    return {**chosen, 'copies': most} if isinstance(chosen.get('copies'), int) and chosen['copies'] > most else chosen


def choose(config, docker, inside, names, replace, again='sites restore <file>'):
    about, whole = inside.about, not names
    for name in names:
        if name not in about['sites']:
            raise UserError(f'{shown(name)} is not in this backup. Its sites: {", ".join(about["sites"]) or "none"}')
    if replace and whole:
        raise UserError('name the sites whose data is to be replaced: sites restore <file> shop --replace')
    here = [name for name in names or about['sites'] if name in config.sites]
    if here and names and not replace:
        raise UserError(f'{", ".join(here)} already on this server: nothing was changed. To put the data of the backup in the place of the data of now: {again} {" ".join(names)} --replace')
    new = [name for name in names or about['sites'] if name not in config.sites]
    for name in new:
        must(f'sites/{name}' in inside.weights, f'the folder of {name} is missing')
    chosen = {name: fitted(about['sites'][name]['settings']) for name in new}
    more = {}
    if about['app'] and not config.app and whole:
        more['github'] = {**config.data.get('github', {}), 'app': about['app']}
    if about['previews'] and not config.previews_domain and new:
        more['previews'] = {'domain': about['previews']}
    after = move.adding(config, chosen, **more)
    volumes, others = {}, [site for name, site in config.sites.items() if name not in names and (site.folder / 'compose.yml').exists()] if names and here else []
    for name in [*new, *(here if names else [])]:
        site = after.site(name)
        mine = docker.volumes(site)[0] if name in here and (site.folder / 'compose.yml').exists() else {}  # it may be what was lost
        volumes[name] = {v: key for v, key in about['sites'][name]['volumes'].items() if f'volumes/{v}' in inside.weights and v not in {v for n in volumes for v in volumes[n]}}
        for volume in volumes[name]:
            found = docker.volume(volume)
            if found and volume not in mine and not (name in here and (found.get('Labels') or {}).get('com.docker.compose.project') == site.project):
                raise UserError(f'the volume {volume} is on this server, and is not one of {name} here: nothing was changed. If nothing uses it any more: docker volume rm {volume}')
            shared = next((other.name for other in others if volume in docker.volumes(other)[0]), None)
            if shared:
                raise UserError(f'the volume {volume} is used by {shared} too, which would go on with the data of now: nothing was changed. Name both sites')
        if name in new:
            free_for(site)
    return Plan(new, here if names else [], [] if names else here, more, volumes, [name for name in new if chosen[name] is not about['sites'][name]['settings']], whole)


def free_for(site):
    """Nothing of an older site of this name may be here."""
    if os.path.lexists(site.folder) and (site.folder.is_symlink() or not site.folder.is_dir() or any(site.folder.iterdir())):
        raise UserError(f'{site.folder} is here, and {site.name} is not a site of this server: nothing was changed. Move it away first')
    if newsite.started(site):
        raise UserError(f'{site.state} is what stays of an older {site.name}: nothing was changed. Move it away first')


def when(at):
    return time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(at / 1000))


def described(inside, plan, config, name, file):
    """What a person reads before saying yes."""
    about, weights = inside.about, inside.weights
    files, total = sum(w[0] for w in weights.values()), sum(w[2] for w in weights.values())
    out = [f'Made on {when(about["at"])} ({status.ago(about["at"])}), on the server "{shown(about["server"])}": {files} files, {size(total)}.', '']
    for site, given in about['sites'].items():
        parts = [('its folder', f'sites/{site}'), *((f'volume {v}', f'volumes/{v}') for v in given['volumes'])]
        out.append(f'  {site}: ' + ', '.join(f'{what} {size(weights[root][2])}' for what, root in parts if root in weights))
    out += [f'  {shown(path)}: {size(weights[f"also/{n}"][2])}' for n, path in enumerate(about['also']) if f'also/{n}' in weights]
    said = [*inside.end['look'], *inside.end['changed']]
    if said:
        out += ['', 'What was not copied well that day:', *(f'  {line}' for line in said)]
    out += ['', 'What would be done here:']
    code = {site: '{repo} on {domain}'.format(**about['sites'][site]['settings']) for site in plan.new}
    out += [f'  {site} ({code[site]}) is added, with its variables, its key and {", ".join(plan.volumes[site]) or "no volume"}. It is not started'
            + (f'. It had more copies than this server has CPUs: {fitted(about["sites"][site]["settings"])["copies"]} here' if site in plan.fewer else '') for site in plan.new]
    for site in plan.old:
        out.append(f'  {site} IS STOPPED, its folder{"".join(f" and the volume {v}" for v in plan.volumes[site])} REPLACED, then it is started again. '
                   f'What is here now stays next to it, in a name that ends with {BEFORE}{name}')
        missing = [v for v in about['sites'][site]['volumes'] if v not in plan.volumes[site]]
        out += [f'  {", ".join(missing)} cannot be put back'] if missing else []
    if plan.left:
        out.append(f'  {", ".join(plan.left)}: already here, nothing changes. To put back the data of one: sites restore {shlex.quote(str(file))} {plan.left[0]} --replace')
    if plan.whole:
        out.append(f'  everything else goes in {aside(config, name)}, for you to look at')
    out += ['', 'Go on only with a file that you made: once a site is started, its compose.yml and its before-switch can do anything on this server.']
    return printable('\n'.join(out))


def aside(config, name):
    return config.backups_folder / f'restored-{name}'


# Doing it.

def beside(target):
    """The folder to take things out in: on the same disk as where they go. One that a cut left is removed."""
    new = target.with_name(f'{NEW}{target.name}')
    if os.path.lexists(new):
        shutil.rmtree(new)
    return new


def enough_room(inside, places, docker_root):
    """Before the first file is written, for each disk."""
    disks = {}
    for root, (top, _) in places.items():
        folder = pathlib.Path(docker_root) if root.startswith('volumes/') else top.parent
        while not folder.exists():
            folder = folder.parent
        about = disks.setdefault(os.stat(folder).st_dev, [folder, 0, 0])
        about[1] += inside.weights[root][2]
        about[2] += inside.weights[root][1]
    for folder, count, files in disks.values():
        need_room(folder, count + LEAST, f'Putting this back takes {size(count)}')
        disk = os.statvfs(folder)
        if disk.f_files and disk.f_favail < files + 10_000:
            raise backup.NoRoom(f'{folder} has room for {disk.f_favail} more files, and this backup has {files}')


def swap(new, target):
    """Gives its name to what was taken out. Returns what undoes it."""
    os.rename(new, target)

    def back():
        os.rename(target, new)
        shutil.rmtree(new)
    return back


@contextlib.contextmanager
def undone():
    """A list of what undoes each step, the last one first. Used when something fails, or on Ctrl+C."""
    steps = []
    try:
        yield steps
    except BaseException:
        with uninterrupted():
            for step in reversed(steps):
                try:
                    step()
                except Exception as e:  # noqa: BLE001 - the next ones must be tried too
                    with contextlib.suppress(OSError):  # the terminal may be closed
                        print(f'this could not be undone: {type(e).__name__}: {printable(str(e))}', flush=True)
        raise


def history_of(file):
    """The releases of a site, as far as each line has the form it must have: the dashboard reads them."""
    texts = {'commit': str, 'title': str, 'pr': int, 'branch': str, 'author': str, 'reason': str, 'seconds': int, 'release': str}
    try:
        found = read_json(file, [])
    except (ValueError, RecursionError):
        return []

    def fine(h):
        return (isinstance(h, dict) and isinstance(h.get('id'), str) and releases.ID.fullmatch(h['id']) and type(h.get('at')) is int and h.get('status') in ('ready', 'failed', 'restored')
                and all(h.get(key) is None or type(h[key]) is kind for key, kind in texts.items()))
    return [{key: h.get(key) for key in ('id', 'at', 'status', *texts) if key != 'release' or h.get(key)} for h in found if fine(h)] if isinstance(found, list) else []


def move_paths(folder, old, name, target):
    """The files of the site itself name its folder. The other server may have had it elsewhere."""
    for f in folder.iterdir():
        if f.is_file() and not f.is_symlink() and not move.SECRET.fullmatch(f.name) and f.stat().st_size <= move.LARGEST:
            with contextlib.suppress(UnicodeDecodeError):
                text = f.read_text(encoding='utf8')
                new = move.placed(text, old, name, target)
                if new != text:
                    write_text(f, new, stat.S_IMODE(f.stat().st_mode))


class Restore:
    def __init__(self, config, deployer, file, names=(), replace=False):
        self.config, self.deployer, self.docker = config, deployer, deployer.docker
        self.file, self.names, self.replace = file, list(dict.fromkeys(names)), replace
        self.id = releases.new_id()[0]

    def run(self, key, ask):
        """`ask(what would be done)` says yes or no. Returns what is left to do for the person, or None when nothing was done."""
        key = session_key(key)
        with backup.one_at_a_time(self.config), tempfile.TemporaryDirectory(prefix=backup.WORK, dir=self.config.backups_folder) as work:
            work = pathlib.Path(work)
            with open(decrypt(self.file, key, work), 'rb') as archive:
                inside = look(archive)
                plan = self.plan(inside)
                if not ask(described(inside, plan, self.config, self.id, self.file)):
                    return None
                self.config = settings.load(self.config.file)  # someone may have worked on this server while the question waited
                plan = self.plan(inside)
                with undone() as undo:
                    links, places = self.take_out(inside, plan, archive, work, undo)
                    new = self.add(inside, plan, places, work / 'rest', undo)
                    rest = self.rest(plan, work / 'rest', undo)
                    os.sync()
                    if new:
                        sites = {name: new.data['sites'][name] for name in plan.new}
                        self.config = move.adding(settings.load(self.config.file), sites, **plan.more)  # as it is now: a site may have been added while the files came out
                        write_json(self.config.file, self.config.data, 0o600)  # last: before that, nothing here knows these sites
                try:
                    for name in plan.old:
                        self.put_back(self.config.site(name), places)
                finally:
                    for top, _ in places.values():
                        shutil.rmtree(top, ignore_errors=True)
        return self.left_to_do(inside, plan, links, rest)

    def plan(self, inside):
        return choose(self.config, self.docker, inside, self.names, self.replace, f'sites restore {shlex.quote(str(self.file))}')

    def take_out(self, inside, plan, archive, work, undo):
        """Everything that is wanted, next to its place. Returns (links left out, {root: (folder, whose)}). `where` is {site: {root: its place}}."""
        rest, made, places = work / 'rest', {}, {}
        rest.mkdir(mode=0o700)
        for name in ('state', 'also'):
            (rest / name).mkdir(mode=0o700)
        for root in inside.weights:
            if root in ('etc', 'routes') or root.startswith('state/') or plan.whole and root.startswith('also/'):
                places[root] = rest / root, in_data if root.startswith('also/') else for_root
        after = move.adding(self.config, {name: fitted(inside.about['sites'][name]['settings']) for name in plan.new}, **plan.more)
        folders = {name: after.site(name).folder.resolve() for name in (*plan.new, *plan.old)}
        for name, folder in folders.items():
            made[name] = {f'sites/{name}': folder} if f'sites/{name}' in inside.weights else {}
            places.update({root: (beside(target), in_folder_of_site) for root, target in made[name].items()})
        root = f'{self.docker.places()[0]}/volumes'
        enough_room(inside, {**places, **{f'volumes/{v}': (pathlib.Path(root), None) for name in folders for v in plan.volumes[name]}}, root)
        for name in folders:
            for volume, key in plan.volumes[name].items():
                about = self.docker.volume(volume)
                if not about:
                    undo.append(lambda volume=volume: self.docker.remove_volume(volume))
                    about = self.docker.make_volume(after.site(name), volume, key)
                elif about.get('Driver') != 'local' or (about.get('Options') or {}).get('device'):
                    raise UserError(f'the volume {volume} keeps its files somewhere else than Docker does: put them back by hand')
                target = pathlib.Path(about['Mountpoint'])
                made[name][f'volumes/{volume}'] = target
                places[f'volumes/{volume}'] = beside(target), in_data
        undo += [lambda top=top: shutil.rmtree(top, ignore_errors=True) for top, _ in places.values()]
        links = take_out(archive, places)
        for name in folders:
            if made[name].get(f'sites/{name}') and inside.about['folder'] != str(self.config.sites_folder):
                move_paths(places[f'sites/{name}'][0], inside.about['folder'], name, folders[name])
        self.where = made
        return links, places

    def add(self, inside, plan, places, rest, undo):
        """The sites this server does not have. Returns the config with them, which is not written yet, or None."""
        if not plan.new and not plan.more:
            return None
        after = move.adding(self.config, {name: fitted(inside.about['sites'][name]['settings']) for name in plan.new}, **plan.more)
        for name in plan.new:
            site = after.site(name)
            for root, target in self.where[name].items():
                undo.append(swap(places[root][0], target))
            history = history_of(rest / 'state' / name / 'history.json')
            if history:
                undo.append(lambda site=site, there=site.state.exists(): (site.state / 'history.json').unlink(missing_ok=True) if there else shutil.rmtree(site.state))
                State(site).replace_history(history)
            for end, mode in (('', 0o600), ('.pub', 0o644)):
                self.key(rest / 'etc/keys' / f'{name}{end}', site.key.with_name(f'{name}{end}'), mode, undo)
        if 'github' in plan.more:
            self.key(rest / 'etc' / github.KEY, self.config.folder / github.KEY, 0o600, undo)
        return after

    @staticmethod
    def key(source, target, mode, undo):
        if source.is_file() and not source.is_symlink() and not target.exists():
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            undo.append(lambda: target.unlink(missing_ok=True))
            write_text(target, source.read_text(encoding='utf8', errors='replace'), mode)

    def rest(self, plan, rest, undo):
        if not plan.whole:
            return None
        undo.append(swap(rest, aside(self.config, self.id)))
        return aside(self.config, self.id)

    def put_back(self, site, places):
        """Replaces the data of a site that runs here. It comes back as it is now when it does not work with that of the backup, or when this is cut:
        then Deployer.settle() finds `restoring`, at the next look for merges."""
        with lock(site):
            self.deployer.settle(site)
            before, state = self.docker.container(site), State(site)
            moves = [(str(target), str(places[root][0]), f'{target}{BEFORE}{self.id}' if target.exists() else None) for root, target in self.where[site.name].items()]
            with undone() as undo:
                undo.append(lambda: self.deployer.unrestore(site))
                state.update(restoring=moves)
                os.sync()  # on the disk before what it speaks of
                if before and not proxy.letter(site):  # one that runs in several copies writes nowhere: it never stops
                    self.docker.stop(site)
                for target, new, kept in moves:
                    if kept:
                        os.rename(target, kept)
                    os.rename(new, target)
                problem = self.deployer.whole(site, before['release']) if before else None
                if problem:
                    raise StepFailed(f'{site.name} does not work with the data of the backup ({problem}). What was there is back')
                state.update(restoring=None)

    def left_to_do(self, inside, plan, links, rest):
        about, out = inside.about, []
        if links:
            out += ['Links left out, they lead out of their folder:', *(f'  {shown(link)}' for link in links), '']
        for name in plan.old:
            out.append(f'{name} runs with the data of {when(about["at"])}. What was there before, to remove once you are sure:')
            out += [f'  rm -r {shlex.quote(f"{target}{BEFORE}{self.id}")}' for target in self.where[name].values() if os.path.lexists(f'{target}{BEFORE}{self.id}')]
        steps = []
        if rest:
            also = [(path, rest / 'also' / str(n)) for n, path in enumerate(about['also']) if f'also/{n}' in inside.weights]
            steps += [f'{shown(path)} was in the backup too. Stop what uses it, then: cp -aT {shlex.quote(str(f))} {shlex.quote(path)}' for path, f in also]
            if (rest / 'etc/after-backup').is_file():
                steps.append(f'The program that sent the backups elsewhere, once you have read it: install -m 700 {rest}/etc/after-backup {self.config.after_backup}')
            if (rest / 'etc/backup-key.asc').is_file() and not self.config.backup_key.exists():
                steps.append(f'The key of the backups: sites backup key < {rest}/etc/backup-key.asc')
            others = self.differences(rest / 'etc/config.json')
            if others:
                steps.append(f'Settings of that server which this one does not have: {", ".join(others)}. They are in {rest}/etc/config.json')
            steps.append(f'The routes of that server are in {rest}/routes. Those of the sites are written again by themselves, yours are not')
        steps += [f'sites start {name} && sites check {name} --local' for name in plan.new]
        steps += [move.folders_left(name) for name in plan.new if move.arriving(about['sites'][name]['settings']) != about['sites'][name]['settings']]
        if plan.new:
            steps.append('Once they work here, move their domains')
        if rest:
            steps.append(f'{rest} holds the keys of that server. When you need nothing more of it: rm -r {rest}')
        if plan.new:
            out.append(f'Added: {", ".join(plan.new)}. Nothing was started.')
        out += ['', 'What is left to do:', *(f'  {n}. {step}' for n, step in enumerate(steps, 1))] if steps else []
        return printable('\n'.join(out).strip())

    def differences(self, file):
        """The groups of settings that are not the same here. Only their names: the values are the word of a stranger."""
        try:
            there = read_json(file, {})
        except (ValueError, RecursionError):
            return []
        known = [key for key in settings.DEFAULTS if key not in ('sites', 'server')]
        return [key for key in known if isinstance(there, dict) and there.get(key, settings.DEFAULTS[key]) != self.config.data.get(key, settings.DEFAULTS[key])]
