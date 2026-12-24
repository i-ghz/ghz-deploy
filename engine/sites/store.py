"""Files the engine keeps: JSON written in one move, locks, and the state and history of each site."""
import contextlib
import fcntl
import json
import os
import pathlib
import tempfile
import time

from .errors import UserError


def write_text(path, text, mode=0o600):
    """Written aside with a name of its own, then renamed: a reader never sees half a file, two writers never mix."""
    path = pathlib.Path(path)
    fd, tmp = tempfile.mkstemp(prefix=f'.{path.name}.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf8') as f:
            f.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def write_json(path, data, mode=0o600):
    write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + '\n', mode)


def read_json(path, default):
    try:
        return json.loads(pathlib.Path(path).read_text(encoding='utf8'))
    except FileNotFoundError:
        return default


@contextlib.contextmanager
def lock(site, wait=20):
    """One change at a time per site. Freed by the system if the process dies."""
    site.state.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(site.state / 'lock', 'w') as f:
        end = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= end:
                    raise UserError(f'{site.name}: another deployment is running. Follow it with: sites deploys {site.name}') from None
                time.sleep(0.5)
        yield


@contextlib.contextmanager
def alone(path):
    """One process at a time in here, the others wait: for a file or a folder that all sites share. The lock is for root only: whoever
    can open a file, even just to read it, can hold its lock, and no deployment would ever end."""
    with open(path, 'w', opener=lambda name, flags: os.open(name, flags, 0o600)) as f:
        os.fchmod(f.fileno(), 0o600)  # one made by an older version was open to every user of the server
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def busy(site):
    """True while a deployment, a rollback or an env change holds the lock."""
    try:
        with open(site.state / 'lock') as f:
            try:
                fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
                return False
            except BlockingIOError:
                return True
    except FileNotFoundError:
        return False


class State:
    """What the engine remembers about one site, in /var/lib/sites/<site>/.

    state.json    trusted     last commit put in service from the branch, or accepted by a person: checks start after it
                  handled     last commit of the branch that was dealt with (deployed, failed or refused)
                  alert       None, or {kind, commit, reason} as in docs/deploys.md
                  blocked     None, or {since, reason} while looking for merges fails (branch.py)
                  switching   None, or the release going in service and the one `before`: what a power cut leaves behind (deploy.py)
                  restoring   None, or [[a folder, what takes its place, where it waits meanwhile]] while the data of a backup is put in:
                              what a power cut leaves behind (restore.py, deploy.py)
                  leaving     true once `sites remove` has started to take the site away (removal.py)
                  beside      None, or the route visitors had before a switch between two versions that run side by side: what
                              the way back needs, and the sign that containers may be left to stop (deploy.py)
                  build_key   key of the marks of build.env, and the mark of the last build that ended well: `built_with`,
                              "?" while a build with other values has not ended well (envfiles.py, deploy.py)
                  broken      None, or {commit, reason}: what is in service was checked, and does not work
    history.json  the last releases, oldest first
    building.json the release being built, if any
    """
    KEEP, KEEP_LIVE = 200, 20

    def __init__(self, site):
        self.site = site
        site.state.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.file, self.history_file = site.state / 'state.json', site.state / 'history.json'
        self.building_file = site.state / 'building.json'

    def get(self, key):
        return read_json(self.file, {}).get(key)

    def update(self, **values):
        write_json(self.file, {**read_json(self.file, {}), **values})

    def history(self):
        return read_json(self.history_file, [])

    def add(self, entry):
        self.replace_history(self.history() + [entry])

    def replace_history(self, entries):
        """The last ones, and always the last that went live: one of them is in service, however many failed since."""
        old, recent = entries[:-self.KEEP], entries[-self.KEEP:]
        missing = max(0, self.KEEP_LIVE - sum(h['status'] != 'failed' for h in recent))
        live = [h for h in old if h['status'] != 'failed']
        write_json(self.history_file, [*live[len(live) - missing if missing < len(live) else 0:], *recent])

    def building(self):
        """The release being built. A file left by a process that died does not count: its lock is free."""
        found = read_json(self.building_file, None)
        return found if found and busy(self.site) else None

    def set_building(self, value):
        if value is None:
            self.building_file.unlink(missing_ok=True)
        else:
            write_json(self.building_file, value)
