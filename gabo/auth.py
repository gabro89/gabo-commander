"""Password, sessions, login limit, allowed host names, and the saved state (sessions, favorites)."""

import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import socket
import sys
import threading
import time

from .common import CONFIG

SESSIONS = {}          # sha256(token) -> lejárat (unix idő)
SESSIONS_LOCK = threading.Lock()
SESSION_AGE = 30 * 24 * 3600


# ------------------------------------------------------------------ állapot (munkamenetek, kedvencek) / state

def state_dir():
    """systemd StateDirectory (/var/lib/gabo-commander), különben ~/.local/state/gabo-commander."""
    d = (os.environ.get('STATE_DIRECTORY') or '').split(os.pathsep)[0]   # systemd több mappát ':'-tal választ el
    if not d and os.path.isdir('/var/lib/gabo-commander') and os.access('/var/lib/gabo-commander', os.W_OK):
        d = '/var/lib/gabo-commander'
    return d or os.path.join(os.path.expanduser('~'), '.local', 'state', 'gabo-commander')


def load_state(name, default):
    try:
        with open(os.path.join(state_dir(), name), encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save_state(name, data):
    d = state_dir()
    try:
        os.makedirs(d, mode=0o700, exist_ok=True)
        tmp = os.path.join(d, '.%s.%s.tmp' % (name, secrets.token_hex(4)))
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f)
        os.replace(tmp, os.path.join(d, name))
    except OSError as e:
        sys.stderr.write('cannot save %s: %s\n' % (name, e))


PAGE_KEY = []


def page_key():
    """Jelszó nélkül ezzel igazolja a saját oldalunk a fejléc nélküli kéréseit (letöltés); idegen oldal nem olvashatja ki."""
    if not PAGE_KEY:
        key = load_state('page_key.json', None)
        if not isinstance(key, str) or len(key) < 16:
            key = secrets.token_urlsafe(16)
            save_state('page_key.json', key)
        PAGE_KEY.append(key)
    return PAGE_KEY[0]


def _pw_fingerprint():
    """Ha a jelszó megváltozik, a régi munkamenetek érvénytelenné válnak."""
    return hashlib.sha256((CONFIG['password_hash'] or CONFIG['password']).encode('utf-8')).hexdigest()[:16]


def _tok_hash(tok):
    return hashlib.sha256(tok.encode('utf-8')).hexdigest()


def sessions_load():
    data = load_state('sessions.json', {})
    now = time.time()
    if isinstance(data, dict) and data.get('pw') == _pw_fingerprint():
        for h, exp in (data.get('s') or {}).items():
            if isinstance(exp, (int, float)) and exp > now:
                SESSIONS[h] = exp


def _sessions_save():
    now = time.time()
    for h in [h for h, exp in SESSIONS.items() if exp <= now]:
        del SESSIONS[h]
    save_state('sessions.json', {'pw': _pw_fingerprint(), 's': SESSIONS})


def session_new():
    tok = secrets.token_urlsafe(32)
    with SESSIONS_LOCK:
        SESSIONS[_tok_hash(tok)] = time.time() + SESSION_AGE
        _sessions_save()
    return tok


def session_valid(tok):
    exp = SESSIONS.get(_tok_hash(tok))
    return bool(exp and exp > time.time())


def session_drop(tok):
    with SESSIONS_LOCK:
        if SESSIONS.pop(_tok_hash(tok), None) is not None:
            _sessions_save()


# sikertelen belépések IP-címenként: 15 percen belül 8 hiba után 15 perc tiltás
FAILS = {}
FAILS_LOCK = threading.Lock()
FAIL_WINDOW, FAIL_MAX = 15 * 60, 8


def fail_key(ip):
    """IPv6-on egy előfizető egy egész /64-et kap: azt számoljuk egy címnek."""
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if a.version == 6 and not a.ipv4_mapped:
        return str(ipaddress.ip_network((a.packed[:8] + bytes(8), 64)))
    return ip


def login_attempt(ip):
    """Hány másodpercig tiltott még (0 = próbálkozhat). A próbálkozást már a jelszó ellenőrzése előtt
    hibásnak számítja, így a párhuzamos kérések sem kerülik meg a korlátot; siker után a login_ok() törli."""
    now = time.time()
    ip = fail_key(ip)
    with FAILS_LOCK:
        lst = [t for t in FAILS.get(ip, []) if now - t < FAIL_WINDOW]
        if len(lst) >= FAIL_MAX:
            return int(FAIL_WINDOW - (now - lst[0])) + 1
        if len(FAILS) > 10000:    # ne nőjön a végtelenségig
            FAILS.clear()
        FAILS[ip] = lst + [now]
    return 0


def login_ok(ip):
    with FAILS_LOCK:
        FAILS.pop(fail_key(ip), None)


# ------------------------------------------------------------------ jelszó / password

PBKDF2_ITER = 240000


def auth_enabled():
    return bool(CONFIG['password'] or CONFIG['password_hash'])


def hash_password(pw):
    """pbkdf2_sha256:<iter>:<salt hex>:<hash hex> – csak hex és kettőspont, így biztonságosan mehet env fájlba."""
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac('sha256', pw.encode('utf-8'), salt, PBKDF2_ITER)
    return 'pbkdf2_sha256:%d:%s:%s' % (PBKDF2_ITER, salt.hex(), dk.hex())


def check_password(pw):
    if CONFIG['password_hash']:
        try:
            algo, it, salt, want = CONFIG['password_hash'].split(':')
            if algo != 'pbkdf2_sha256':
                return False
            dk = hashlib.pbkdf2_hmac('sha256', pw.encode('utf-8'), bytes.fromhex(salt), int(it))
            return hmac.compare_digest(dk.hex(), want.lower())
        except ValueError:
            return False
    return hmac.compare_digest(pw.encode('utf-8'), CONFIG['password'].encode('utf-8'))


LOCAL_SUFFIXES = ('.local', '.lan', '.home', '.home.arpa', '.internal', '.localdomain')


def host_ok(host):
    """Jelszó nélkül csak IP-címen vagy a gép saját nevén szolgálunk ki (más helyi nevet a hálón bárki felvehet). Különben egy idegen weboldal a saját
    domainjét erre a gépre irányítva (DNS rebinding) a látogató böngészőjén át elérné a fájlokat.
    Jelszóval erre nincs szükség: a süti az idegen névhez nem megy el."""
    if auth_enabled() or not host:
        return True
    name = re.sub(r':\d*$', '', host.strip()).rstrip('.').lower()
    own = socket.gethostname().lower()
    short = own.split('.')[0]
    if name.startswith('[') or name in ('localhost', own, short) or name in CONFIG['allowed_hosts']:
        return True
    if any(name == short + s for s in LOCAL_SUFFIXES):
        return True
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return False
