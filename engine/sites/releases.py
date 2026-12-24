"""Which release is which: ids, the one to go back to, the ones to keep. No Docker and no files here, only lists.

An id is a start time in UTC, 20260131T094500, and names one line of the history. The image of a release has the id of
the build that made it. A history entry is {id, at, status, seconds, commit, title, pr, branch, author, reason}, oldest first
(the branch and the author may be missing, on an old release):
  ready      built and put in service
  failed     never went live
  restored   a rollback. It has its own id, and `release` says which older release it put back
"""
import calendar
import re
import time

from .errors import UserError

ID = re.compile(r'\d{8}T\d{6}')
SQUASH, MERGE = re.compile(r'\(#(\d{1,9})\)$'), re.compile(r'Merge pull request #(\d{1,9}) from ')


def new_id(taken=(), now=None):
    """An id nobody has yet, and its time in milliseconds."""
    now = int(now if now is not None else time.time())
    while time.strftime('%Y%m%dT%H%M%S', time.gmtime(now)) in taken:
        now += 1
    return time.strftime('%Y%m%dT%H%M%S', time.gmtime(now)), now * 1000


def time_of(release):
    """Milliseconds since 1970 of a release id."""
    return calendar.timegm(time.strptime(release, '%Y%m%dT%H%M%S')) * 1000


def pull_requests(title, merge=False):
    """Numbers that the title of a merge made on GitHub can mean, the most likely first. `merge`: the commit has two parents.
    Two of them when a branch is called fix(#5), or when the title of a pull request looks like the one of a merge."""
    squash, merged = SQUASH.search(title or ''), MERGE.match(title or '')
    return list(dict.fromkeys(int(found[1]) for found in ((merged, squash) if merge else (squash, merged)) if found))


def pull_request(title, merge=False):
    """Number of the pull request in the title of a merge made on GitHub, or None."""
    return next(iter(pull_requests(title, merge)), None)


def image_of(entry):
    """The release whose image a history entry runs."""
    return entry.get('release') or entry['id']


def serving(history, running):
    """Id of the entry that put the running release in service. After a rollback, that is the `restored` one."""
    return next((h['id'] for h in reversed(history) if h['status'] != 'failed' and image_of(h) == running), None)


def ready(history):
    """Ids of the releases that went live, oldest first."""
    return [h['id'] for h in history if h['status'] == 'ready']


def choose(history, current, available, wanted=None):
    """The release a rollback puts back: the one asked for, else the one before the release in service."""
    good = [r for r in ready(history) if r in available]
    if wanted:
        if not ID.fullmatch(wanted):
            raise UserError(f'{wanted} is not a release. Releases look like 20260131T094500: sites deploys <site>')
        wanted = next((image_of(h) for h in history if h['id'] == wanted), wanted)
        if wanted == current:
            raise UserError(f'{wanted} is already in service')
        if wanted in good:
            return wanted
        if wanted in ready(history):
            raise UserError(f'{wanted} is no longer kept. Kept: {", ".join(good) or "none"}')
        raise UserError(f'{wanted} never went live')
    live = ready(history)  # in the order of the history, not of the dates: the clock of a server can go back
    before = live[:live.index(current)] if current in live else [r for r in live if current is None or r < current]
    older = [r for r in before if r in available]
    if not older:
        raise UserError('there is no older release to go back to')
    return older[-1]


def kept(history, current, keep, keep_failed_logs):
    """(releases whose image stays, failed releases whose log stays). The one in service always stays."""
    images = set(ready(history)[-keep:])
    if current:
        images.add(current)
    failed = [h['id'] for h in history if h['status'] == 'failed']
    return images, set(failed[-keep_failed_logs:] if keep_failed_logs else [])
