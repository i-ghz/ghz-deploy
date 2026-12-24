"""The sites of this server in one text, to put them on another one: `sites export` here, `sites import` there.

No secret is in it. The values of the env files stay where they are and only their names go, so the new server knows what it waits
for. The keys that read GitHub are not copied either: each server has its own, and one can be taken away without the other.
"""
import os
import re

from . import envfiles, newsite
from .config import Config
from .errors import UserError
from .shell import printable
from .store import write_json, write_text

VERSION = 1
NAME = re.compile(r'[A-Za-z0-9][\w.-]{0,99}', re.A)  # a file directly in the folder of a site
SECRET = re.compile(r'.*\.(?:env|pem|key)(?:[\W_].*)?|\.env.*', re.I)  # also the copy an editor or a person leaves: runtime.env.save
LARGEST = 1_000_000


def export(config):
    """What `sites import` reads."""
    sites = {}
    for site in config.sites.values():
        files, left = {}, []
        for f in sorted(site.folder.iterdir()) if site.folder.is_dir() else []:
            if f in (site.runtime_env, site.build_env):
                continue
            try:
                kept = NAME.fullmatch(f.name) and not SECRET.fullmatch(f.name) and f.is_file() and not f.is_symlink() and f.stat().st_size <= LARGEST
                content = f.read_text(encoding='utf8') if kept else None
            except UnicodeDecodeError:
                content = None
            if content is None:
                left.append(f.name)
                continue
            if envfiles.shown_in(site, content):
                raise UserError(f'{f} holds the value of a variable of {site.name}, which would leave this server in clear. Take it out of that file: the app already gets it from the env files')
            files[f.name] = {'text': content, 'run': os.access(f, os.X_OK)}
        sites[site.name] = {'settings': config.data['sites'][site.name], 'files': files, 'left': left,
                            'variables': {f.name: list(dict.fromkeys([*envfiles.names(f), *envfiles.waiting(f)])) for f in (site.runtime_env, site.build_env)}}
    return {'version': VERSION, 'folder': str(config.sites_folder), 'sites': sites}


def placed(text, old, name, folder):
    """A file of a site that comes from another server, with the paths of this one. `old` is where that server had its sites. For restore.py too."""
    return text.replace(f'{old}/{name}/', f'{folder}/')


def arriving(settings):
    """The settings of a site that comes from somewhere else, without the folders that its previews may read: nobody looked at those of this server."""
    given = settings.get('previews')
    return {**settings, 'previews': {k: v for k, v in given.items() if k != 'contexts'}} if isinstance(given, dict) and given.get('contexts') else settings


def folders_left(name):
    return f'The folders that the previews of {name} could read there are closed here, until you look at them: sites previews {name} allow'


def adding(config, sites, **more):
    """The config with these sites in it, {name: settings}, from another server or a backup. Refuses a wrong setting or a domain taken twice, and writes nothing."""
    return Config({**config.data, **more, 'sites': {**config.data.get('sites', {}), **{name: arriving(site) for name, site in sites.items()}}}, config.file)


def bring(config, document):
    """Adds the sites that are not here yet. What exists is never changed, and nothing is started. Returns (config, names added, names that were here)."""
    known, given = config.data.get('sites', {}), checked(document)
    new = {name: site for name, site in given.items() if name not in known}
    config = adding(config, {name: site['settings'] for name, site in new.items()})  # before anything is written
    for name, site in new.items():
        folder = config.site(name).folder
        folder.mkdir(mode=0o755, parents=True, exist_ok=True)
        texts = {f: (placed(content['text'], document['folder'], name, folder), 0o755 if content['run'] else 0o644) for f, content in site['files'].items()}
        for f, head in newsite.ENV.items():
            texts[f] = head + ''.join(f'# {variable}=\n' for variable in site['variables'].get(f, [])), 0o600
        for f, (content, mode) in texts.items():
            if not (folder / f).exists():
                write_text(folder / f, content, mode)
    if new:
        write_json(config.file, config.data, 0o600)  # last: stopped before that, the same command starts again
    return config, list(new), [name for name in given if name in known]


def checked(document):
    """The sites of the document, once every part has the type it must have. A name of file never leaves the folder of its site."""
    def must(ok, what='this was not written by `sites export`'):
        if not ok:
            raise UserError(f'{what}. Nothing was changed')
    must(isinstance(document, dict) and isinstance(document.get('sites'), dict) and isinstance(document.get('folder'), str))
    must(document.get('version') == VERSION, 'this was written by another version of the engine: update both servers')
    for site in document['sites'].values():
        must(isinstance(site, dict) and all(isinstance(site.get(k), t) for k, t in (('settings', dict), ('files', dict), ('variables', dict), ('left', list))))
        for name, content in site['files'].items():
            must(NAME.fullmatch(name) and name not in newsite.ENV, f'{printable(name)!r} is not a file of a site')
            must(isinstance(content, dict) and isinstance(content.get('text'), str) and isinstance(content.get('run'), bool))
        for name, variables in site['variables'].items():
            must(name in newsite.ENV and isinstance(variables, list) and all(isinstance(v, str) and envfiles.LINE.fullmatch(f'{v}=') and '\n' not in v for v in variables))
        must(all(isinstance(f, str) for f in site['left']))
    return document['sites']
