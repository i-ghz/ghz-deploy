"""What the journal says when something happens. The messages for a person are not sent from here: these functions are called by a process that holds the
lock of a site, and that may end right after. alerts.py makes them, from the state of the sites.

An error in this file is printed and never changes the result of a deployment.
"""
import functools

from . import alerts


def harmless(event):
    @functools.wraps(event)
    def safely(*args):
        try:
            event(*args)
        except Exception as e:  # noqa: BLE001
            print(f'{event.__name__}: {type(e).__name__} {e}', flush=True)
    return safely


@harmless
def finished(site, entry):
    """A release is ready, failed, or an older one was put back. `entry` is its line in history.json."""
    what = {'ready': 'is live', 'failed': 'did not go live', 'restored': 'is back in service'}[entry['status']]
    print(f'{site.name}: {entry["id"]} {what}{": " + entry["reason"] if entry.get("reason") else ""}', flush=True)


@harmless
def skipped(site, commit):
    """A merge that only changes files the site is not made of. It is accepted like any other, and nothing is built."""
    print(f'{site.name}: {commit[:7]} needs no build, it only changes files that "ignore" lists in the config', flush=True)


@harmless
def refused(site, alert):
    """A commit that is not a merged pull request is on the branch. Later merges wait."""
    print(f'{site.name}: {alert["commit"][:7]} refused: {alert["reason"]}', flush=True)


@harmless
def backup_failed(config, reason):
    """The backup of the server did not end well. The last good one is still there."""
    print(f'{config.server_name}: the backup failed: {reason}', flush=True)
    alerts.backup(config, reason)


@harmless
def backup_worked(config):
    """To call after each backup that ended well: without it, nobody is told that the trouble is over."""
    if alerts.backup(config, None):
        print(f'{config.server_name}: the backup works again', flush=True)
