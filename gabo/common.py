"""Shared basics: version, settings, translated messages, errors.

Every other module builds on this one; it imports none of them.
"""

import errno
import os
import sys

from .lang import LANGS

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # a program mappája


def _read_version():
    try:
        with open(os.path.join(HERE, 'VERSION'), encoding='utf-8') as f:
            return f.read().strip() or '0'
    except OSError:
        return '0'


VERSION = _read_version()
DEFAULT_PORT = 28090
DEFAULT_REPO = 'gabro89/gabo-commander'
IS_WIN = os.name == 'nt'
IS_ROOT = hasattr(os, 'geteuid') and os.geteuid() == 0
STATIC_DIR = os.path.join(HERE, 'static')
COPY_CHUNK = 8 * 1024 * 1024
MAX_TEXT = 5 * 1024 * 1024
POLICIES = ('ask', 'overwrite', 'skip', 'newer', 'rename')
HAS_SENDFILE = hasattr(os, 'sendfile') and sys.platform.startswith('linux')

CONFIG = {'password': '', 'password_hash': '', 'verbose': False, 'lang': 'en',
          'update_check': True, 'repo': DEFAULT_REPO, 'allowed_hosts': ()}

# ------------------------------------------------------------------ fordítások / translations

MSG = {lang: m.MSG for lang, m in LANGS.items()}


def tr(lang, key, *args):
    d = MSG.get(lang) or MSG['en']
    s = d.get(key) or MSG['en'].get(key) or key
    return s.format(*args) if args else s


def items_text(lang, n):
    return tr(lang, 'items1') if n == 1 and 'items1' in MSG.get(lang, {}) else tr(lang, 'items', n)


class GCError(Exception):
    """Felhasználónak megjeleníthető hiba: fordítási kulcs + paraméterek."""

    def __init__(self, key, *args):
        super().__init__(key, *args)
        self.key, self.params = key, args

    def text(self, lang):
        return tr(lang, self.key, *self.params)


class Cancelled(Exception):
    pass


ERRNO = {lang: {getattr(errno, k): v for k, v in m.ERRNO.items() if hasattr(errno, k)} for lang, m in LANGS.items()}


def errtext(e, lang=None):
    lang = lang or CONFIG['lang']
    if isinstance(e, GCError):
        return e.text(lang)
    if isinstance(e, OSError):
        msg = ERRNO.get(lang, {}).get(e.errno) or e.strerror or str(e)
        name = e.filename
        if isinstance(name, str) and name.startswith('/proc/self/fd/'):     # nyitott mappához viszonyított út
            parts = name.split('/', 5)
            try:
                name = os.path.join(os.readlink('/'.join(parts[:5])), *parts[5:])
            except OSError:
                pass
        return '%s: %s' % (name, msg) if name else msg
    return str(e)


def norm(p):
    if not p or not isinstance(p, str):
        raise GCError('missing_path')
    return os.path.abspath(os.path.expanduser(p))
