"""The services that bring an alert to a person: Telegram, Discord, Slack, email, a webhook. What is said, and when, is in alerts.py.

Their tokens and addresses are in one file that only root reads, never in config.json. No value of it leaves this module, except to the service it
is for: a problem is told in words of ours, never in those of an exception, which may hold the address that was asked.
"""
import contextlib
import email.message
import email.utils
import http.client
import ipaddress
import json
import os
import pathlib
import re
import smtplib
import socket
import ssl
import sys
import tempfile
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from typing import NamedTuple, Optional
from urllib.parse import urlsplit

from . import envfiles, logs
from .errors import UserError
from .github import Stay
from .shell import printable
from .store import write_text

FILE = 'alerts.conf'  # next to config.json
PATIENCE = 10         # seconds for one answer
LIMIT = 15            # seconds for everything, whatever a service does: PATIENCE starts again at each byte, and a name server has no limit at all
ANSWER = 10_000       # bytes read of an answer that says why
TELEGRAM = 'https://api.telegram.org'
ELSEWHERE = (401, 404, 408, 429, 502, 503, 504)  # answers that say nothing of the message: a wrong token, too many, nobody behind the door
SMTPS = 465           # the port where TLS comes first. On any other one, STARTTLS is asked for

HEAD = '''# Where the alerts of this server go. Fill one service, or several: remove the # and write the value. How: engine/README.md, "Alerts".
# Whoever has one of these values can write in your chat, or send emails as you. Then: sites alerts test

# TELEGRAM_TOKEN=
# TELEGRAM_CHAT=

# DISCORD_WEBHOOK=

# SLACK_WEBHOOK=

# EMAIL_SERVER=smtp.example.com:587
# EMAIL_USER=
# EMAIL_PASSWORD=
# EMAIL_FROM=
# EMAIL_TO=

# A POST with JSON, to a program of yours.
# WEBHOOK=

# Previews say nothing by default: whoever can push a branch could write here.
# PREVIEWS=yes
'''


class NotSent(Exception):
    """Why a message did not leave, without a token or an address."""


class Refused(NotSent):
    """The service said no, and maybe because of what is written in the message."""


class Message(NamedTuple):
    subject: str  # of an email. No word of a stranger is in it
    text: str
    data: dict    # what a webhook gets besides the text
    short: Optional['Message'] = None  # the same without a word of a stranger, for a service that refuses this one


class Settings(NamedTuple):
    values: dict
    wrong: list    # sentences: what cannot be right
    missing: list  # sentences: what a service still waits for
    ready: tuple   # names of the services that can send
    previews: bool


# The file.

def address(value):
    """The address of a webhook. Root chose it, so it may be on a private network. No name or password in front of the server: urllib would not use them."""
    try:
        parts = urlsplit(value)
        return parts.scheme in ('http', 'https') and bool(parts.hostname) and '@' not in parts.netloc and (parts.port is None or parts.port > 0)
    except ValueError:
        return False


def like(pattern):
    return lambda value: re.fullmatch(pattern, value, re.A) is not None


PERSON = r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9.-]{1,200}"
SHAPES = {
    'TELEGRAM_TOKEN': (like(r'[0-9]{3,20}:[\w-]{20,100}'), 'must be what @BotFather gave, numbers, ":" and letters'),
    'TELEGRAM_CHAT': (like(r'-?[0-9]{1,20}|@\w{4,64}'), 'must be the number of a chat, which may start with a dash, or the @name of a public channel'),
    'DISCORD_WEBHOOK': (like(r'https://(?:(?:canary|ptb)\.)?discord(?:app)?\.com/api/webhooks/[0-9]+/[\w-]+(?:\?thread_id=[0-9]+)?'), 'must be the address that Discord gave, https://discord.com/api/webhooks/...'),
    'SLACK_WEBHOOK': (like(r'https://hooks\.slack(?:-gov)?\.com/[\w/-]+'), 'must be the address that Slack gave, https://hooks.slack.com/services/...'),
    'EMAIL_SERVER': (like(r'[A-Za-z0-9.-]{1,200}(?::[0-9]{1,5})?'), 'must be a name and a port, like smtp.example.com:587'),
    'EMAIL_USER': (like(r'[ -~]+'), 'has a character that cannot be sent'),
    'EMAIL_PASSWORD': (like(r'[ -~]+'), 'has a character that cannot be sent'),
    'EMAIL_FROM': (like(PERSON), 'must be one email address'),
    'EMAIL_TO': (like(rf'{PERSON}(?:\s*,\s*{PERSON}){{0,9}}'), 'must be email addresses, 10 at most, with a comma between them'),
    'WEBHOOK': (lambda value: like(r'[!-~]+')(value) and address(value), 'must be a whole address, https://...'),
    'PREVIEWS': (like('yes|no'), 'must be yes or no'),
}
NEEDS = {
    'telegram': ('TELEGRAM_TOKEN', 'TELEGRAM_CHAT'),
    'discord': ('DISCORD_WEBHOOK',),
    'slack': ('SLACK_WEBHOOK',),
    'email': ('EMAIL_SERVER', 'EMAIL_FROM', 'EMAIL_TO'),
    'webhook': ('WEBHOOK',),
}


def parse(text):
    """What the file says. A problem names a setting, never its value, and stops only the service it is about."""
    values, wrong, missing, ready = {}, [], [], []
    for name, raw in envfiles.entries(text):
        value = envfiles.bare(raw)
        if name is None:
            wrong.append('a line is not NAME=value')
        elif name not in SHAPES:
            wrong.append(f'{printable(name)[:60]} is not a setting')
        elif value:
            values[name] = value
    bad = [name for name, value in values.items() if not SHAPES[name][0](value)]
    wrong += [f'{name} {SHAPES[name][1]}' for name in bad]
    for service, needs in NEEDS.items():
        own = [name for name in values if name.startswith(service.upper())]
        if ('EMAIL_USER' in own) != ('EMAIL_PASSWORD' in own):
            needs = (*needs, 'EMAIL_USER', 'EMAIL_PASSWORD')
        left = [name for name in needs if name not in values]
        if own and left:
            missing.append(f'{service} waits for {" and ".join(left)}')
        elif own and not set(own) & set(bad):
            ready.append(service)
    return Settings(values, wrong, missing, tuple(ready), values.get('PREVIEWS') == 'yes')


def place(config):
    return config.folder / FILE


def read(config):
    return parse(envfiles.read(place(config)))


def again(wrong):
    """Asks for another try, so what was typed is not lost."""
    said = f'{"; ".join(wrong)}'
    if not sys.stdin.isatty():
        raise UserError(f'{said}. Nothing was changed')
    input(f'{said}.\nEnter to correct it, Ctrl+C to leave everything as it was: ')


def edit(config, editor=envfiles.open_editor, again=again):
    """Like `sites env edit`: a copy is edited in a folder that only root opens, and takes its place in one move once it can be right.
    Returns the services whose settings changed, or None when nothing did."""
    file = place(config)
    before = envfiles.read(file)
    with tempfile.TemporaryDirectory(dir=config.folder, prefix='.edit-') as folder:  # 0700
        copy = pathlib.Path(folder) / FILE
        write_text(copy, before or HEAD)
        while True:
            editor([copy])
            after = envfiles.read(copy)
            wrong = parse(after).wrong
            if not wrong:
                break
            again(wrong)
    if after in (before, HEAD):
        return None
    if envfiles.read(file) != before:
        raise UserError(f'{file} was changed by someone else meanwhile. Nothing was saved')
    write_text(file, after)
    old, new = parse(before).values, parse(after).values
    own = lambda values, service: {k: v for k, v in values.items() if k.startswith(service.upper())}  # noqa: E731
    return [service for service in NEEDS if own(old, service) != own(new, service)]


# Words.

UNSEEN = {'Cc', 'Cf', 'Co', 'Cs'}  # control, direction and zero width, private, half a character


def line(text, most):
    """What a stranger may have written, as text for a message: one line, cut, without what nobody sees, and without a mention."""
    shown = ''.join(c for c in printable(str(text)) if c.isspace() or unicodedata.category(c) not in UNSEEN)
    shown = re.sub(r'(?<!\w)@(?=\w)|@(?=(?i:everyone|here|channel))', '@ ', ' '.join(shown.split()))  # the second: Discord reads "x@everyone" too
    return shown if len(shown) <= most else shown[:most - 3] + '...'


def units(text):
    """Its length as Telegram and Discord count it: a character outside of the first plane is two."""
    return len(text.encode('utf-16-le', 'replace')) // 2


def secrets(values):
    """What must never be shown: each value, and the parts of an address or of a token."""
    out = {value for name, value in values.items() if name != 'PREVIEWS'}
    return out | {part for value in out for part in re.split(r'[/:?&=,\s]+', value) if len(part) >= 6}


def why(error):
    """A problem in words of ours."""
    reason = getattr(error, 'reason', None)
    e = reason if isinstance(reason, Exception) else error  # what urllib wraps
    if isinstance(e, ssl.SSLCertVerificationError):
        return f'its certificate is refused ({e.verify_message.split(",")[0]})'  # after the comma: the name that was asked
    if isinstance(e, socket.gaierror):
        return 'the name of its server was not found'
    if isinstance(e, TimeoutError):
        return f'no answer in {PATIENCE} seconds'
    if isinstance(e, smtplib.SMTPAuthenticationError):
        return f'it refuses EMAIL_USER or EMAIL_PASSWORD ({e.smtp_code})'
    if isinstance(e, smtplib.SMTPSenderRefused):
        return f'it refuses EMAIL_FROM ({e.smtp_code})'
    if isinstance(e, smtplib.SMTPRecipientsRefused):
        return 'it refuses every address of EMAIL_TO'
    if isinstance(e, smtplib.SMTPResponseException):
        return f'it answered {e.smtp_code}'
    if isinstance(e, (smtplib.SMTPServerDisconnected, http.client.RemoteDisconnected)):
        return 'it closed the connection'
    if isinstance(e, OSError) and e.errno and not isinstance(e, ssl.SSLError):
        return os.strerror(e.errno).lower()
    return type(e).__name__


# Sending.

class InClear(http.client.HTTPConnection):
    """http:// is only for a private network, as nothing hides the message nor its address on the way. The other end is looked at once connected
    and before anything is said: a name that leads somewhere else the second time changes nothing."""

    def connect(self):
        super().connect()
        end = ipaddress.ip_address(self.sock.getpeername()[0].split('%')[0])
        if (getattr(end, 'ipv4_mapped', None) or end).is_global:
            self.close()
            raise NotSent('its address is on the Internet, and http:// would send the message in clear: use https://')


class Private(urllib.request.HTTPHandler):
    def http_open(self, question):
        return self.do_open(InClear, question)


def ask(url, body, words=(), size=0):
    """A POST with JSON. Certificates are checked, a redirect is never followed (the token would go with it), and no proxy is taken from the
    environment: a test by hand goes the same way as the timer. `words`: where a service that we know says why it refuses. Returns `size` bytes
    of the answer: none for a message, which has arrived once the answer starts."""
    opener = urllib.request.build_opener(Stay, Private, urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    question = urllib.request.Request(url, data=json.dumps(body).encode(), headers={'Content-Type': 'application/json', 'User-Agent': 'sites'})
    try:
        with opener.open(question, timeout=PATIENCE) as answer:
            return answer.read(size) if size else b''  # read(0) waits for the first piece of a body sent in pieces
    except urllib.error.HTTPError as e:
        with e:
            if 300 <= e.code < 400:
                raise NotSent(f'it sends elsewhere ({e.code}), and that is never followed: give the last address') from None
            said = reason_in(e.read(ANSWER), words) if words else ''
        raise (NotSent if e.code in ELSEWHERE else Refused)(f'it answered {e.code}{f": {said}" if said else ""}') from None


def reason_in(answer, words):
    """The sentence of a service that refuses: a field of its JSON, or a word alone, as Slack does."""
    text = answer.decode('utf8', 'replace')
    try:
        found = json.loads(text)
        text = next((found[w] for w in words if isinstance(found.get(w), str)), '') if isinstance(found, dict) else ''
    except (ValueError, RecursionError):
        text = text if re.fullmatch(r'\w{3,60}', text.strip(), re.A) else ''
    return line(text, 150)


def telegram(values, message):
    """Without `parse_mode`, a text is only text."""
    ask(f'{TELEGRAM}/bot{values["TELEGRAM_TOKEN"]}/sendMessage',
        {'chat_id': values['TELEGRAM_CHAT'], 'text': message.text, 'link_preview_options': {'is_disabled': True}}, ('description',))


def discord(values, message):
    """Discord always reads Markdown, and "[a link](https://...)" would hide where it leads. In a block of code it reads nothing, and only ``` ends it."""
    text = message.text.replace('`', "'")
    ask(values['DISCORD_WEBHOOK'], {'content': f'```\n{text}\n```', 'allowed_mentions': {'parse': []}, 'flags': 4}, ('message',))


def slack(values, message):
    """<!channel> and <address|words> need a "<": Slack says to write these three characters this way."""
    text = message.text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
    ask(values['SLACK_WEBHOOK'], {'text': text, 'mrkdwn': False, 'unfurl_links': False, 'unfurl_media': False}, ('error',))


def webhook(values, message):
    """What an unknown server answers is not repeated, only its number."""
    ask(values['WEBHOOK'], {'version': 1, 'text': message.text, **message.data})


class Few:
    """What a mail server says, ANSWER bytes at most. smtplib keeps each line of an answer until its last one, and before TLS anybody on the way can
    write one that has no end: it would take the memory of the sites."""

    def __init__(self, sock):
        self.file, self.left = sock.makefile('rb'), ANSWER

    def readline(self, most):
        line = self.file.readline(min(most, self.left))
        self.left -= len(line)
        if not self.left:
            raise NotSent('its answer does not end')
        return line

    def close(self):
        self.file.close()


class Smtp(smtplib.SMTP):
    def getreply(self):
        self.file = self.file or Few(self.sock)
        try:
            return super().getreply()
        except NotSent:
            self.close()
            raise


class Smtps(Smtp, smtplib.SMTP_SSL):
    pass


def by_email(values, message):
    """Always through TLS: without it neither the password nor the message leaves."""
    host, _, port = values['EMAIL_SERVER'].partition(':')
    port, sender = int(port or 587), values['EMAIL_FROM']
    letter = email.message.EmailMessage()
    letter['Subject'], letter['From'], letter['To'] = message.subject, sender, ', '.join(re.split(r'\s*,\s*', values['EMAIL_TO']))
    letter['Date'], letter['Message-ID'] = email.utils.formatdate(), email.utils.make_msgid(domain=sender.split('@')[1])
    letter['Auto-Submitted'] = 'auto-generated'  # no "I am on holiday" in return
    letter.set_content(message.text)
    # The name we say is the one smtplib takes when it knows none: it would ask the name server first, and that has no time limit.
    about, safe = {'timeout': PATIENCE, 'local_hostname': '[127.0.0.1]'}, ssl.create_default_context()
    server = Smtps(host, port, context=safe, **about) if port == SMTPS else Smtp(host, port, **about)
    try:
        if port != SMTPS:
            try:
                server.starttls(context=safe)
            except smtplib.SMTPNotSupportedError:
                raise NotSent('it offers no encryption (STARTTLS), so nothing was sent') from None
        if values.get('EMAIL_USER'):
            server.login(values['EMAIL_USER'], values['EMAIL_PASSWORD'])
        try:
            server.send_message(letter)
        except smtplib.SMTPDataError as e:
            raise (Refused if e.smtp_code >= 500 else NotSent)(f'it answered {e.smtp_code}') from None  # 4xx: not now
        with contextlib.suppress(Exception):  # it has the message: a goodbye that fails must not send it twice
            server.quit()
    finally:
        server.close()


SEND = {'telegram': telegram, 'discord': discord, 'slack': slack, 'email': by_email, 'webhook': webhook}


def deliver(values, messages):
    """`messages`: {service: Message}. Returns {service: None once it has it, or why not}. They all go at the same time, and this never lasts longer
    than LIMIT: a service that is late is left alone, in a thread that ends with the process.

    Spam filters and web firewalls refuse a message for one word of it. A stranger who knows one would silence this news, and all that comes
    after: what is refused leaves again at once, without their words."""
    out = {service: f'no answer in {LIMIT} seconds' for service in messages}

    def one(service):
        message = messages[service]
        try:
            try:
                SEND[service](values, message)
            except Refused:
                if not message.short:
                    raise
                SEND[service](values, message.short)
            out[service] = None
        except NotSent as e:
            out[service] = logs.clean(str(e), secrets(values))
        except Exception as e:  # noqa: BLE001
            out[service] = why(e)
    threads = [threading.Thread(target=one, args=(service,), daemon=True) for service in messages]
    end = time.monotonic() + LIMIT
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(max(0, end - time.monotonic()))
    return dict(out)


def chats(values):
    """[(number, name)] of the chats that wrote to the Telegram bot lately: the number is what nobody knows how to find."""
    try:
        found = json.loads(ask(f'{TELEGRAM}/bot{values["TELEGRAM_TOKEN"]}/getUpdates', {}, ('description',), 2_000_000))['result']
        about = [update[kind]['chat'] for update in found for kind in ('message', 'channel_post', 'my_chat_member') if kind in update]
        return list({int(chat['id']): line(chat.get('title') or chat.get('username') or chat.get('first_name') or '?', 60) for chat in about}.items())
    except NotSent as e:
        raise UserError(f'telegram: {logs.clean(str(e), secrets(values))}') from None
    except (ValueError, KeyError, TypeError, AttributeError):
        raise UserError('telegram: its answer was not understood') from None
    except (OSError, http.client.HTTPException) as e:
        raise UserError(f'telegram: {why(e)}') from None
