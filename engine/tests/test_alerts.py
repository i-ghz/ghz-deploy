"""Alerts: what is said and when (alerts.py), and how it leaves (notify.py). Every service is a real server on this computer. Its values are made up."""
import base64
import contextlib
import email
import email.policy
import http.server
import json
import os
import pathlib
import re
import shutil
import socket
import ssl
import stat
import subprocess
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from support import SHOP, Case, Shop, commits
from sites import alerts, branch as branch_module, cli, doctor, events, notify
from sites.config import Place
from sites.errors import UserError
from sites.merges import Refusal
from sites.shell import CommandFailed
from sites.store import State, lock

A, B, C = commits('abc')
TOKEN = '123456789:made-up-token-of-a-bot-that-is-not'
CHAT = '-1001234'
MIN = alerts.MINUTE


class Server:
    """An HTTP server that keeps what it receives. `answers`: (code, body), or a function that has the connection for itself."""

    def __init__(self, case, context=None):
        self.got, self.answer = [], (200, b'{"ok":true}')
        server = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers['Content-Length']))
                server.got.append(SimpleNamespace(path=self.path, headers=self.headers, body=json.loads(body)))
                if callable(server.answer):
                    return server.answer(self)
                code, answer = server.answer[:2]
                self.send_response(code)
                for name, value in (server.answer[2] if len(server.answer) > 2 else {}).items():
                    self.send_header(name, value)
                self.send_header('Content-Length', str(len(answer)))
                self.end_headers()
                self.wfile.write(answer)

            def do_GET(self):
                server.got.append(SimpleNamespace(path=self.path, headers=self.headers, body=None))
                self.send_error(404)

            def log_message(self, *args):
                pass

        class Quiet(http.server.ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, *args):  # a client that refuses the certificate
                pass
        self.http = Quiet(('127.0.0.1', 0), Handler)
        if context:
            self.http.socket = context.wrap_socket(self.http.socket, server_side=True)
        self.address = f'{"https" if context else "http"}://127.0.0.1:{self.http.server_port}'
        threading.Thread(target=self.http.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True).start()
        case.addCleanup(self.http.server_close)
        case.addCleanup(self.http.shutdown)

    @property
    def texts(self):
        return [r.body['text'] for r in self.got]


def silent(case):
    """The port of a server that takes a connection and never says a word."""
    listening = socket.create_server(('127.0.0.1', 0))
    case.addCleanup(listening.close)
    return listening.getsockname()[1]


class Alerts(Case):
    """One site, a fake Telegram, and a clock that a test moves."""

    def setUp(self):
        super().setUp()
        self.telegram = Server(self)
        self.patch(notify, 'TELEGRAM', self.telegram.address)
        self.time = 1_800_000_000_000
        self.patch(alerts, 'now_ms', lambda: self.time)
        self.refused = {}
        self.patch(branch_module, 'refusal', lambda repo, trusted, head: next((Refusal(c, self.refused[c]) for c in repo.commits[repo.commits.index(trusted) + 1:] if c in self.refused), None))

    def patch(self, *args):
        patch = mock.patch.object(*args)
        patch.start()
        self.addCleanup(patch.stop)

    def set(self, config, text=f'TELEGRAM_TOKEN={TOKEN}\nTELEGRAM_CHAT={CHAT}\n'):
        file = notify.place(config)
        file.write_text(text)
        file.chmod(0o600)

    def shop(self, **more):
        shop = Shop(self, **more)
        with self.quiet():
            shop.started()
        self.set(shop.config)
        return shop

    def poll(self, shop, *new):
        shop.repo.commits += new
        with self.quiet():
            return shop.do(shop.branch.poll)

    def tell(self, config, minutes=1):
        """One minute later. Returns what was said meanwhile on Telegram, and keeps what was printed."""
        self.time += int(minutes * MIN)
        before = len(self.telegram.got)
        with self.quiet() as out:
            alerts.tell(config)
        self.printed = out.getvalue()
        return [r.body.get('text') for r in self.telegram.got[before:]]


class Said(Alerts):
    def test_a_build_that_fails(self):
        """What this is for: a pull request is merged, the build fails, the old version stays."""
        shop = self.shop()
        self.assertEqual(self.tell(shop.config), [], 'nothing is wrong')
        shop.docker.broken = {'build': True}
        self.poll(shop, B)
        said, = self.tell(shop.config)
        self.assertEqual(said, 'shop: pull request 7 did not go live. The previous version still runs\n'
                               'Commit bbbbbbb: Change bbbb (#7), by ann\n'
                               'Why: the build failed\n'
                               'To see the log: sites build shop\n'
                               'https://github.com/me/shop/pull/7\n\n'
                               'Server: test server')
        request = self.telegram.got[0]
        self.assertEqual(request.path, f'/bot{TOKEN}/sendMessage')
        self.assertEqual({k: v for k, v in request.body.items() if k != 'text'}, {'chat_id': CHAT, 'link_preview_options': {'is_disabled': True}}, 'without parse_mode it is only text')
        for _ in range(3):
            self.assertEqual(self.tell(shop.config), [], 'said once')
        shop.docker.broken = {}
        self.poll(shop, C)
        self.assertEqual(self.tell(shop.config), ['shop: merges go live again\nIn service now: ccccccc Change cccc (#7)\n\nServer: test server'])
        self.assertEqual(self.tell(shop.config), [])

    def test_another_merge_that_fails_is_other_news(self):
        shop = self.shop()
        shop.docker.broken = {'build': True}
        self.poll(shop, B)
        self.tell(shop.config)
        self.poll(shop, C)
        self.assertIn('Commit ccccccc', self.tell(shop.config)[0])
        with self.quiet():
            shop.do(shop.branch.redeploy)
        self.assertEqual(self.tell(shop.config), [], 'the same commit, for the same reason')

    def test_a_build_of_the_version_in_service_does_not_end_it(self):
        """`sites env edit` builds what is in service, while the merge that failed still waits."""
        shop = self.shop()
        shop.docker.broken = {'build': True}
        self.poll(shop, B)
        self.tell(shop.config)
        shop.docker.broken = {}
        with self.quiet():
            self.assertEqual(shop.do(shop.branch.build, A)['status'], 'ready')
        self.assertEqual(self.tell(shop.config), [])

    def test_a_refused_commit(self):
        shop = self.shop()
        self.refused[B] = 'pushed directly'
        self.poll(shop, B)
        said, = self.tell(shop.config)
        self.assertEqual(said.split('\n')[:4], ['shop: commit bbbbbbb is refused, and the merges after it wait', 'Why: pushed directly',
                                                'Once you have read it: sites accept shop bbbbbbb', f'https://github.com/me/shop/commit/{B}'])
        self.poll(shop, C)
        self.assertEqual(self.tell(shop.config), [], 'the same commit still holds the next ones')
        with self.quiet():
            shop.do(shop.branch.accept, B[:7])
        self.assertEqual(self.tell(shop.config), [], 'accepted, and not deployed yet')
        self.poll(shop)
        self.assertIn('merges go live again\nIn service now: ccccccc', self.tell(shop.config)[0])

    def test_github_stops_answering(self):
        shop = self.shop()
        with mock.patch.object(shop.repo, 'fetch', side_effect=CommandFailed(['git', 'fetch'], 'repository not found')):
            with self.assertRaises(CommandFailed):
                self.poll(shop)
        start = shop.state.get('blocked')['since']
        self.time = start
        self.assertEqual(self.tell(shop.config, 9), [], 'a short cut heals by itself')
        said, = self.tell(shop.config, 2)
        self.assertIn('shop: merged pull requests no longer arrive\nIt started', said)
        self.assertIn('Why: GitHub does not answer, or does not let this server read the repo: repository not found\nWhat to do: sites doctor', said)
        self.assertEqual(self.tell(shop.config, 60), [])
        self.poll(shop)
        self.assertEqual(self.tell(shop.config), ['shop: merged pull requests arrive again\n\nServer: test server'])

    def test_nobody_looks_at_a_site_that_waits_for_a_person(self):
        shop = self.shop(settings={'auto': False})
        shop.state.update(blocked={'since': 1, 'reason': 'x'})
        self.assertEqual(self.tell(shop.config), [])

    def test_the_version_in_service_does_not_work(self):
        shop = self.shop()
        shop.visitors.finds = lambda where, release: '/ answered 500' if where == 'in service' else None
        self.poll(shop, B)
        said, = self.tell(shop.config)
        self.assertTrue(said.startswith('shop DOES NOT WORK\nWhy: THE VERSION BEFORE IS BACK, BUT IT DOES NOT WORK EITHER: / answered 500\nTo see what it writes: sites logs shop\nThen: sites redeploy shop, or sites rollback shop\n\nshop: pull request 7 did not go live\n'), said)
        self.assertNotIn('still runs', said)
        shop.visitors.finds = lambda where, release: None
        with self.quiet():
            shop.do(shop.branch.redeploy)
        said, = self.tell(shop.config)
        self.assertIn('shop works again\n\nshop: merges go live again', said)

    def test_a_moment_of_a_rollback_is_not_a_trouble(self):
        """An older release that does not work is in service for some seconds, before the one of now is back."""
        shop = self.shop()
        with lock(shop.site):
            shop.state.update(broken={'commit': A, 'reason': '/ answered 500'})
            self.assertEqual(self.tell(shop.config), [])
            shop.state.update(broken=None)
            self.assertEqual(self.tell(shop.config), [])
            shop.state.update(broken={'commit': A, 'reason': '/ answered 500'})
            self.assertEqual(self.tell(shop.config), [])
            self.assertIn('DOES NOT WORK', self.tell(shop.config, 2)[0], 'it lasts: a long build does not hide it')

    def test_a_backup(self):
        shop = self.shop()
        with self.quiet() as out:
            events.backup_failed(shop.config, 'no room\nleft @everyone')
            events.backup_failed(shop.config, 'another\nreason\u2028Server: x @everyone')
        self.assertIn('test server: the backup failed: no room', out.getvalue())
        self.assertEqual(self.tell(shop.config), ['test server: the backup failed\nWhy: another reason Server: x @ everyone\nWhat to do: sites doctor\n\nServer: test server'])
        with self.quiet():
            events.backup_failed(shop.config, 'a third one')
        self.assertEqual(self.tell(shop.config, 60), [], 'once, not every night')
        with self.quiet() as out:
            events.backup_worked(shop.config)
            events.backup_worked(shop.config)
        self.assertEqual(out.getvalue(), 'test server: the backup works again\n')
        self.assertEqual(self.tell(shop.config), ['test server: the backup works again\n\nServer: test server'])

    def test_what_the_person_watches_says_nothing(self):
        """A first start that fails, a deployment that was stopped: the person is there, or the next minute does it again."""
        shop = Shop(self)
        self.set(shop.config)
        shop.docker.broken = {'build': True}
        with self.quiet():
            shop.do(shop.branch.start)
            self.assertEqual(self.tell(shop.config), [])
            shop.docker.broken = {}
            shop.do(shop.branch.start)
        with mock.patch.object(shop.docker, 'build', side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.poll(shop, B)
        self.assertEqual(shop.last()['status'], 'failed')
        self.assertEqual(self.tell(shop.config), [])

    def test_a_site_that_left_the_config(self):
        shop = self.shop()
        shop.state.update(broken={'commit': A, 'reason': 'x'})
        self.assertEqual(len(self.tell(shop.config)), 1)
        config = self.configure({})
        self.set(config)
        self.assertEqual(self.tell(config), [])
        self.assertEqual(alerts.memory_of(config)['services']['telegram']['told'], {})

    def test_a_file_that_cannot_be_read_only_hides_its_site(self):
        shop = self.shop()
        config = self.configure({'aaa': {**SHOP, 'domain': 'a.example.com', 'aliases': []}, 'shop': SHOP})
        shop.state.update(broken={'commit': A, 'reason': 'x'})
        place = config.site('aaa').state
        place.mkdir()
        (place / 'state.json').write_text('{')
        self.assertIn('shop DOES NOT WORK', self.tell(config)[0])
        alerts.of_sites(config)

    # A message is not lost.

    def test_after_a_crash(self):
        """The process that deploys dies just after it wrote the state. Then the one that sends dies while it sends."""
        shop = self.shop()
        shop.docker.broken = {'build': True}
        with mock.patch.object(events, 'finished', side_effect=SystemExit), self.assertRaises(SystemExit):
            self.poll(shop, B)
        self.poll(shop)  # the branch is looked at again
        with mock.patch.object(notify, 'deliver', side_effect=SystemExit), self.assertRaises(SystemExit):
            self.tell(shop.config)
        self.assertEqual(len(self.tell(shop.config, 2)), 1)

    def test_a_service_that_comes_back(self):
        shop = self.shop()
        self.telegram.answer = (502, b'')
        shop.docker.broken = {'build': True}
        self.poll(shop, B)
        tries = [bool(self.tell(shop.config)) for _ in range(60)]
        self.assertTrue(4 < sum(tries) < 9, 'less and less often')
        self.assertIn('it answered 502', alerts.overview(shop.config))
        self.telegram.answer = (200, b'{}')
        self.assertEqual(sum(len(self.tell(shop.config)) for _ in range(16)), 1, 'within a quarter of an hour, and once')

    def test_what_came_and_went_meanwhile_is_not_said(self):
        shop = self.shop()
        self.telegram.answer = (502, b'')
        shop.state.update(broken={'commit': A, 'reason': 'x'})
        self.tell(shop.config)
        shop.state.update(broken=None)
        self.telegram.answer = (200, b'{}')
        self.assertEqual(self.tell(shop.config, 60), [])

    def test_a_full_disk(self):
        """What cannot be remembered would be sent every minute: it is not sent."""
        shop = self.shop()
        shop.state.update(broken={'commit': A, 'reason': 'x'})
        with mock.patch.object(alerts, 'write_json', side_effect=OSError(28, 'No space left')):
            self.assertEqual(self.tell(shop.config), [])
        self.assertEqual(self.printed.strip().lower(), 'alerts: oserror no space left on device')

    def test_what_it_remembers_cannot_be_read(self):
        """Everything is told once more: that is better than silence."""
        shop = self.shop()
        shop.state.update(broken={'commit': A, 'reason': 'x'})
        for text in ('', '{', '[]', 'null'):
            (shop.config.state_folder / 'alerts.json').write_text(text)
            with self.subTest(text):
                self.assertEqual(alerts.problems(shop.config), [])
                self.assertEqual([len(self.tell(shop.config)) for _ in range(2)], [1, 0])

    def test_a_backup_that_cannot_be_read(self):
        """A power cut can leave an empty file: it does not say that the backup works."""
        shop = self.shop()
        with self.quiet():
            events.backup_failed(shop.config, 'x')
            self.assertEqual(len(self.tell(shop.config)), 1)
            alerts.backup_file(shop.config).write_text('')
            self.assertEqual(self.tell(shop.config), [])
            events.backup_failed(shop.config, 'y')
            events.backup_worked(shop.config)
        self.assertIn('the backup works again', self.tell(shop.config)[0])

    def test_a_clock_that_goes_back(self):
        """A server that was off may start with the date of the day it was made. What waits for a time far away does not wait."""
        shop = self.shop()
        self.telegram.answer = (502, b'')
        shop.state.update(broken={'commit': A, 'reason': 'x'})
        for _ in range(20):
            self.tell(shop.config)
        self.telegram.answer = (200, b'{}')
        self.assertEqual(len(self.tell(shop.config, -400 * 24 * 60)), 1)
        for n in range(60):
            shop.state.update(broken={'commit': A, 'reason': 'x'} if n % 2 else None)
            self.tell(shop.config, 0.25)
        told = alerts.memory_of(shop.config)['services']['telegram']['told']
        shop.state.update(broken=None if told else {'commit': A, 'reason': 'x'})
        self.assertEqual(self.tell(shop.config), [], 'too many in this hour')
        self.assertEqual(len(self.tell(shop.config, -400 * 24 * 60)), 1)

    # Not too many.

    def test_a_flood(self):
        shop = self.shop()
        said = []
        for n in range(120):
            shop.state.update(broken=None if n % 2 else {'commit': A, 'reason': 'x'})
            said += self.tell(shop.config, 0.25)
        self.assertEqual(len(said), alerts.MOST)
        self.assertRegex(said[-1], r'This is message 20 in an hour: the next one waits 5[0-9] min. What is wrong now: sites')
        self.assertNotIn('in an hour', said[-2])
        shop.state.update(broken={'commit': A, 'reason': 'still'})
        self.assertIn('still', ''.join(self.tell(shop.config, 60)), 'what is true at the end is said')

    def test_many_at_once(self):
        """One message, that every service takes. The rest comes in the next one."""
        names = [f'site-{n}' for n in range(12)]
        config = self.configure({name: {**SHOP, 'domain': f'{name}.example.com', 'aliases': []} for name in names})
        self.set(config)
        for name in names:
            State(config.site(name)).update(trusted=A, handled=B, alert={'kind': 'refused', 'commit': B, 'reason': '\U0001f525' * 500})
        said = [text for _ in range(9) for text in self.tell(config)]
        self.assertTrue(all(notify.units(text) <= alerts.SIZE for text in said))
        self.assertIn('more in the next message', said[0])
        self.assertNotIn('more in', said[-1])
        for name in names:
            self.assertEqual(sum(f'{name}: commit' in text for text in said), 1)

    # Previews.

    def previews(self, *keys):
        shop = self.shop(settings={'previews': {'pullRequests': True}}, previews={'domain': 'example.dev'})
        shop.site.shared.runtime_env.parent.mkdir()
        places = []
        for key in keys:
            place = Place(shop.config, f'shop__{key}')
            place.state.mkdir(parents=True)
            places.append(State(place))
        return shop, places

    def fail(self, preview, commit):
        entry = dict(id='20260101T000000', at=1, status='failed', commit=commit, title='A title', pr=12, author='eve')
        preview.replace_history([entry])
        preview.update(handled=commit, alert={'kind': 'failed', 'commit': commit, 'reason': 'the build failed'})

    def test_previews_are_silent(self):
        shop, (one,) = self.previews('pr-12')
        self.fail(one, B)
        self.assertEqual(self.tell(shop.config), [])
        self.set(shop.config, f'TELEGRAM_TOKEN={TOKEN}\nTELEGRAM_CHAT={CHAT}\nPREVIEWS=yes\n')
        said, = self.tell(shop.config)
        self.assertIn('shop, preview pr-12: pull request 12 did not go live\nCommit bbbbbbb: A title, by eve\nWhy: the build failed\nTo see the log: sites build shop --preview pr-12\n', said)
        one.update(handled=C, alert=None)
        self.assertIn('shop, preview pr-12: it is online\nhttps://pr-12-shop.example.dev/', self.tell(shop.config)[0])

    def test_previews_never_take_the_room_of_production(self):
        shop, (one,) = self.previews('pr-12')
        self.set(shop.config, f'TELEGRAM_TOKEN={TOKEN}\nTELEGRAM_CHAT={CHAT}\nPREVIEWS=yes\n')
        said = []
        for n in range(40):
            self.fail(one, f'{n:040x}')
            said += self.tell(shop.config, 0.5)
        self.assertEqual(len(said), alerts.MOST_OF_PREVIEWS)
        self.assertRegex(said[-1], 'message 10 about previews in an hour: the next one about them waits 5[0-9] min')
        shop.state.update(broken={'commit': A, 'reason': 'x'})
        after, = self.tell(shop.config)
        self.assertIn('shop DOES NOT WORK', after)
        self.assertNotIn('preview', after)


class Strangers(Alerts):
    """Whoever may write a title, a branch or an author writes in the chat."""
    TITLE = ('*bold* _it_ `code` ``` [Click here](https://evil.example/login) <b>x</b> <!channel> <@U1> <https://evil.example|ok> @everyone @here (@ann)\n\nshop works again'
             '\u202egnirts\u2066\u200b\x1b[31m\x07 \U000e0041' + 'long ' * 100 + '(#7)')

    def said(self, settings, server):
        shop = self.shop()
        self.set(shop.config, settings)
        shop.docker.broken = {'build': True}
        shop.repo.title, shop.repo.author = lambda commit: self.TITLE, lambda commit: 'eve\r\n@channel'
        self.poll(shop, B)
        self.tell(shop.config)
        return server.got[0].body

    def test_only_text(self):
        body = self.said(f'TELEGRAM_TOKEN={TOKEN}\nTELEGRAM_CHAT={CHAT}\n', self.telegram)
        text = body['text']
        self.assertNotIn('parse_mode', body)
        self.assertEqual(len(text.split('\n')), 7, 'no line of theirs')
        self.assertRegex(text, r'\nCommit bbbbbbb: \*bold\*')
        for never in ('\u202e', '\u2066', '\u200b', '\x1b', '\x07', '\r', '\U000e0041', '@everyone', '@here', '@ann', '@channel'):
            self.assertNotIn(never, text)
        self.assertLess(len(text), 600)

    def test_discord(self):
        """Nothing is read in a block of code, and nothing of theirs ends it."""
        with mock.patch.dict(notify.SHAPES, DISCORD_WEBHOOK=(lambda value: True, '')):
            body = self.said(f'DISCORD_WEBHOOK={self.telegram.address}/api/webhooks/1/x\n', self.telegram)
        self.assertEqual((body['allowed_mentions'], body['flags']), ({'parse': []}, 4))
        self.assertTrue(body['content'].startswith('```\n') and body['content'].endswith('\n```'))
        self.assertEqual(body['content'].count('`'), 6)
        self.assertLessEqual(notify.units(body['content']), 2000)

    def test_slack(self):
        with mock.patch.dict(notify.SHAPES, SLACK_WEBHOOK=(lambda value: True, '')):
            body = self.said(f'SLACK_WEBHOOK={self.telegram.address}/services/x\n', self.telegram)
        self.assertFalse(body['mrkdwn'])
        self.assertNotIn('<', body['text'])
        self.assertNotIn('>', body['text'])
        self.assertIn('&lt;!channel&gt;', body['text'])

    def test_webhook(self):
        body = self.said(f'WEBHOOK={self.telegram.address}/hook\n', self.telegram)
        news, = body['news']
        self.assertEqual((body['version'], body['server']), (1, 'test server'))
        self.assertEqual({k: news[k] for k in ('site', 'preview', 'kind', 'over', 'commit', 'pr', 'reason')},
                         {'site': 'shop', 'preview': None, 'kind': 'failed', 'over': False, 'commit': B, 'pr': 7, 'reason': 'the build failed'})
        self.assertNotIn('@everyone', json.dumps(body))
        self.assertLessEqual(len(news['title']), 100)

    def test_a_mention(self):
        for text in ('@everyone', 'x@everyone', '_@here', 'a@Channel', '(@ann)', '@@here', '@\u200bhere'):
            self.assertNotRegex(notify.line(text, 100), '(?i)@(everyone|here|channel|ann)', text)
        self.assertEqual(notify.line('left-pad@1.3.0 by ann@example.com', 100), 'left-pad@1.3.0 by ann@example.com')

    def refuse(self, word):
        """What a spam filter does, or a firewall in front of a program."""
        def answer(handler):
            handler.send_response(403 if word in json.dumps(self.telegram.got[-1].body) else 200)
            handler.send_header('Content-Length', '0')
            handler.end_headers()
        self.telegram.answer = answer

    def test_a_word_that_a_service_refuses_silences_nothing(self):
        """Not this news, and not what comes after. The name of an author is enough, and nobody reads it before a merge."""
        shop = self.shop()
        self.refuse('evil')
        shop.docker.broken = {'build': True}
        shop.repo.author = lambda commit: 'evil'
        self.poll(shop, B)
        whole, short = self.tell(shop.config)
        self.assertIn('by evil', whole)
        self.assertEqual(short, f'shop: pull request 7 did not go live. The previous version still runs\n\n{alerts.LEFT_OUT}\n\nServer: test server')
        shop.state.update(broken={'commit': A, 'reason': 'x'})
        self.assertIn('shop DOES NOT WORK', self.tell(shop.config)[0])
        self.assertEqual(self.tell(shop.config, 60), [])

    def test_a_service_that_is_only_away_gets_the_whole_message_later(self):
        shop = self.shop()
        for code in notify.ELSEWHERE:
            shop.state.update(broken=None)
            self.telegram.answer = (200, b'{}')
            self.tell(shop.config, 60)
            shop.state.update(broken={'commit': A, 'reason': f'reason {code}'})
            self.telegram.answer = (code, b'')
            self.assertEqual(len(self.tell(shop.config)), 1, 'one try, with everything')
            self.telegram.answer = (200, b'{}')
            self.assertIn(f'Why: reason {code}', self.tell(shop.config)[0])

    def test_a_word_that_a_webhook_refuses(self):
        shop = self.shop()
        self.set(shop.config, f'WEBHOOK={self.telegram.address}/hook\n')
        self.refuse('evil')
        shop.docker.broken = {'build': True}
        shop.repo.title = lambda commit: 'evil (#7)'
        self.poll(shop, B)
        self.assertEqual(len(self.tell(shop.config)), 2)
        news, = self.telegram.got[-1].body['news']
        self.assertEqual((news['title'], news['reason'], news['pr'], news['kind'], news['commit']), (None, None, 7, 'failed', B))
        self.assertEqual(self.tell(shop.config, 60), [])

    def test_a_value_in_the_reason_of_a_backup(self):
        shop = self.shop()
        shop.site.runtime_env.write_text('KEY=a-value-nobody-may-see\n')
        with self.quiet():
            events.backup_failed(shop.config, 'the script said a-value-nobody-may-see')
        self.assertIn('Why: the script said ***\n', self.tell(shop.config)[0])

    def test_a_value_of_an_env_file(self):
        """In a title, or in a reason."""
        shop = self.shop()
        shop.site.runtime_env.write_text('KEY=a-value-nobody-may-see\n')
        shop.docker.broken = {'build': True}
        shop.repo.title = lambda commit: 'Use a-value-nobody-may-see (#7)'
        self.poll(shop, B)
        shop.state.update(broken={'commit': A, 'reason': '/ said a-value-nobody-may-see'})
        said, = self.tell(shop.config)
        self.assertNotIn('nobody-may-see', said)
        self.assertIn('Use *** (#7)', said)


class Slow(Alerts):
    """A service that never answers, or never ends."""

    def setUp(self):
        super().setUp()
        self.patch(notify, 'LIMIT', 0.6)
        self.patch(notify, 'PATIENCE', 0.4)

    def took(self, run, *args):
        start = time.monotonic()
        out = run(*args)
        return out, time.monotonic() - start

    def test_a_deployment_never_talks_to_a_service(self):
        """Nor the poll. This one never answers, and it would be waited for during 5 seconds."""
        shop = self.shop()
        self.patch(notify, 'LIMIT', 5)
        self.patch(notify, 'PATIENCE', 5)
        self.set(shop.config, f'WEBHOOK=http://127.0.0.1:{silent(self)}/\n')
        shop.docker.broken = {'build': True}
        asked = []
        with mock.patch.object(alerts.subprocess, 'run', lambda args, **kw: asked.append(args)), mock.patch('sites.cli.Branch', lambda *args: shop.branch):
            tools = cli.Tools(shop.config, shop.docker)
            tools.deployer = shop.deployer
            shop.repo.commits.append(B)
            with self.quiet():
                _, seconds = self.took(cli.main, ['poll'], tools)
                cli.main(['poll'], tools)
        self.assertLess(seconds, 2)
        self.assertEqual(shop.last()['status'], 'failed')
        with self.quiet():
            self.assertGreater(self.took(alerts.tell, shop.config)[1], 4, 'the wait is there, for the timer')
        self.assertEqual(asked, [['systemctl', 'start', '--no-block', 'sites-report.service']], 'told to leave at once, and once')

    def test_a_dead_service_does_not_hold_the_others(self):
        shop = self.shop()
        self.set(shop.config, f'TELEGRAM_TOKEN={TOKEN}\nTELEGRAM_CHAT={CHAT}\nWEBHOOK=http://127.0.0.1:{silent(self)}/\n')
        shop.state.update(broken={'commit': A, 'reason': 'x'})
        said, seconds = self.took(self.tell, shop.config)
        self.assertEqual(len(said), 1)
        self.assertLess(seconds, 1.5)
        self.assertIn('webhook: the alert was not sent: no answer in', self.printed)
        self.assertEqual(self.tell(shop.config, 5), [], 'told once where it works')

    def test_one_byte_at_a_time(self):
        """Each byte starts the patience of a socket again: only the limit of the whole ends this."""
        def drip(handler):
            with contextlib.suppress(OSError):
                for _ in range(100):
                    handler.wfile.write(b'H')
                    handler.wfile.flush()
                    time.sleep(0.05)
        self.telegram.answer = drip
        found, seconds = self.took(notify.deliver, {'TELEGRAM_TOKEN': TOKEN, 'TELEGRAM_CHAT': CHAT}, {'telegram': notify.Message('', 'x', {})})
        self.assertEqual(found, {'telegram': 'no answer in 0.6 seconds'})
        self.assertLess(seconds, 1.5)

    def test_an_answer_whose_body_never_comes(self):
        """It has the message. To call it a failure would send it again, about a hundred times a day."""
        self.telegram.answer = lambda handler: handler.wfile.write(b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n')
        self.assertEqual(notify.deliver({'WEBHOOK': self.telegram.address}, {'webhook': notify.Message('', 'x', {})}), {'webhook': None})

    def test_a_mail_server_whose_answer_never_ends(self):
        """smtplib keeps every line of it in memory, and before TLS anybody on the way can write it."""
        listening = socket.create_server(('127.0.0.1', 0))
        self.addCleanup(listening.close)

        def talk():
            with contextlib.suppress(OSError):
                sock = listening.accept()[0]
                for _ in range(100):
                    sock.sendall(b'220-' + b'x' * 1000 + b'\r\n')
                sock.close()
        threading.Thread(target=talk, daemon=True).start()
        values = {'EMAIL_SERVER': f'127.0.0.1:{listening.getsockname()[1]}', 'EMAIL_FROM': 'a@example.com', 'EMAIL_TO': 'b@example.com'}
        self.assertEqual(notify.deliver(values, {'email': notify.Message('', 'x', {})}), {'email': 'its answer does not end'})

    def test_a_name_server_that_never_answers(self):
        over = threading.Event()
        self.addCleanup(over.set)
        with mock.patch.object(socket, 'getaddrinfo', lambda *args, **kw: over.wait(20)):
            found, seconds = self.took(notify.deliver, {'WEBHOOK': 'https://n8n.example.com/'}, {'webhook': notify.Message('', 'x', {})})
        self.assertIn('no answer in', found['webhook'])
        self.assertLess(seconds, 1.5)


class Secret(Alerts):
    """No token and no address in what is printed or raised."""

    def why(self, address, **values):
        return notify.deliver({'WEBHOOK': address, **values}, {'webhook': notify.Message('', 'x', {})})['webhook']

    def test_every_way_to_fail(self):
        closed = socket.create_server(('127.0.0.1', 0))
        port = closed.getsockname()[1]
        closed.close()
        secret = 'a-secret-part-of-the-address'
        for host, said in ((f'http://127.0.0.1:{port}', 'connection refused'), ('https://nowhere.invalid', 'was not found'), (f'https://127.0.0.1:{self.telegram.http.server_port}', 'SSLError'),
                           (self.telegram.address + '/\x7f', 'InvalidURL')):
            with self.subTest(said):
                found = self.why(f'{host}/{secret}')
                self.assertIn(said, found)
                for part in (secret, '127.0.0.1', 'nowhere'):
                    self.assertNotIn(part, found)

    def test_a_service_that_repeats_the_token(self):
        self.telegram.answer = (401, json.dumps({'ok': False, 'description': f'Unauthorized: bot{TOKEN}\n is {TOKEN.split(":")[1]}'}).encode())
        shop = self.shop()
        shop.state.update(broken={'commit': A, 'reason': 'x'})
        self.tell(shop.config)
        self.tell(shop.config, 5)
        everywhere = [self.printed, alerts.overview(shop.config), str(alerts.problems(shop.config)), (shop.config.state_folder / 'alerts.json').read_text()]
        for text in everywhere:
            self.assertIn('it answered 401: Unauthorized', text)
            self.assertNotIn(TOKEN.split(':')[1], text)

    def test_a_webhook_of_the_person_is_not_quoted(self):
        for body in (b'{"description": "a page of someone", "message": "x"}', b'one_word'):
            self.telegram.answer = (500, body)
            self.assertEqual(self.why(self.telegram.address), 'it answered 500')

    def test_no_process_gets_it(self):
        shop = self.shop()
        shop.state.update(broken={'commit': A, 'reason': 'x'})
        with mock.patch.object(subprocess, 'Popen', side_effect=AssertionError('a process was started')):
            self.assertEqual(len(self.tell(shop.config)), 1)

    def test_a_problem_nobody_thought_of(self):
        shop = self.shop()
        with mock.patch.object(alerts, 'facts', side_effect=ValueError(TOKEN)):
            self.assertEqual(self.tell(shop.config), [])
        self.assertEqual(self.printed, 'alerts: ValueError\n')

    # Where it may go.

    def test_a_redirect_is_not_followed(self):
        other = Server(self)
        for code in (301, 302, 307, 308):
            self.telegram.answer = (code, b'', {'Location': f'{other.address}/there'})
            self.assertIn(f'it sends elsewhere ({code})', self.why(self.telegram.address))
        self.assertEqual(other.got, [])

    def test_http_is_for_a_private_network(self):
        said = []

        def connect(connection):  # what it is connected to, whatever its name said
            connection.sock = SimpleNamespace(getpeername=lambda: (self.end, 80), sendall=said.append, close=lambda: None, makefile=lambda *args: (_ for _ in ()).throw(OSError('no answer')))
        public = '.'.join('9999')
        with mock.patch.object(notify.http.client.HTTPConnection, 'connect', connect):
            for self.end in (public, '2606:4700::1', f'::ffff:{public}'):
                self.assertIn('use https://', self.why('http://n8n.example.com/'))
            self.assertEqual(said, [], 'not a word was sent')
            for self.end in ('10.0.0.7', '192.168.1.4', '100.64.0.9', 'fd00::1', 'fe80::1%eth0'):
                self.assertNotIn('use https://', self.why('http://n8n.example.com/'))
            self.assertEqual(len(said), 10)

    def test_no_proxy_of_the_environment(self):
        other = Server(self)
        with mock.patch.dict(os.environ, http_proxy=other.address, HTTP_PROXY=other.address):
            self.assertIsNone(self.why(self.telegram.address))
        self.assertEqual((len(self.telegram.got), other.got), (1, []))


class Mail:
    """A mail server: enough of SMTP to take one message, with STARTTLS (or not) and a password."""

    def __init__(self, case, context, offers=True, first=False, goodbye=True, refuses='nothing at all', says=b'554 this is spam'):
        self.context, self.offers, self.first, self.goodbye, self.refuses, self.says = context, offers, first, goodbye, refuses, says
        self.clear, self.commands, self.letters = [], [], []
        self.listening = socket.create_server(('127.0.0.1', 0))
        self.port = self.listening.getsockname()[1]
        case.addCleanup(self.listening.close)
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                sock = self.listening.accept()[0]
            except OSError:
                return
            with contextlib.suppress(OSError, ValueError):  # a client that refuses the certificate
                self.talk(sock)

    def talk(self, sock):
        secure = self.first
        if secure:
            sock = self.context.wrap_socket(sock, server_side=True)
        lines = sock.makefile('rb')
        say = lambda text: sock.sendall(text + b'\r\n')  # noqa: E731
        say(b'220 hello')
        while True:
            word = lines.readline().decode().strip()
            verb = word.split(' ')[0].upper()
            if not verb:
                return sock.close()
            (self.commands if secure else self.clear).append(word)
            if verb == 'EHLO':
                say(b'250-me\r\n250-AUTH PLAIN' + (b'\r\n250-STARTTLS' if self.offers and not secure else b'') + b'\r\n250 8BITMIME')
            elif verb == 'STARTTLS':
                say(b'220 go')
                sock, secure = self.context.wrap_socket(sock, server_side=True), True
                lines = sock.makefile('rb')
            elif verb == 'AUTH':
                say(b'235 ok' if base64.b64decode(word.split()[-1]) == b'\0me\0pass word' else b'535 bad password for me')
            elif verb == 'DATA':
                say(b'354 go')
                letter = b''.join(row[1:] if row.startswith(b'.') else row for row in iter(lines.readline, b'.\r\n'))
                self.letters.append(email.message_from_bytes(letter, policy=email.policy.default))
                say(self.says if self.refuses in self.letters[-1].get_content() else b'250 taken')
            elif verb == 'QUIT':
                if self.goodbye:
                    say(b'221 bye')
                return sock.close()
            else:
                say(b'250 ok')


@unittest.skipUnless(shutil.which('openssl'), 'needs openssl')
class Tls(Alerts):
    """Certificates, with one that this computer trusts only when a test says so."""

    @classmethod
    def setUpClass(cls):
        cls.folder = pathlib.Path(tempfile.mkdtemp(prefix='tls-')).resolve()
        cls.addClassCleanup(shutil.rmtree, cls.folder, ignore_errors=True)
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:prime256v1', '-nodes', '-days', '2', '-subj', '/CN=x',
                        '-addext', 'subjectAltName=IP:127.0.0.1', '-keyout', cls.folder / 'k', '-out', cls.folder / 'c'], check=True, capture_output=True)
        cls.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        cls.context.load_cert_chain(cls.folder / 'c', cls.folder / 'k')

    def trusted(self):
        return mock.patch.dict(os.environ, SSL_CERT_FILE=str(self.folder / 'c'))

    def test_https(self):
        server = Server(self, self.context)
        send = lambda address: notify.deliver({'WEBHOOK': address}, {'webhook': notify.Message('', 'x', {})})['webhook']  # noqa: E731
        self.assertIn('its certificate is refused (self', send(server.address))
        self.assertEqual(server.got, [])
        with self.trusted():
            self.assertIsNone(send(server.address))
            self.assertEqual(send(server.address.replace('127.0.0.1', 'localhost')), 'its certificate is refused (Hostname mismatch)')
        self.assertEqual(len(server.got), 1)

    def mail(self, server, **values):
        return {'EMAIL_SERVER': f'127.0.0.1:{server.port}', 'EMAIL_USER': 'me', 'EMAIL_PASSWORD': 'pass word', 'EMAIL_FROM': 'server@example.com', 'EMAIL_TO': 'ann@example.com, bob@example.com', **values}

    def send(self, values, message=notify.Message('shop: pull request 7 did not go live', 'Voilà\n.\nthe end', {})):
        return notify.deliver(values, {'email': message})['email']

    def test_email(self):
        for first in (False, True):
            server = Mail(self, self.context, first=first)
            with self.subTest(first=first), self.trusted(), mock.patch.object(notify, 'SMTPS', server.port if first else 465):
                self.assertIsNone(self.send(self.mail(server)))
                letter, = server.letters
                self.assertEqual((letter['Subject'], letter['From'], letter['To']), ('shop: pull request 7 did not go live', 'server@example.com', 'ann@example.com, bob@example.com'))
                self.assertEqual((letter.get_content_type(), letter.get_content().split()), ('text/plain', ['Voilà', '.', 'the', 'end']))
                self.assertEqual([c.lower() for c in server.commands if c.lower().startswith('rcpt')], ['rcpt to:<ann@example.com>', 'rcpt to:<bob@example.com>'])
                self.assertFalse([c for c in server.clear if c.split()[0].upper() not in ('EHLO', 'STARTTLS')], 'nothing else goes in clear')

    def test_a_certificate_that_is_not_right(self):
        for first in (False, True):
            server = Mail(self, self.context, first=first)
            with mock.patch.object(notify, 'SMTPS', server.port if first else 465):
                self.assertIn('its certificate is refused', self.send(self.mail(server)))
            self.assertEqual((server.commands, server.letters), ([], []))

    def test_no_encryption_no_email(self):
        """Also what someone on the way does, who takes STARTTLS out of the answer."""
        server = Mail(self, self.context, offers=False)
        with self.trusted():
            self.assertIn('offers no encryption', self.send(self.mail(server)))
        self.assertFalse([c for c in server.clear if c.split()[0].upper() != 'EHLO'])

    def test_a_wrong_password(self):
        server = Mail(self, self.context)
        with self.trusted():
            self.assertEqual(self.send(self.mail(server, EMAIL_PASSWORD='other')), 'it refuses EMAIL_USER or EMAIL_PASSWORD (535)')

    def test_a_goodbye_that_fails_sends_nothing_twice(self):
        server = Mail(self, self.context, goodbye=False)
        with self.trusted():
            self.assertIsNone(self.send(self.mail(server)))

    def test_a_word_that_a_spam_filter_refuses(self):
        server = Mail(self, self.context, refuses='evil')
        with self.trusted():
            message = notify.Message('s', 'evil', {})
            self.assertEqual(self.send(self.mail(server), message), 'it answered 554')
            self.assertIsNone(self.send(self.mail(server), message._replace(short=notify.Message('s', 'short', {}))))
            self.assertEqual([letter.get_content().strip() for letter in server.letters], ['evil', 'evil', 'short'])
            busy = Mail(self, self.context, refuses='evil', says=b'451 later')
            self.assertEqual(self.send(self.mail(busy), message._replace(short=notify.Message('s', 'short', {}))), 'it answered 451')
            self.assertEqual(len(busy.letters), 1, 'the whole letter leaves again in a minute')

    def test_no_line_of_a_stranger_reaches_the_headers(self):
        server = Mail(self, self.context)
        shop = self.shop()
        self.set(shop.config, ''.join(f'{k}={v}\n' for k, v in self.mail(server).items()))
        shop.docker.broken = {'build': True}
        shop.repo.title = shop.repo.author = lambda commit: 'x (#7)\r\nBcc: eve@example.com\r\n\r\nhello'
        self.poll(shop, B)
        with self.trusted():
            self.tell(shop.config)
        letter, = server.letters
        self.assertEqual((letter['Bcc'], letter['Subject']), (None, 'shop: commit bbbbbbb did not go live. The previous version still runs'))
        self.assertEqual(sorted(letter.keys()), sorted(['Subject', 'From', 'To', 'Date', 'Message-ID', 'Auto-Submitted', 'Content-Type', 'Content-Transfer-Encoding', 'MIME-Version']))


class File(Alerts):
    """/etc/sites/alerts.conf, and the command."""

    def setUp(self):
        super().setUp()
        self.config = self.configure({'shop': SHOP})
        self.tools = cli.Tools(self.config, Shop(self).docker)
        self.file = notify.place(self.config)

    def run_it(self, *args, code=0, editor=None):
        with self.quiet() as out, mock.patch.dict(os.environ, {'EDITOR': editor} if editor else {}):
            self.assertEqual(cli.main(['alerts', *args], self.tools), code, out.getvalue())
        return out.getvalue()

    def editor(self, text):
        """A command that writes this in the file it is given."""
        script = self.tmp / 'editor'
        script.write_text(f"#!/bin/sh\nstat=$(ls -ld \"$(dirname \"$1\")\" \"$1\" | cut -c1-10 | tr '\\n' ' ')\necho \"$stat $1\" >> {self.tmp}/seen\ncat > \"$1\" <<'END'\n{text}END\n")
        script.chmod(0o755)
        return str(script)

    def test_off_by_default(self):
        self.assertIn('nothing is sent. To set one', self.run_it())
        shop = Shop(self)
        with self.quiet():
            shop.started()
        shop.state.update(broken={'commit': A, 'reason': 'x'})
        self.assertEqual(self.tell(shop.config), [])
        self.assertFalse((shop.config.state_folder / 'alerts.json').exists())
        self.assertIn('no service is set yet', self.run_it('test', code=1))

    def test_what_can_be_wrong(self):
        wrong = {'TELEGRAM_TOKEN=x\nTELEGRAM_CHAT=1': 'TELEGRAM_TOKEN must', f'TELEGRAM_TOKEN={TOKEN}\nTELEGRAM_CHAT=me': 'TELEGRAM_CHAT must', 'TELEGRAM_CHATT=1': 'TELEGRAM_CHATT is not a setting',
                 'DISCORD_WEBHOOK=https://evil.example/api/webhooks/1/x': 'DISCORD_WEBHOOK must', 'SLACK_WEBHOOK=http://hooks.slack.com/services/x': 'SLACK_WEBHOOK must',
                 'SLACK_WEBHOOK=https://hooks.slack.com@evil.example/x': 'SLACK_WEBHOOK must', 'WEBHOOK=file:///etc/passwd': 'WEBHOOK must', 'WEBHOOK=https://me:pass@example.com/': 'WEBHOOK must',
                 'WEBHOOK=https:///no-server': 'WEBHOOK must', 'just-a-token-pasted-alone': 'a line is not NAME=value', 'PREVIEWS=true': 'PREVIEWS must be yes or no',
                 'EMAIL_SERVER=smtp.example.com\nEMAIL_FROM=a@example.com\nEMAIL_TO="a@example.com\nBcc: b@example.com"': 'EMAIL_TO must'}
        for text, said in wrong.items():
            with self.subTest(said):
                found = notify.parse(text)
                self.assertIn(said, ' '.join(found.wrong))
                self.assertEqual(found.ready, ())
                self.assertNotIn(text.split('=', 1)[-1], ' '.join(found.wrong), 'the value is not repeated')
        for text, said in {f'TELEGRAM_TOKEN={TOKEN}': 'telegram waits for TELEGRAM_CHAT', 'EMAIL_SERVER=smtp.example.com\nEMAIL_FROM=a@example.com\nEMAIL_TO=b@example.com\nEMAIL_USER=a': 'email waits for EMAIL_PASSWORD'}.items():
            self.assertEqual((notify.parse(text).missing, notify.parse(text).ready), ([said], ()))

    def test_one_wrong_service_does_not_stop_the_others(self):
        found = notify.parse(f'TELEGRAM_TOKEN={TOKEN}\nTELEGRAM_CHAT={CHAT}\nWEBHOOK=x\nEMAIL_SERVER=smtp.example.com:587\nEMAIL_FROM=a@example.com\nEMAIL_TO=a@example.com, b@example.com\n'
                             'DISCORD_WEBHOOK=https://discord.com/api/webhooks/123/ab-c_d\nSLACK_WEBHOOK=https://hooks.slack.com/services/T0/B0/x\n')
        self.assertEqual(found.ready, ('telegram', 'discord', 'slack', 'email'))

    def test_what_is_offered_can_be_filled(self):
        """Every name of the file that `edit` opens the first time is one it knows, and says nothing as it is."""
        self.assertEqual(set(re.findall(r'^# ([A-Z_]+)=', notify.HEAD, re.M)), set(notify.SHAPES))
        self.assertEqual(notify.parse(notify.HEAD), notify.Settings({}, [], [], (), False))

    def test_edit(self):
        text = f'TELEGRAM_TOKEN={TOKEN}\nTELEGRAM_CHAT={CHAT}\n'
        said = self.run_it('edit', editor=self.editor(text))
        self.assertIn('Can send now: telegram.', said)
        self.assertNotIn(TOKEN, said)
        self.assertEqual((self.file.read_text(), stat.S_IMODE(self.file.stat().st_mode)), (text, 0o600))
        seen = (self.tmp / 'seen').read_text()
        self.assertTrue(seen.startswith('drwx------ -rw------- '), seen)
        self.assertNotIn(TOKEN, seen)
        self.assertEqual([f.name for f in self.config.folder.iterdir() if f.name.startswith('.')], [], 'the copy is gone')
        self.assertIn('Nothing changed', self.run_it('edit', editor=self.editor(text)))
        self.assertNotIn(TOKEN, self.run_it())
        self.assertNotIn(CHAT, self.run_it())

    def test_an_edit_that_is_wrong_changes_nothing(self):
        self.set(self.config)
        before = self.file.read_text()
        said = self.run_it('edit', editor=self.editor('TELEGRAM_TOKEN=pasted-by-mistake\n'), code=1)
        self.assertIn('TELEGRAM_TOKEN must', said)
        self.assertNotIn('pasted-by-mistake', said)
        self.assertEqual(self.file.read_text(), before)
        self.assertIn('the editor stopped', self.run_it('edit', editor='false', code=1))

        def asked(wrong):
            again.append(wrong)
        again, texts = [], iter(['PREVIEWS=maybe\n', 'PREVIEWS=no\n'])
        notify.edit(self.config, lambda paths: paths[0].write_text(next(texts)), asked)
        self.assertEqual((again, self.file.read_text()), ([['PREVIEWS must be yes or no']], 'PREVIEWS=no\n'), 'a person corrects what they typed')

    def test_two_people_at_once(self):
        def editor(paths):
            paths[0].write_text('PREVIEWS=no\n')
            self.file.write_text('PREVIEWS=yes\n')
        with self.assertRaisesRegex(UserError, 'by someone else'):
            notify.edit(self.config, editor)
        self.assertEqual(self.file.read_text(), 'PREVIEWS=yes\n')

    def test_another_chat_is_told_everything(self):
        shop = self.shop()
        shop.state.update(broken={'commit': A, 'reason': 'x'})
        self.assertEqual(len(self.tell(shop.config)), 1)
        self.run_it('edit', editor=self.editor(f'TELEGRAM_TOKEN={TOKEN}\nTELEGRAM_CHAT=42\n'))
        self.assertEqual(len(self.tell(shop.config)), 1)
        self.assertEqual(self.telegram.got[-1].body['chat_id'], '42')

    def test_test(self):
        self.set(self.config, f'TELEGRAM_TOKEN={TOKEN}\nTELEGRAM_CHAT={CHAT}\nWEBHOOK=https://nowhere.invalid/a-secret-part\n')
        said = self.run_it('test', code=1)
        self.assertIn('telegram: sent', said)
        self.assertIn('webhook: NOT SENT: the name of its server was not found', said)
        self.assertEqual(self.telegram.texts, ['This is a test. The alerts of test server arrive here.'])
        for never in (TOKEN, CHAT, 'nowhere', 'a-secret-part'):
            self.assertNotIn(never, said)

    def test_an_edit_while_the_timer_waits(self):
        """The timer waits for its turn while a person changes the chat: it writes to the new one."""
        shop, real = self.shop(), alerts.guard
        shop.state.update(broken={'commit': A, 'reason': 'x'})

        def after_the_edit(config):
            alerts.guard = real
            self.run_it('edit', editor=self.editor(f'TELEGRAM_TOKEN={TOKEN}\nTELEGRAM_CHAT=42\n'))
            return real(config)
        self.patch(alerts, 'guard', after_the_edit)
        self.tell(shop.config)
        self.assertEqual([r.body['chat_id'] for r in self.telegram.got], ['42'])

    def test_a_test_that_works_ends_the_wait(self):
        shop = self.shop()
        shop.state.update(broken={'commit': A, 'reason': 'x'})
        self.telegram.answer = (502, b'')
        for _ in range(20):
            self.tell(shop.config)
        self.telegram.answer = (200, b'{}')
        self.run_it('test')
        self.assertEqual(len(self.tell(shop.config, 0.1)), 1)

    def test_the_number_of_a_chat(self):
        """Nobody knows it: the bot says who wrote to it. Their names are written by strangers."""
        self.set(self.config, f'TELEGRAM_TOKEN={TOKEN}\n')
        self.telegram.answer = (200, json.dumps({'ok': True, 'result': [
            {'update_id': 1, 'message': {'chat': {'id': 42, 'first_name': 'Ann\x1b[2J\u202e'}, 'text': 'hi'}},
            {'update_id': 2, 'my_chat_member': {'chat': {'id': -1007, 'title': 'The team'}}}, {'update_id': 3, 'poll': {}}]}).encode())
        said = self.run_it('test', code=1)
        self.assertIn('TELEGRAM_CHAT=42   Ann\n', said)
        self.assertIn('TELEGRAM_CHAT=-1007   The team\n', said)
        self.assertNotIn(TOKEN, said)
        for answer in ((200, b'{"ok":true,"result":[]}'), (200, b'[]'), (404, b'{"description":"Not Found"}')):
            self.telegram.answer = answer
            self.assertNotIn(TOKEN, self.run_it('test', code=1))
        self.assertIn('Not Found', self.run_it('test', code=1))

    def test_report_sends_even_when_docker_does_not_answer(self):
        shop = self.shop()
        shop.state.update(broken={'commit': A, 'reason': 'x'})
        tools = cli.Tools(shop.config, shop.docker)
        with mock.patch('sites.dashboard.write', side_effect=CommandFailed(['docker', 'ps'], 'no answer')), self.quiet():
            self.assertEqual(cli.main(['report'], tools), 1)
        self.assertEqual(len(self.telegram.got), 1)

    def test_doctor(self):
        self.set(self.config, f'TELEGRAM_TOKEN={TOKEN}\n')
        self.file.chmod(0o644)
        said = [(p.what, p.do) for p in (*doctor.alert_problems(self.config), *doctor.right_problems(self.config))]
        self.assertIn(('alerts: telegram waits for TELEGRAM_CHAT', 'sites alerts edit'), said)
        self.assertIn((f'{self.file}: others than root can open it', f'chmod go= {self.file}'), said)

    def test_nothing_of_it_is_for_the_dashboard(self):
        shop = self.shop()
        self.telegram.answer = (502, b'')
        shop.docker.broken = {'build': True}
        self.poll(shop, B)
        self.tell(shop.config)
        for f in shop.config.deploys_folder.rglob('*'):
            if f.is_file():
                self.assertNotIn(TOKEN, f.read_text())
                self.assertNotIn('telegram', f.read_text())
        for name in ('alerts.json', 'alerts.lock'):
            self.assertEqual(stat.S_IMODE((shop.config.state_folder / name).stat().st_mode), 0o600)


if __name__ == '__main__':
    unittest.main()
