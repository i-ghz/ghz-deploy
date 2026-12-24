"""What test_backup.py and test_restore.py share: a computer that has the private key, and a server whose Docker has volumes."""
import json
import pathlib
import shutil
import subprocess
import tarfile
import tempfile

from support import SHOP, Case, FakeDocker, FakeVisitors, deploy, settings, store

DATA = b'the orders of the shop\n'
SECRET = 'made-up-value-of-the-shop'


class Computer:
    """The one of the person: a key pair in a folder of its own. The server never sees that folder."""

    def __init__(self):
        self.home = pathlib.Path(tempfile.mkdtemp(prefix='keys-')).resolve()
        self.make('backups')

    def gpg(self, *args, input=None, check=True):
        return subprocess.run(['gpg', '--homedir', str(self.home), '--batch', '-q', '--pinentry-mode', 'loopback', '--passphrase', '', *args],
                              input=input, check=check, capture_output=True)

    def make(self, name, *kind):
        self.gpg('--quick-gen-key', name, *(kind or ('default', 'default', 'never')))

    def public(self, name='backups'):
        return self.gpg('--armor', '--export', name).stdout.decode()

    def private(self, name='backups'):
        return self.gpg('--armor', '--export-secret-keys', name).stdout.decode()

    def says(self, file):
        """The command of the README: what a person pastes on the server."""
        done = self.gpg('--show-session-key', '-o', '/dev/null', '--decrypt', str(file), check=False)
        return done.stderr.decode()

    def opens(self, file, folder):
        """{name: (line of the tar, content)} of a backup."""
        clear = pathlib.Path(folder) / 'clear.tar'
        self.gpg('--yes', '-o', str(clear), '--decrypt', str(file))
        with tarfile.open(clear, encoding='utf8', errors='surrogateescape') as tar:
            return {info.name: (info, tar.extractfile(info).read() if info.isreg() else None) for info in tar}

    def closes(self, data, file, *options):
        """Anything, encrypted for the key: who writes such a file needs nothing secret."""
        self.gpg('--yes', '--trust-model', 'always', *(options or ('--compress-algo', 'none')), '-r', 'backups', '-o', str(file), '--encrypt', input=data)

    def close(self):
        subprocess.run(['gpgconf', '--homedir', str(self.home), '--kill', 'all'], capture_output=True)
        shutil.rmtree(self.home, ignore_errors=True)


class DockerWithVolumes(FakeDocker):
    """`of` is {site: {volume: its name in compose.yml}}."""

    def __init__(self, folder):
        super().__init__()
        self.root, self.of, self.outside, self.unnamed, self.labels = pathlib.Path(folder), {}, [], [], {}
        (self.root / 'volumes').mkdir(parents=True)

    def places(self):
        return [str(self.root)]

    def volumes(self, site):
        return self.of.get(site.name, {}), self.outside, self.unnamed

    def volume(self, name):
        data = self.root / 'volumes' / name / '_data'
        return {'Name': name, 'Driver': 'local', 'Options': None, 'Mountpoint': str(data), 'Labels': self.labels.get(name)} if data.is_dir() else None

    def make_volume(self, site, name, key):
        self.calls.append(('make', name))
        (self.root / 'volumes' / name / '_data').mkdir(parents=True)
        return self.volume(name)

    def remove_volume(self, name):
        self.calls.append(('remove', name))
        shutil.rmtree(self.root / 'volumes' / name)

    def stop(self, site):
        self.calls.append(('stop', site.name))
        self.status = 'down'

    def up(self, site, release, log=None, first=False, recreate=False):
        super().up(site, release, log, first, recreate)
        self.status, self.first = 'online', first


class Server:
    """A server in a folder, with the config of the engine, a Docker and visitors."""

    def __init__(self, case, name, sites=None, **more):
        case.tmp = case.base / name
        case.tmp.mkdir()
        self.folder, self.docker = case.tmp, DockerWithVolumes(case.tmp / 'docker')
        self.config = case.configure(sites, **more)
        self.config.folder.chmod(0o755)  # as install.sh makes it, whatever the umask of the person
        self.save()
        self.deployer = deploy.Deployer(self.config, self.docker, FakeVisitors(self.docker))

    def save(self, **more):
        self.config.data.update(more)
        self.config.file.write_text(json.dumps(self.config.data))
        self.config.file.chmod(0o600)
        self.reload()

    def reload(self):
        self.config = settings.load(self.config.file)
        if hasattr(self, 'deployer'):
            self.deployer.config = self.config
        return self.config

    def data(self, volume='shop_data'):
        return self.docker.root / 'volumes' / volume / '_data'

    def tree(self, without=()):
        """Every file: {path: (rights, content)}."""
        out = {}
        for f in sorted(self.folder.rglob('*')):
            path = f.relative_to(self.folder).as_posix()
            if not path.startswith(tuple(without)) or not without:
                out[path] = (f.lstat().st_mode, str(f.readlink()) if f.is_symlink() else f.read_bytes() if f.is_file() else None)
        return out


class BackupCase(Case):
    """A server that has one site with a volume, and the public key of the computer."""

    @classmethod
    def setUpClass(cls):
        cls.computer = Computer()
        cls.addClassCleanup(cls.computer.close)

    def setUp(self):
        super().setUp()
        self.base = self.tmp

    def shop(self, name='old', **more):
        server = Server(self, name, {'shop': dict(SHOP)}, **more)
        site = server.config.site('shop')
        site.folder.mkdir(exist_ok=True)
        site.folder.chmod(0o755)
        for file, (text, mode) in {'compose.yml': (f'services: {{}}  # {site.folder}/data\n', 0o644), 'before-switch': ('#!/bin/sh\n', 0o755),
                                   'runtime.env': (f'TOKEN={SECRET}\n', 0o600), 'build.env': ('', 0o600)}.items():
            (site.folder / file).write_text(text)
            (site.folder / file).chmod(mode)
        (site.folder / 'data').mkdir(exist_ok=True)
        (site.folder / 'data/photo.jpg').write_bytes(b'a photo')
        server.docker.of = {'shop': {'shop_data': 'data'}}
        server.data().mkdir(parents=True)
        (server.data() / 'orders.txt').write_bytes(DATA)
        store.State(site).update(trusted='a' * 40)
        store.State(site).replace_history([dict(id='20260131T094500', at=1769852700000, status='ready', seconds=60, commit='a' * 40, title='First', pr=1, branch='main', author='ann', reason=None)])
        (site.state / 'repo.git').mkdir()
        (site.state / 'repo.git/HEAD').write_text('ref')
        (server.config.folder / 'gnupg').mkdir(mode=0o700)
        (server.config.folder / 'gnupg/pubring.kbx').write_text('ring')
        server.config.backup_key.write_text(self.computer.public())
        return server
