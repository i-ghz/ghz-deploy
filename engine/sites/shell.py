"""Run a command. Its output is returned, or written in the log of a deployment.

Always from /, so a compose file in the folder where the person happens to be is never picked up."""
import re
import subprocess
import threading
import time

ANSI = re.compile(r'\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])')
CONTROL = re.compile(r'[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff]')  # the last ones: a file name that is not UTF-8, which no file could keep


def printable(text):
    """Text of a stranger (a commit title, what a build wrote) without the codes that drive a terminal."""
    return CONTROL.sub('', ANSI.sub('', text).replace('\r\n', '\n').replace('\r', '\n'))


class CommandFailed(Exception):
    def __init__(self, args, output):
        output = printable(output)
        super().__init__(f'{" ".join(map(str, args[:3]))} failed: {output.strip()[-400:] or "no output"}')
        self.program, self.output = str(args[0]), output


def cannot(args, error):
    """A path is a script of the person: it is there, without the right to run or with a first line that names nothing. A name is a program."""
    missing = isinstance(error, FileNotFoundError) and '/' not in str(args[0])
    return f'{args[0]} is not installed' if missing else f'{args[0]} cannot be run: {error.strerror}'


def run(args, *, log=None, timeout=120, env=None, stdin=''):
    """The command never reads the input of `sites`: in a script, that is the list of the next sites, or the script itself."""
    try:
        done = subprocess.run(args, stdout=log or subprocess.PIPE, stderr=log or subprocess.PIPE, env=env, input=stdin,
                              timeout=timeout, cwd='/', text=True, errors='replace')
    except subprocess.TimeoutExpired:
        raise CommandFailed(args, f'no answer after {timeout} seconds') from None
    except OSError as e:
        raise CommandFailed(args, cannot(args, e)) from None
    if done.returncode:
        raise CommandFailed(args, (done.stderr or '') + (done.stdout or ''))
    return done.stdout or ''


def run_watched(args, watch, *, log, timeout, every=2, env=None):
    """run() for a long command: `watch()` is called every two seconds, and what it raises ends the command."""
    try:
        process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=env, cwd='/')
    except OSError as e:
        raise CommandFailed(args, cannot(args, e)) from None
    end = time.monotonic() + timeout
    try:
        while True:
            try:
                code = process.wait(every)
                break
            except subprocess.TimeoutExpired:
                watch()
                if time.monotonic() > end:
                    raise CommandFailed(args, f'no answer after {timeout} seconds') from None
    except BaseException:  # also Ctrl+C and a shutdown: the command never goes on alone
        process.terminate()
        try:
            process.wait(10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        raise
    if code:
        raise CommandFailed(args, '')


def ends_of(args, limit, timeout=20, together=False):
    """The last `limit` bytes of each of the two outputs of a command, and the size of each one. Memory never holds much more than that,
    however much the command writes. `together`: both in the first one, in their order, and a command that fails says why there."""
    try:
        process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT if together else subprocess.PIPE, cwd='/')
    except FileNotFoundError:
        raise CommandFailed(args, f'{args[0]} is not installed') from None
    ends, sizes = (bytearray(), bytearray()), [0, 0]

    def read(n, pipe):
        while piece := pipe.read1(1 << 16):
            sizes[n] += len(piece)
            ends[n].extend(piece)
            if len(ends[n]) > 2 * limit:
                del ends[n][:-limit]

    readers = [threading.Thread(target=read, args=pair, daemon=True) for pair in enumerate((process.stdout, process.stderr)) if pair[1]]
    with process:  # closes the two outputs
        try:
            for reader in readers:
                reader.start()
            code = process.wait(timeout)
        except BaseException as e:
            process.kill()
            if isinstance(e, subprocess.TimeoutExpired):
                raise CommandFailed(args, f'no answer after {timeout} seconds') from None
            raise
        finally:
            for reader in readers:
                reader.join()
    out, errors = (bytes(end[-limit:]) for end in ends)
    if code and not together:
        raise CommandFailed(args, errors.decode('utf8', 'replace').strip().split('\n')[-1])  # why it stopped is the last thing it says
    return (out, errors), tuple(sizes)
