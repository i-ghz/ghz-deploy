"""What is hidden in a build log before anyone can read it."""
import base64
import json
import re
import stat
import threading
import time
import unittest
from unittest import mock
from urllib.parse import quote

from support import Case
from sites import logs


class Clean(Case):
    def test_every_shape_of_a_value(self):
        value = 'p@ss "word"/\u00e9+key='
        for shape in (value, quote(value, safe=''), json.dumps(value), json.dumps(value, ensure_ascii=False), base64.b64encode(value.encode()).decode()):
            text = logs.clean(f'before {shape} after', {value})
            self.assertEqual((text.count('***'), 'word' in text), (1, False), shape)

    def test_a_value_inside_what_was_encoded(self):
        """As in the header of a password (user:value), with a line break after it, or in the address that a browser makes."""
        for value in ('my_live_51HxYz', 'my_live_51HxYzV', 'my_live_51HxYzVe', '\u00ff\u00fe\u00ffpass?>>word'):
            for before in ('', 'a', 'me', 'user:'):
                for after in ('', '\n', ' and more'):
                    for encode in (base64.b64encode, base64.urlsafe_b64encode):
                        whole = encode((before + value + after).encode()).decode()
                        left = logs.clean(f'Basic {whole}.', {value})
                        self.assertIn('***', left)
                        self.assertLess(len(left) - len('Basic ***.'), len(whole) - len(value), 'only the text around it is left')
        for shape in ('p%40ss!w%20rd', 'p%40ss%21w+rd'):  # encodeURIComponent, URLSearchParams
            self.assertEqual(logs.clean(f'?key={shape}&x', {'p@ss!w rd'}), '?key=***&x')

    def test_the_password_inside_an_address(self):
        text = logs.clean('connecting as admin with s3cr%40t, that is s3cr@t', {'postgres://admin:s3cr%40t@db.example.com/shop'})
        self.assertEqual(text, 'connecting as admin with ***, that is ***')

    def test_the_json_of_each_language(self):
        value = 'aB/3+d&e<f>\'g"h=é'
        for printed in (r"""aB\/3+d&e<f>'g\"h=\u00e9""", r"""aB/3+d\u0026e\u003cf\u003e'g\"h=é""", r"""aB/3+d\u0026e\u003cf\u003e\u0027g\"h\u003dé""",
                        r"""aB/3\u002Bd\u0026e\u003Cf\u003E\u0027g\u0022h=\u00E9"""):  # PHP, Go, Java, .NET
            self.assertEqual(logs.clean(f'{{"key":"{printed}"}}', {value}), '{"key":"***"}')
        self.assertEqual(logs.clean('?key=aB%2f3%2bd', {'aB/3+d'}), '?key=***')

    def test_the_password_of_an_address_in_a_header(self):
        printed = base64.b64encode(b'app:S3cret-Passw0rd').decode()
        self.assertNotIn(printed[8:], logs.clean(f'Authorization: Basic {printed}', {'postgres://app:S3cret-Passw0rd@db/shop'}))

    def test_one_line_of_a_key_on_several_lines(self):
        key = '-----BEGIN KEY-----\nMIIEvQIBADANBg\nkqhkiG9w0BAQEF\n-----END KEY-----'
        self.assertNotIn('kqhkiG9w0BAQEF', logs.clean('error near kqhkiG9w0BAQEF', {key}))

    def test_the_longest_first(self):
        self.assertEqual(logs.clean('secret-long secret', {'secret', 'secret-long'}), '*** ***')

    def test_a_short_value_only_where_it_stands_alone(self):
        self.assertEqual(logs.clean('DEBUG=1 took 11 s, 1.5 MB, x1', {'1'}), 'DEBUG=*** took 11 s, ***.5 MB, x1')

    def test_no_value(self):
        self.assertEqual(logs.clean('hello', set()), 'hello')

    def test_terminal_codes(self):
        self.assertEqual(logs.clean('\x1b[32mok\x1b[0m\r\n\x1b]0;title\x07\x9b2Jx\x08\tend\x00', set()), 'ok\n2Jx\tend')

    def test_a_value_cut_by_colors_is_still_hidden(self):
        self.assertNotIn('verysecret', logs.clean('very\x1b[1msecret', {'verysecret'}))

    def test_only_what_is_in_the_text_is_looked_for(self):
        """Many values are slow to look for all at once. The faster way finds exactly the same."""
        values = {'1', 'true', 'abcdefgh', 'abcdefghij', 'p@ss "word"', 'never there', 'x' * 40}
        text = 'a=1 b=11 true untrue abcdefghi abcdefghij p%40ss%20%22word%22 ' + 'x' * 41
        parts = [re.escape(v) if len(v) >= logs.SHORT else rf'(?<![A-Za-z0-9]){re.escape(v)}(?![A-Za-z0-9])' for v in logs.shapes(values)]
        self.assertEqual(logs.clean(text, values), re.sub('|'.join(parts), '***', text))


class WhileItIsBuilt(Case):
    VALUES = {'verysecret-value', 'secret-long', 'secret', 'abc', 'p\u00e9ch\u00e9-mignon', 'value-verysec', '-----BEGIN KEY-----\nMIIEvQIBADANBg\nshort\n-----END KEY-----'}
    RAW = ('start verysecret-value then very\x1b[1msecret-value\x1b[0m\r\nabc abcd xabc\r\n#12 1.2 secret-lon secret-long secretly\r\n'
           'p\u00e9ch\u00e9-mignon p\u00e9ch\u00e9\n\x1b]0;a title\x07-----BEGIN KEY-----\nMIIEvQIBADANBg\nshort\n-----END KEY-----\n'
           'value-verysecret-value ' + quote('p\u00e9ch\u00e9-mignon') + ' abc')

    def test_cut_anywhere_it_is_the_beginning_of_the_final_log(self):
        """Every byte of the log is, at some moment, the last one written: inside a value, a color, a character, an end of line."""
        final, data = logs.clean(self.RAW, self.VALUES), self.RAW.encode()
        raw, target, shown = self.tmp / 'raw', self.tmp / 'logs/shop/x.log', []
        for end in range(len(data) + 1):
            raw.write_bytes(data[:end])
            logs.Live(raw, target, lambda: self.VALUES).show()
            shown.append(target.read_text())
            self.assertTrue(final.startswith(shown[-1]), f'{data[:end][-30:]} gives {shown[-1][-30:]!r}')
        self.assertGreater(len(set(shown)), 30, 'it grows')
        self.assertGreater(len(shown[-1]), len(final) - 10)
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o644)

    def test_the_start_of_a_value_waits(self):
        for text, wanted in {'a verysec': 'a ', 'a verysecret-value': 'a ', 'a verysecret-value!': 'a ***!', 'a very second': 'a very secon', 'a very second!': 'a very second!', 'x ab': 'x ', 'x abce': 'x abce',
                             'one\r': 'one', 'one\x1b[3': 'one', 'one\x1b': 'one', 'one\x1b]0;tit': 'one'}.items():
            self.assertEqual(logs.clean_so_far(text, {'verysecret-value', 'abc'}), wanted, text)
        self.assertEqual(logs.clean_so_far('hello', set()), 'hello')  # the last "d" of "second" is how the value starts in base64

    def test_a_long_log(self):
        """Only its end is read, and that starts anywhere: half a value at its edge is not shown."""
        raw, target, secret = self.tmp / 'raw', self.tmp / 'x.log', 'A' * 40 + 'B' * 40
        with mock.patch.object(logs, 'WINDOW', 1000):
            for shift in range(0, 100, 9):
                raw.write_text('x' * 5000 + secret + 'y' * (960 - shift) + '\n')
                logs.Live(raw, target, lambda: {secret}).show()
                self.assertNotIn('B', target.read_text())
                self.assertTrue(target.read_text().endswith('yyy\n'))

    def test_it_follows_the_log_until_the_end(self):
        raw, target = self.tmp / 'raw', self.tmp / 'x.log'
        raw.write_text('')
        with mock.patch.object(logs, 'EVERY', 0.02):
            with open(raw, 'w') as f, logs.Live(raw, target, set) as live:
                for word in ('one', 'two'):
                    f.write(f'{word}\n')
                    f.flush()
                    end = time.monotonic() + 20
                    while not (target.exists() and word in target.read_text()) and time.monotonic() < end:
                        time.sleep(0.01)
                    self.assertIn(word, target.read_text())
            self.assertFalse(live.thread.is_alive(), 'nothing can replace the final log any more')

    def test_not_written_again_when_nothing_changed(self):
        raw, target = self.tmp / 'raw', self.tmp / 'x.log'
        raw.write_text('one\n')
        live = logs.Live(raw, target, set)
        live.show()
        target.unlink()
        live.show()
        self.assertFalse(target.exists())

    def test_two_seconds_at_least_and_more_on_a_slow_server(self):
        live, waits, clock = logs.Live(self.tmp / 'raw', self.tmp / 'x.log', set), [], iter([0, 0.05, 10, 11])
        live.over = mock.Mock(wait=lambda pause: waits.append(pause) or len(waits) > 2)
        with mock.patch.object(logs, 'time', mock.Mock(monotonic=lambda: next(clock))):
            live._follow()
        self.assertEqual(waits, [2, 2, 20])

    def test_nothing_here_reaches_the_deployment(self):
        def broken():
            raise OSError(28, 'No space left on device')
        for live in (logs.Live(self.tmp / 'raw', self.tmp / 'x.log', broken), logs.Live(self.tmp / 'raw', self.tmp / 'raw/not/a/folder', set)):
            (self.tmp / 'raw').write_text('x')
            live.show()
            with mock.patch.object(threading.Thread, 'start', side_effect=RuntimeError("can't start new thread")), live:
                pass


class Publish(Case):
    def test_the_end_is_kept_and_the_size_is_exact(self):
        text = logs.cap('first line\n' + '\u00e9' * logs.LIMIT + '\nlast line')
        self.assertLessEqual(len(text.encode()), logs.LIMIT)
        self.assertTrue(text.startswith('[the beginning of this log was cut]\n'))
        self.assertTrue(text.endswith('last line'))
        self.assertEqual(logs.cap('short'), 'short')

    def test_cleaned_before_it_is_cut(self):
        """A secret across the edge of what is kept would otherwise leave its second half."""
        secret = 'A' * 40 + 'B' * 40
        for shift in range(0, 100, 7):
            target = self.tmp / 'logs/shop/x.log'
            logs.publish('x' * 1000 + secret + 'y' * (logs.LIMIT - 36 - shift), target, {secret})
            self.assertNotIn('B', target.read_text())
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o644)

    def test_a_log_without_end(self):
        """Only its end is read."""
        self.addCleanup(setattr, logs, 'READ', logs.READ)
        logs.READ = 1000
        (self.tmp / 'raw').write_bytes(b'a' * 5000 + b'\xff the end')
        self.assertEqual(len(logs.read(self.tmp / 'raw')), 1000)
        self.assertTrue(logs.read(self.tmp / 'raw').endswith(' the end'))


if __name__ == '__main__':
    unittest.main()
