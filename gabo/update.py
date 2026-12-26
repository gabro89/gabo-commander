"""Update check on GitHub and the update started from the UI."""

import json
import os
import re
import sys
import threading
import time
import urllib.request

from .common import CONFIG, IS_WIN, VERSION

# ------------------------------------------------------------------ frissítés-ellenőrzés / update check

UPDATE = {'at': 0.0, 'latest': None}
UPDATE_EVERY = 24 * 3600          # ennyi időnként kérdezi a GitHubot (a menüből kért ellenőrzés mindig friss)
UPDATE_LOCK = threading.Lock()


def vtuple(v):
    return tuple(int(x) for x in re.findall(r'\d+', v or '')[:4])


def _fetch_latest():
    """A legújabb kiadott verzió a GitHubról. Elsőként a release API (nincs mögötte CDN-gyorsítótár, és
    akkor jelez, amikor a release oldal már kész); ha az nem megy (pl. API-korlát), a main ág VERSION fájlja."""
    hdr = {'User-Agent': 'GaboCommander/' + VERSION, 'Cache-Control': 'no-cache'}
    errors = []
    try:
        rq = urllib.request.Request('https://api.github.com/repos/%s/releases/latest' % CONFIG['repo'],
                                    headers=dict(hdr, Accept='application/vnd.github+json'))
        with urllib.request.urlopen(rq, timeout=6) as resp:
            latest = str(json.loads(resp.read(1 << 20).decode('utf-8')).get('tag_name') or '').lstrip('vV')
        if re.fullmatch(r'\d+(\.\d+){0,3}', latest):
            return latest
        errors.append('release tag: %r' % latest)
    except Exception as e:
        errors.append(repr(e))
    try:                      # a raw.githubusercontent.com 5 percig gyorsítótáraz: a paraméter ezt kerüli meg
        rq = urllib.request.Request('https://raw.githubusercontent.com/%s/main/VERSION?t=%d' % (CONFIG['repo'], time.time()),
                                    headers=hdr)
        with urllib.request.urlopen(rq, timeout=6) as resp:
            latest = resp.read(64).decode('utf-8', 'replace').strip()
        if re.fullmatch(r'\d+(\.\d+){0,3}', latest):
            return latest
        errors.append('VERSION: %r' % latest)
    except Exception as e:
        errors.append(repr(e))
    if CONFIG['verbose']:
        sys.stderr.write('update check failed: %s\n' % '; '.join(errors))
    return None


def check_update(force=False):
    """Naponta egyszer néz rá a GitHubra (hiba esetén 15 percenként); force: a menüből kért ellenőrzés, mindig friss."""
    if not CONFIG['update_check'] or not CONFIG['repo']:
        return {'enabled': False, 'current': VERSION}
    with UPDATE_LOCK:
        age = time.time() - UPDATE['at']
        if force and age > 5 or age > (UPDATE_EVERY if UPDATE['latest'] else 900):
            latest = _fetch_latest()
            if latest:
                UPDATE['latest'] = latest
            UPDATE['at'] = time.time()
        latest = UPDATE['latest']
    return {'enabled': True, 'current': VERSION, 'latest': latest, 'repo': CONFIG['repo'],
            'newer': bool(latest and vtuple(latest) > vtuple(VERSION))}


# Frissítés a felületről: a kérésfájlt a gabo-commander-update.path systemd egység figyeli, és rootként
# lefuttatja a "gabo-commander update"-et (install.sh hozza létre). Az app maga nem kap root jogot.
UPD_REQUEST = '/var/lib/gabo-commander/update-request'
UPD_LOG = '/var/log/gabo-commander-update.log'
UPD_PATH_UNIT = '/etc/systemd/system/gabo-commander-update.path'


def self_update_ok():
    return (not IS_WIN and bool(CONFIG['update_check']) and os.path.isfile(UPD_PATH_UNIT)
            and os.access(os.path.dirname(UPD_REQUEST), os.W_OK))


def self_update_status():
    log, at = '', 0.0
    try:
        with open(UPD_LOG, 'rb') as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 16384))
            log = f.read().decode('utf-8', 'replace')
            at = os.fstat(f.fileno()).st_mtime
    except OSError:
        pass
    m = re.search(r'^== exit (\d+)\s*$', log, re.M)
    return {'version': VERSION, 'pending': os.path.exists(UPD_REQUEST), 'log': log, 'log_at': at,
            'done': bool(m), 'code': int(m.group(1)) if m else None, 'now': time.time()}
