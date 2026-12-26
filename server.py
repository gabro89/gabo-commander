#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Gabo Commander – two-panel web file manager / kétpaneles, böngészőből használható fájlkezelő.

Only the Python standard library is used (Python 3.8+), nothing to install.

    python3 server.py                        # http://127.0.0.1:28090 (no password: only this machine)
    python3 server.py --port 9000 --lang hu
    GC_PASSWORD=secret python3 server.py     # password login / jelszavas belépés
"""

import argparse
import getpass
import os
import re
import sys

from gabo.common import CONFIG, DEFAULT_PORT, DEFAULT_REPO, IS_ROOT, MSG, VERSION, tr
from gabo.auth import auth_enabled, hash_password, sessions_load
from gabo.web import Handler, lan_ips, Server


def main():
    for stream in (sys.stdout, sys.stderr):   # nem UTF-8-as konzolon se álljon le az ékezetek miatt
        try:
            stream.reconfigure(errors='replace')
        except (AttributeError, ValueError):
            pass
    env = os.environ.get
    ap = argparse.ArgumentParser(description='Gabo Commander %s – two-panel web file manager' % VERSION)
    ap.add_argument('--host', default=env('GC_HOST'),
                    help='listen address (GC_HOST, default: 0.0.0.0 with a password, 127.0.0.1 without)')
    ap.add_argument('--port', type=int, default=int(env('GC_PORT') or DEFAULT_PORT),
                    help='port (GC_PORT, default: %d)' % DEFAULT_PORT)
    ap.add_argument('--password', default=env('GC_PASSWORD', ''), help='login password (GC_PASSWORD)')
    ap.add_argument('--lang', choices=sorted(MSG), default=env('GC_LANG') if env('GC_LANG') in MSG else 'en',
                    help='default UI language (GC_LANG)')
    ap.add_argument('--no-update-check', action='store_true', help='do not check GitHub for new versions')
    ap.add_argument('--hash-password', action='store_true', help='read a password from stdin, print its hash and exit')
    ap.add_argument('--version', action='version', version=VERSION)
    ap.add_argument('-v', '--verbose', action='store_true', help='log requests')
    a = ap.parse_args()
    if a.hash_password:
        pw = sys.stdin.readline().rstrip('\r\n')
        if not pw:
            sys.exit('empty password')
        print(hash_password(pw))
        return
    if a.password and a.password != env('GC_PASSWORD') and os.name == 'posix':
        # a folyamatlistát mindenki látja: újraindulunk úgy, hogy a jelszó csak a környezetben van
        os.environ.update(GC_PASSWORD=a.password, GC_PORT=str(a.port), GC_LANG=a.lang)
        if a.host:
            os.environ['GC_HOST'] = a.host
        if a.no_update_check:
            os.environ['GC_UPDATE_CHECK'] = '0'
        os.execv(sys.executable, [sys.executable, os.path.abspath(__file__)] + ['-v'] * a.verbose)
    CONFIG['password'] = a.password
    CONFIG['password_hash'] = env('GC_PASSWORD_HASH', '').strip()
    if not a.host:
        a.host = '0.0.0.0' if auth_enabled() else '127.0.0.1'
    CONFIG['verbose'] = a.verbose
    CONFIG['lang'] = a.lang
    CONFIG['update_check'] = not a.no_update_check and env('GC_UPDATE_CHECK', '1').strip().lower() not in ('0', 'no', 'false', 'off')
    CONFIG['repo'] = env('GC_REPO', DEFAULT_REPO).strip()
    CONFIG['allowed_hosts'] = tuple(re.split(r'[\s,]+', env('GC_ALLOWED_HOSTS', '').strip().lower()))
    sessions_load()

    srv = Server((a.host, a.port), Handler)
    hosts = lan_ips() if a.host in ('0.0.0.0', '') else [a.host]
    L = CONFIG['lang']
    print(tr(L, 'running', VERSION))
    for h in hosts:
        print('   http://%s:%d/' % (h, a.port))
    print(tr(L, 'user', getpass.getuser() + (' (root!)' if IS_ROOT else '')))
    if not auth_enabled():
        print(tr(L, 'no_password'))
    sys.stdout.flush()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == '__main__':
    main()
