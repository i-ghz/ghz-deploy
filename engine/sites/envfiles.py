"""The two env files of a site: runtime.env (read when the app starts) and build.env (read while it is built).

Names can be shown. Values never leave this file, except to hide them from logs (values) and to edit them (change).
"""
import hashlib
import hmac
import os
import pathlib
import re
import secrets
import shlex
import subprocess
import tempfile

from .errors import UserError
from .store import State, write_text

QUOTES = ('"', "'", '`')
LINE = re.compile(r'\s*(?:export\s+)?([A-Za-z_][\w.-]*)\s*=(.*)', re.S)


def entries(text):
    """(name, raw value) of each variable. A quoted value may span several lines. A line that is not a variable has no
    name: often a key pasted without quotes, so it is hidden like a value. "x9Zk3Q==" is the end of one, not a name, and so is
    "x9Zk3Q=" after such a line."""
    out, lines = [], iter(text.splitlines())
    for line in lines:
        found = LINE.fullmatch(line)
        if line.lstrip().startswith('#') or not line.strip():
            continue
        if not found or found[2].strip() == '=' or not found[2].strip() and out and out[-1][0] is None:
            out.append((None, line.strip()))
            continue
        name, value = found[1], found[2].strip()
        quote = value[:1]
        if quote in QUOTES and not closed(value, quote):
            for more in lines:
                value += '\n' + more
                if closed(quote + more, quote):  # not the whole value again for each line: a repo may have thousands in its example
                    break
        out.append((name, value))
    return out


def closed(value, quote):
    return re.match(rf'{quote}(?:\\.|[^\\{quote}])*{quote}', value, re.S) is not None


def bare(value):
    """The value as the app gets it: without its quotes, or without the comment that follows it."""
    quote = value[:1]
    if quote in QUOTES and closed(value, quote):
        inside = re.match(rf'{quote}((?:\\.|[^\\{quote}])*){quote}', value, re.S)[1]
        return inside.replace('\\n', '\n').replace('\\"', '"') if quote == '"' else inside
    return re.split(r'\s+#', value, maxsplit=1)[0].strip()


def read(path):
    try:
        return pathlib.Path(path).read_text(encoding='utf8', errors='replace')
    except FileNotFoundError:
        return ''


def names(path):
    return list(dict.fromkeys(name for name, _ in entries(read(path)) if name))


def waiting(path):
    """Names that wait for a value: a line like "# NAME=", written by `sites new` and `sites import`, while no line sets that name."""
    found = re.findall(r'^#[ \t]*([A-Za-z_][\w.-]*)=[ \t]*$', read(path), re.M)
    return [name for name in dict.fromkeys(found) if name not in names(path)]


def readings(value):
    """A value as written, and as the app may get it. Compose, Next.js and Node do not read a file the same way: a backslash in double
    quotes, and a # with no space before it."""
    quote = value[:1]
    if quote in QUOTES and closed(value, quote):
        inside = re.match(rf'{quote}((?:\\.|[^\\{quote}])*){quote}', value, re.S)[1]
        return {value, bare(value), inside, re.sub(r'\\(.)', lambda found: {'n': '\n', 'r': '\r', 't': '\t'}.get(found[1], found[1]), inside, flags=re.S)}
    cut = value.split('#')[0].strip()
    return {value, bare(value), *([cut] if len(cut) >= 8 else [])}


def values(site):
    """Every value of the site's env files, in each way it may be read. Compose and Next.js also read "NAME: value"."""
    out = set()
    for path in site.env_files:
        for name, value in entries(read(path)):
            out |= readings(value) | (readings(value.partition(':')[2].strip()) if name is None else set())
    return {v for v in out if v}


def shown_in(site, text):
    """Does this text hold a value of the site that looks like a secret? A short one, like "production", says nothing."""
    return any(len(v) >= 16 and v in text for v in values(site))


def build_revision(site):
    """A mark that changes with build.env and tells nothing about it: it stays readable in the history of the image. A plain
    hash would let anyone who has the image try values until one fits, so it is made with a key that never leaves the server.
    Empty when there is no variable. A preview always has a mark, and never one of production: Docker then keeps apart what was
    compiled for each, even from the same code."""
    text = read(site.build_env)
    if not entries(text):
        return site.mark
    state = State(site.marks)
    key = state.get('build_key')
    if not key:
        key = secrets.token_hex(32)
        state.update(build_key=key)
    return site.mark + hmac.new(bytes.fromhex(key), text.encode(), hashlib.sha256).hexdigest()[:16]


def open_editor(paths):
    """One file after the other. EDITOR can be any command: EDITOR="sed -i s/old/new/" works for a script."""
    for path in paths:
        if subprocess.run([*shlex.split(os.environ.get('EDITOR') or 'nano'), str(path)]).returncode:
            raise UserError('the editor stopped with an error: nothing was changed')


def change(site, apply, back, editor=open_editor):
    """Edit copies of the env files, put them in place, call apply(build_changed). If it fails, the old values return.

    apply returns True when the site works with the new values. back() restarts it with the old ones, and returns what is
    wrong then, or None."""
    files = [site.runtime_env, site.build_env]
    before = {f: read(f) for f in files}
    with tempfile.TemporaryDirectory(dir=site.folder, prefix='.edit-') as folder:  # 0700, next to the files
        copies = [pathlib.Path(folder) / f.name for f in files]
        for f, copy in zip(files, copies):
            write_text(copy, before[f])
        editor(copies)
        after = {f: read(copy) for f, copy in zip(files, copies)}
    changed = [f for f in files if after[f] != before[f]]
    if not changed:
        return None
    works = False
    try:
        for f in changed:
            write_text(f, after[f])
        works = apply(site.build_env in changed)
    finally:
        if not works:
            for f in changed:
                write_text(f, before[f])
            if site.runtime_env in changed:
                problem = back()  # build.env alone: the version in service never saw the new values
                if problem:
                    raise UserError(f'the site does not work with the new values. The old ones are back, AND IT DOES NOT WORK WITH THEM EITHER: {problem}')
    return works
