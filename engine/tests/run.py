#!/usr/bin/env python3
"""Runs every test, in several processes at the same time: `npm run test:engine`, or python3 engine/tests/run.py.

A long file is shared between several processes, and there is never more than one process for each core.
One file, with details: python3 engine/tests/test_merges.py -v"""
import concurrent.futures
import os
import pathlib
import re
import subprocess
import sys
import time
import unittest

SHARE = 12  # tests for one process, at most

here, start = pathlib.Path(__file__).resolve().parent, time.monotonic()
sys.path.insert(0, str(here))
sys.dont_write_bytecode = True


def names(suite):
    """Class.test of each test, those that a class inherits too."""
    for one in suite:
        if isinstance(one, unittest.TestSuite):
            yield from names(one)
        else:
            yield one.id().split('.', 1)[1]


def shares(file):
    """[(file, tests of one process)]. A file that cannot be read is run whole, so its error shows."""
    try:
        found = list(names(unittest.defaultTestLoader.loadTestsFromName(file.stem)))
    except Exception:  # noqa: BLE001
        return [(file, [])]
    count = -(-len(found) // SHARE)
    return [(file, found[n::count]) for n in range(count)] if count > 1 else [(file, [])]


def run(share):
    file, tests = share
    done = subprocess.run([sys.executable, str(file), *tests], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
    ran = re.search(r'^Ran (\d+) test', done.stdout, re.M)
    # A name that finds nothing, or a process that dies early, must never look like a success.
    return done.returncode or not ran or bool(tests) and int(ran[1]) != len(tests), int(ran[1]) if ran else 0, done.stdout.strip()


files = sorted(here.glob('test_*.py'))
work = [share for file in files for share in shares(file)]
failed, total = [], 0
with concurrent.futures.ThreadPoolExecutor(os.cpu_count() or 2) as pool:
    results = list(pool.map(run, work))
for file in files:
    mine = [result for (f, _), result in zip(work, results) if f == file]
    total += sum(ran for _, ran, _ in mine)
    print(f'{file.name:<20} {sum(ran for _, ran, _ in mine)} tests, {"FAILED" if any(bad for bad, _, _ in mine) else "OK"}')
    for bad, _, output in mine:
        if bad:
            failed.append(file.name)
            print(output)
print(f'\n{total} tests, {len(files)} files in {time.monotonic() - start:.1f} s: {"FAILED " + ", ".join(sorted(set(failed))) if failed else "all passed"}')
sys.exit(bool(failed) or not files)
