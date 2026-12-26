"""HTTP server and API."""

import collections
import errno
import getpass
import http.cookies
import http.server
import json
import mimetypes
import os
import re
import secrets
import socket
import stat
import sys
import threading
import time
import traceback
import urllib.parse
import zipfile

from .common import (
    CONFIG, IS_ROOT, IS_WIN, MAX_TEXT, MSG, POLICIES, STATIC_DIR, VERSION, errtext, GCError, items_text, norm,
    tr,
)
from .listing import SIZE_LOCK, SIZE_NODES, dir_size, drives, list_dir, size_touch
from .jobs import (
    JOBS, JOBS_LOCK, SafePaths, atomic_path, copy_job, create_private, delete_job, do_chmod, Job, multi_rename, same_entry,
    same_path, start_job, unique_name, valid_name,
)
from .archives import (
    PACK_FORMATS, arc_open, extract_job, list_arc, pack_job, read_start, refuse_special, split_arc, unpack_job, walk_items,
    zip_items,
)
from .auth import (
    SESSION_AGE, auth_enabled, check_password, host_ok, load_state, login_attempt, login_ok, page_key,
    save_state, session_drop, session_new, session_valid,
)
from .update import UPD_REQUEST, check_update, self_update_ok, self_update_status

# ------------------------------------------------------------------ HTTP

STATIC_TYPES = {'.html': 'text/html; charset=utf-8', '.js': 'application/javascript; charset=utf-8',
                '.css': 'text/css; charset=utf-8', '.svg': 'image/svg+xml', '.png': 'image/png'}
MAX_BODY = 20 * 1024 * 1024
LOGIN_SLOTS = threading.BoundedSemaphore(4)
VIEWABLE = ('image/', 'video/', 'audio/')
for _ext, _t in (('.mkv', 'video/x-matroska'), ('.webm', 'video/webm'), ('.flac', 'audio/flac'),
                 ('.webp', 'image/webp'), ('.avif', 'image/avif'), ('.m4a', 'audio/mp4')):
    mimetypes.add_type(_t, _ext)


def raw_type(path, head, download):
    """(Content-Type, letöltés-e, extra fejlécek) egy fájl nyers küldéséhez; head: a fájl eleje.
    Kép, videó, hang, PDF a böngészőben nyílik; a többi szövegként (a HTML is – biztonság), a bináris letöltésként."""
    ctype = mimetypes.guess_type(path)[0] or ''
    extra = {}
    if download:
        ctype = ctype or 'application/octet-stream'
    elif ctype.startswith(VIEWABLE) or ctype == 'application/pdf':
        if ctype == 'image/svg+xml':
            extra['Content-Security-Policy'] = "sandbox; default-src 'none'; style-src 'unsafe-inline'"
    elif b'\0' in head:
        ctype, download = 'application/octet-stream', True
    else:
        ctype = 'text/plain; charset=utf-8'
    return ctype, download, extra


def what_text(lang, paths):
    """A feladat címébe: egy elemnél a neve, többnél „N elem”."""
    return os.path.basename(str(paths[0]).rstrip('/\\')) if len(paths) == 1 else items_text(lang, len(paths))


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = 'GaboCommander/' + VERSION
    sys_version = ''
    protocol_version = 'HTTP/1.1'
    # ennyi ideig várunk egy elakadt kapcsolatra (pl. szüneteltetett videó a gyorsnézetben), aztán lezárjuk –
    # különben a szál és a nyitott fájl örökre megmaradna (a törölt fájl helye sem szabadulna fel)
    timeout = 120

    def log_message(self, fmt, *args):
        if CONFIG['verbose']:
            line = '%s - %s' % (self.address_string(), fmt % args)
            # a vezérlőkarakterek átírnák a terminált
            sys.stderr.write(re.sub(r'[\x00-\x1f\x7f-\x9f]', lambda m: '\\x%02x' % ord(m[0]), line) + '\n')

    def end_headers(self):
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')     # idegen oldal ne ágyazhassa be a fájlokat
        super().end_headers()

    # --- segédek
    def send_json(self, obj, status=200, headers=None):
        body = json.dumps(obj).encode('ascii')     # \u-kódolva: a nem UTF-8 fájlnév (surrogate) is átmegy
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def fail(self, msg, status=400, extra=None):
        obj = {'error': msg}
        obj.update(extra or {})
        self.send_json(obj, status)

    def t(self, key, *args):
        return tr(self.lang, key, *args)

    def body_length(self, limit):
        try:
            n = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            n = -1
        if n < 0:                 # a read(-1) a kapcsolat végéig olvasna, korlát nélkül
            self.close_connection = True
            raise GCError('bad_length')
        if n > limit:
            self.close_connection = True
            raise GCError('too_large')
        return n

    def skip_body(self):
        """Belépés nélküli kérés törzse: eldobjuk, hogy a memóriát ne foglalja, de a választ megkapja a kliens."""
        n = self.body_length(MAX_BODY)
        while n > 0:
            b = self.rfile.read(min(n, 65536))
            if not b:
                break
            n -= len(b)

    def read_json(self, limit):
        n = self.body_length(limit)
        raw = self.rfile.read(n) if n else b''
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode('utf-8'))
        except ValueError:
            raise GCError('bad_json')
        return data if isinstance(data, dict) else {}

    def is_authed(self):
        if not auth_enabled():
            return True
        return any(session_valid(tok) for tok in self.session_tokens())

    # HTTPS-es proxy mögött külön nevű, Secure süti: azonos néven a sima http-s belépés nem tudná felülírni
    COOKIES = {False: ('gc_session', ''), True: ('__Host-gc_session', '; Secure')}

    def session_tokens(self):
        c = http.cookies.SimpleCookie()
        try:
            c.load(self.headers.get('Cookie', ''))
        except http.cookies.CookieError:
            return []
        return [c[name].value for name, _ in self.COOKIES.values() if name in c]

    def session_cookie(self, tok, age):
        name, secure = self.COOKIES[self.headers.get('X-Forwarded-Proto', '').strip().lower() == 'https']
        return {'Set-Cookie': '%s=%s; HttpOnly; SameSite=Strict; Path=/; Max-Age=%d%s' % (name, tok, age, secure)}

    def client_ip(self):
        ip = self.client_address[0]
        fwd = ','.join(self.headers.get_all('X-Forwarded-For') or [])     # a proxy új sorként is hozzáírhatja a sajátját
        if fwd and ip in ('127.0.0.1', '::1'):     # fordított proxy mögött a valódi kliens címe
            ip = fwd.split(',')[-1].strip() or ip
        return ip

    def do_GET(self):
        self.handle_req('GET')

    def do_POST(self):
        self.handle_req('POST')

    def do_PUT(self):
        self.handle_req('PUT')

    def foreign_page(self, path, q):
        """Idegen weboldaltól jöhet-e. A választ nem látná, de a drága kérésekkel (mappaméret, zip, archívum) terhelhetne.
        A Sec-Fetch-Site sima http-n nem jön; saját fejlécet viszont idegen oldal nem küldhet, a page_key-t nem ismeri."""
        if self.headers.get('Sec-Fetch-Site') == 'cross-site':
            return True
        if path == '/api/info' or path == '/api/raw' and os.path.exists(q.get('path', '')):
            return False
        return not (self.headers.get('X-GC') or self.headers.get('X-GC-Lang')
                    or secrets.compare_digest(q.get('key', '').encode('utf-8', 'replace'), page_key().encode()))

    def handle_req(self, method):
        url = urllib.parse.urlsplit(self.path)
        path = url.path
        self.qm = urllib.parse.parse_qs(url.query, keep_blank_values=True, errors='surrogateescape')
        q = {k: v[-1] for k, v in self.qm.items()}
        self.body = {}
        lang = self.headers.get('X-GC-Lang', '')
        self.lang = lang if lang in MSG else CONFIG['lang']
        # törzs, amit nem olvasunk ki: a következő kérésnek látszana ugyanazon a kapcsolaton
        if self.headers.get('Transfer-Encoding') or (method == 'GET' and self.headers.get('Content-Length', '0') != '0'):
            self.close_connection = True
        try:
            if not host_ok(self.headers.get('Host')):
                self.close_connection = True
                return self.fail(self.t('bad_host', self.headers.get('Host')), 403)
            if not auth_enabled() and path.startswith('/api/') and self.foreign_page(path, q):
                self.close_connection = True      # jelszó nélkül egy idegen oldal is kérhetne a böngészőn át
                return self.fail(self.t('bad_request'), 403)
            authed = self.is_authed()
            if method == 'POST':
                if self.headers.get('X-GC') != '1' or not (authed or path == '/api/login'):
                    self.skip_body()
                else:
                    self.body = self.read_json(MAX_BODY if authed else 65536)
            if method == 'GET' and not path.startswith('/api/'):
                return self.serve_static(path)
            if method != 'GET' and self.headers.get('X-GC') != '1':   # egyszerű CSRF-védelem
                self.close_connection = True
                return self.fail(self.t('bad_request'), 403)
            if path == '/api/login' and method == 'POST':
                return self.api_login()
            if not authed:
                if method == 'PUT':
                    self.close_connection = True
                return self.fail(self.t('login_required'), 401, {'lang': CONFIG['lang']})
            fn = getattr(self, 'api_%s_%s' % (method.lower(), path[5:].replace('/', '_')), None)
            if fn is None:
                if method == 'PUT':
                    self.close_connection = True
                return self.fail(self.t('unknown_endpoint'), 404)
            fn(q)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, socket.timeout):
            self.close_connection = True
        except GCError as e:
            self.fail(e.text(self.lang))
        except OSError as e:
            self.fail(errtext(e, self.lang))
        except Exception as e:  # pragma: no cover
            traceback.print_exc()
            self.fail(self.t('internal', repr(e)), 500)

    def serve_static(self, path):
        name = path.lstrip('/') or 'index.html'
        fp = os.path.join(STATIC_DIR, name)
        if '/' in name or '\\' in name or name.startswith('.') or not os.path.isfile(fp):
            return self.fail(self.t('not_found_plain'), 404)
        with open(fp, 'rb') as f:
            data = f.read()
        self.send_response(200)
        self.send_header('Content-Type', STATIC_TYPES.get(os.path.splitext(name)[1], 'application/octet-stream'))
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-cache')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.end_headers()
        self.wfile.write(data)

    # --- belépés
    def api_login(self):
        if not auth_enabled():
            return self.send_json({'ok': True})
        ip = self.client_ip()
        wait = login_attempt(ip)
        if wait:
            return self.fail(self.t('too_many_logins', (wait + 59) // 60), 429)
        # az összes címről együtt is csak néhány próbálkozás fut egyszerre: a proxy mögötti cím helyben hamisítható
        if not LOGIN_SLOTS.acquire(timeout=30):
            return self.fail(self.t('too_many_logins', 1), 429)
        try:
            ok = check_password(str(self.body.get('password', '')))
            if not ok:
                time.sleep(1.0)
        finally:
            LOGIN_SLOTS.release()
        if not ok:
            return self.fail(self.t('wrong_password'), 403)
        login_ok(ip)
        tok = session_new()
        self.send_json({'ok': True}, headers=self.session_cookie(tok, SESSION_AGE))

    def api_post_logout(self, q):
        for tok in self.session_tokens():
            session_drop(tok)
        self.send_json({'ok': True}, headers=self.session_cookie('', 0))

    # --- lekérdezések
    def api_get_info(self, q):
        try:
            user = getpass.getuser()
        except Exception:
            user = ''
        self.send_json({'sep': os.sep, 'home': os.path.expanduser('~'), 'user': user,
                        'host': socket.gethostname(), 'auth': auth_enabled(),
                        'win': IS_WIN, 'root': IS_ROOT, 'version': VERSION, 'lang': CONFIG['lang'],
                        'repo': CONFIG['repo'], 'selfupdate': self_update_ok(),
                        'key': '' if auth_enabled() else page_key()})

    def api_get_update(self, q):
        self.send_json(check_update(q.get('force') == '1'))

    def api_get_selfupdate(self, q):
        self.send_json(self_update_status())

    def api_post_selfupdate(self, q):
        if not self_update_ok():
            raise GCError('selfupdate_off')
        with open(UPD_REQUEST, 'w') as f:
            f.write('%d\n' % time.time())
        self.send_json({'ok': True, 'now': time.time()})

    def api_get_list(self, q):
        path = norm(q.get('path') or '~')
        if not os.path.isdir(path):
            s = split_arc(path)
            if s:
                return self.send_json(list_arc(*s))
        self.send_json(list_dir(path))

    def api_get_drives(self, q):
        self.send_json({'drives': drives()})

    def api_get_dirsize(self, q):
        mode = q.get('mode') if q.get('mode') in ('check', 'full') else 'cache'
        self.send_json(dir_size(norm(q.get('path')), mode))

    def api_post_dirsize_clear(self, q):
        with SIZE_LOCK:
            n = len(SIZE_NODES)
            SIZE_NODES.clear()
        self.send_json({'ok': True, 'cleared': n})

    def api_get_jobs(self, q):
        now = time.time()
        with JOBS_LOCK:
            for jid, j in list(JOBS.items()):
                if j.finished and (j.dismissed or now - j.finished > (900 if j.error_count else 60)):
                    del JOBS[jid]
            out = [j.to_json() for j in JOBS.values() if not j.dismissed]
        self.send_json({'jobs': out})

    def api_get_raw(self, q):
        path = norm(q.get('path'))
        download = q.get('dl') == '1'
        if not os.path.lexists(path):
            s = split_arc(path)
            if s:
                return self.send_member(path, s, download)
        if os.path.isdir(path):
            raise GCError('is_dir')
        refuse_special(path)
        f = open(path, 'rb')
        try:
            size = os.fstat(f.fileno()).st_size
            head = f.read(8192)
            f.seek(0)
            ctype, download, extra = raw_type(path, head, download)
            start, end, status = 0, size - 1, 200
            rng = self.headers.get('Range')
            if rng and rng.startswith('bytes=') and size > 0:
                a, _, b = rng[6:].split(',')[0].strip().partition('-')
                try:
                    if a == '':
                        start = max(0, size - int(b))
                    else:
                        start = int(a)
                        end = min(int(b), size - 1) if b else size - 1
                    status = 206
                except ValueError:
                    start, end = 0, size - 1
                if start > end or start >= size:
                    self.send_response(416)
                    self.send_header('Content-Range', 'bytes */%d' % size)
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return
            length = max(0, end - start + 1)
            self.send_response(status)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(length))
            self.send_header('Accept-Ranges', 'bytes')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Disposition', "%s; filename*=UTF-8''%s" % (
                'attachment' if download else 'inline', urllib.parse.quote(os.path.basename(path), errors='replace')))
            if status == 206:
                self.send_header('Content-Range', 'bytes %d-%d/%d' % (start, end, size))
            for k, v in extra.items():
                self.send_header(k, v)
            self.end_headers()
            if length:
                try:
                    self.connection.sendfile(f, start, length)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    self.close_connection = True
        finally:
            f.close()

    def send_member(self, path, s, download):
        """Archívumbeli fájl küldése (nézet, gyorsnézet, letöltés); tartományt nem támogat."""
        f = arc_open(*s)
        try:
            head = f.read(8192)
            ctype, download, extra = raw_type(path, head, download)
            self.send_response(200)
            self.send_header('Content-Type', ctype)
            if f.size is not None:
                self.send_header('Content-Length', str(f.size))
            else:
                self.send_header('Connection', 'close')
                self.close_connection = True
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Disposition', "%s; filename*=UTF-8''%s" % (
                'attachment' if download else 'inline', urllib.parse.quote(os.path.basename(path), errors='replace')))
            for k, v in extra.items():
                self.send_header(k, v)
            self.end_headers()
            try:
                b = head
                while b:
                    self.wfile.write(b)
                    b = f.read(1 << 20)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                self.close_connection = True
        finally:
            f.close()

    def api_get_text(self, q):
        path = norm(q.get('path'))
        if q.get('head') == '1':       # gyorsnézet: csak az eleje
            return self.text_head(path)
        data, size = read_start(path, MAX_TEXT + 1)
        if size > MAX_TEXT or len(data) > MAX_TEXT:
            raise GCError('text_too_big')
        if b'\0' in data[:8192]:
            raise GCError('binary')
        try:
            text, enc = data.decode('utf-8'), 'utf-8'
        except UnicodeDecodeError:
            try:
                text, enc = data.decode('cp1250'), 'cp1250'
            except UnicodeDecodeError:         # a latin-1 minden bájtot oda-vissza megőriz
                text, enc = data.decode('latin-1'), 'latin-1'
        self.send_json({'text': text, 'enc': enc, 'crlf': b'\r\n' in data, 'size': len(data),
                        'real': os.path.realpath(path)})

    def text_head(self, path, limit=256 * 1024):
        data, size = read_start(path, limit)
        if b'\0' in data[:8192]:
            raise GCError('binary')
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError as e:
            if e.start >= len(data) - 3 and len(data) == limit:   # csak a vágás vitt ketté egy karaktert
                text = data[:e.start].decode('utf-8', errors='replace')
            else:
                text = data.decode('cp1250', errors='replace')
        self.send_json({'text': text, 'size': size, 'truncated': size > len(data)})

    # --- kedvencek
    def api_get_bookmarks(self, q):
        items = load_state('bookmarks.json', [])
        self.send_json({'items': items if isinstance(items, list) else []})

    def api_post_bookmarks(self, q):
        items = self.body.get('items')
        if not isinstance(items, list):
            raise GCError('bad_json')
        clean = [str(x) for x in items if isinstance(x, str) and x][:200]
        save_state('bookmarks.json', clean)
        self.send_json({'items': clean})

    # --- mappák letöltése zipként (folyamatos küldés, nem kell ideiglenes fájl)
    def api_get_zip(self, q):
        base = norm(q.get('dir'))
        names = [n for n in self.qm.get('n', []) if n and n not in ('.', '..') and '/' not in n and not (IS_WIN and '\\' in n)]
        if not names:
            raise GCError('nothing_selected')
        sources = [os.path.join(base, n) for n in names]
        for src in sources:
            if not os.path.lexists(src):
                raise GCError('not_found', src)
        fname = (names[0] if len(names) == 1 else (os.path.basename(base.rstrip('/\\')) or 'files')) + '.zip'
        self.send_response(200)
        self.send_header('Content-Type', 'application/zip')
        self.send_header('Content-Disposition', "attachment; filename*=UTF-8''%s" % urllib.parse.quote(fname, errors='replace'))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Connection', 'close')
        self.end_headers()
        self.close_connection = True
        out = _StreamOut(self.wfile)
        errors = []
        try:
            with zipfile.ZipFile(out, 'w', allowZip64=True, strict_timestamps=False) as zf, SafePaths() as safe:
                safe.base(base)
                zip_items(zf, safe, walk_items(sources, errors=errors), errors=errors)
                if errors:
                    zf.writestr('_errors.txt', '\n'.join([self.t('zip_errors')] + errors) + '\n')
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    # --- tömörítés / kicsomagolás
    def api_post_pack(self, q):
        b = self.body
        sources = b.get('sources')
        if not isinstance(sources, list) or not sources:
            raise GCError('nothing_selected')
        fmt = b.get('format') or 'zip'
        if fmt not in PACK_FORMATS:
            raise GCError('bad_format', str(fmt))
        dest = norm(b.get('dest'))
        if os.path.lexists(dest):
            raise GCError('exists', dest)
        job = Job('pack', '%s: %s' % (self.t('job_pack'), dest), self.lang)
        start_job(job, pack_job, sources, dest, fmt, touch=[dest])
        self.send_json({'id': job.id})

    def api_post_unpack(self, q):
        b = self.body
        archives = b.get('archives')
        if not isinstance(archives, list) or not archives:
            raise GCError('nothing_selected')
        dest = norm(b.get('dest'))
        policy = 'skip' if b.get('policy') == 'skip' else 'overwrite'
        what = what_text(self.lang, archives)
        job = Job('unpack', '%s: %s → %s' % (self.t('job_unpack'), what, dest), self.lang)
        start_job(job, unpack_job, archives, dest, bool(b.get('subdir')), policy, touch=[dest])
        self.send_json({'id': job.id})

    def api_post_extract(self, q):
        b = self.body
        path = norm(b.get('path'))
        s = split_arc(path)
        if not s:
            raise GCError('not_archive', path)
        names = [n for n in (b.get('names') or []) if valid_name(n)]
        if not names:
            raise GCError('nothing_selected')
        dest = norm(b.get('dest'))
        policy = 'skip' if b.get('policy') == 'skip' else 'overwrite'
        what = what_text(self.lang, names)
        job = Job('unpack', '%s: %s → %s' % (self.t('job_extract'), what, dest), self.lang)
        start_job(job, extract_job, s[0], s[1], s[2], names, dest, policy, touch=[dest])
        self.send_json({'id': job.id})

    # --- műveletek
    def api_post_multirename(self, q):
        b = self.body
        pairs = b.get('pairs')
        if not isinstance(pairs, list):
            raise GCError('bad_json')
        d = norm(b.get('dir'))
        try:
            self.send_json(multi_rename(d, pairs, self.lang))
        finally:
            size_touch([d])

    def api_post_text(self, q):
        b = self.body
        path = norm(b.get('path'))
        text = str(b.get('text', ''))
        if b.get('crlf'):
            text = text.replace('\r\n', '\n').replace('\n', '\r\n')
        enc = b.get('enc') if b.get('enc') in ('utf-8', 'cp1250', 'latin-1') else 'utf-8'
        try:
            data = text.encode(enc)
        except UnicodeEncodeError as e:        # inkább hiba, mint csendben '?' a karakter helyén
            raise GCError('unencodable', enc, ascii(text[e.start:e.end][:10]) if enc == 'utf-8' else text[e.start:e.end][:10])
        real = os.path.realpath(path)          # symlinknél a célfájlt írjuk, a linket meghagyjuk
        if b.get('real') not in (None, real):  # megnyitás óta (más valaki) linkre cserélte: idegen fájlt írnánk felül
            raise GCError('link_changed', path)
        try:                                   # ideiglenes fájlba, aztán csere: betelt lemeznél sem marad csonka fájl
            st = os.stat(real)
            with atomic_path(real) as tmp:
                with create_private(tmp) as f:
                    f.write(data)
                    f.flush()
                    h = tmp if IS_WIN else f.fileno()
                    if IS_ROOT:
                        os.chown(h, st.st_uid, st.st_gid)
                    os.chmod(h, stat.S_IMODE(st.st_mode))
                if st.st_nlink > 1:            # hardlinknél a csere szétválasztaná: helyben írunk
                    raise OSError(errno.EMLINK, 'hardlink')
        except OSError as e:
            # ha az adat nem fér el vagy nem írható ki, az eredetihez nem nyúlunk; egyébként helyben írunk
            # (új fájl, nem írható mappa, hardlink, csatolt fájl)
            if e.errno in (errno.ENOSPC, errno.EIO, errno.EFBIG, getattr(errno, 'EDQUOT', -1)):
                raise
            nofollow = getattr(os, 'O_NOFOLLOW', 0)
            with open(real, 'wb', opener=lambda p, flags: os.open(p, flags | nofollow, 0o666)) as f:
                f.write(data)
        finally:
            size_touch([real, path])
        self.send_json({'ok': True})

    def api_post_mkdir(self, q):
        b = self.body
        path = norm(b.get('path'))
        if b.get('parents'):
            os.makedirs(path, exist_ok=bool(b.get('exist_ok')))
        else:
            os.mkdir(path)
        size_touch([path])
        self.send_json({'ok': True, 'path': path})

    def api_post_mkfile(self, q):
        path = norm(self.body.get('path'))
        open(path, 'x').close()
        size_touch([path])
        self.send_json({'ok': True, 'path': path})

    def api_post_rename(self, q):
        b = self.body
        path = norm(b.get('path'))
        name = str(b.get('name') or '').strip()
        if not name or name in ('.', '..') or '/' in name or (IS_WIN and '\\' in name):
            raise GCError('bad_name')
        new = os.path.join(os.path.dirname(path), name)
        if os.path.lexists(new) and not same_path(new, path) and not same_entry(path, new):   # kép.JPG → kép.jpg USB-n, SMB-n is
            raise GCError('exists', name)
        os.rename(path, new)
        size_touch([path, new])
        self.send_json({'ok': True, 'path': new})

    def api_post_chmod(self, q):
        b = self.body
        mode = str(b.get('mode') or '')
        if mode and not re.fullmatch('[0-7]{1,4}', mode):
            raise GCError('bad_octal', mode)
        self.send_json(do_chmod(b.get('paths') or [], int(mode, 8) if mode else None, bool(b.get('recursive')),
                                str(b.get('owner') or '').strip(), str(b.get('group') or '').strip(), self.lang, len(mode) == 4))

    def api_post_copy(self, q):
        b = self.body
        sources = b.get('sources')
        if not isinstance(sources, list) or not sources:
            raise GCError('nothing_selected')
        dest = norm(b.get('dest'))
        move = bool(b.get('move'))
        policy = b.get('policy') or 'ask'
        if policy not in POLICIES:
            raise GCError('unknown_policy', str(policy))
        what = what_text(self.lang, sources)
        job = Job('move' if move else 'copy', '%s: %s → %s' % (self.t('job_move' if move else 'job_copy'), what, dest), self.lang)
        start_job(job, copy_job, sources, dest, move, policy, touch=[dest] + (sources if move else []))
        self.send_json({'id': job.id})

    def api_post_delete(self, q):
        paths = self.body.get('paths')
        if not isinstance(paths, list) or not paths:
            raise GCError('nothing_selected')
        what = what_text(self.lang, paths)
        job = Job('delete', '%s: %s' % (self.t('job_delete'), what), self.lang)
        start_job(job, delete_job, paths, touch=paths)
        self.send_json({'id': job.id})

    def _job(self):
        with JOBS_LOCK:
            j = JOBS.get(str(self.body.get('id')))
        if not j:
            raise GCError('no_such_job')
        return j

    def api_post_jobs_cancel(self, q):
        j = self._job()
        if self.body.get('ask') and not j.ask:       # az ütközéskérdésre közben egy másik lapon már válaszoltak
            return self.send_json({'ok': True})
        j.cancel = True
        j.answer = 'cancel'
        j.answer_ev.set()
        self.send_json({'ok': True})

    def api_post_jobs_answer(self, q):
        j = self._job()
        j.answer = self.body.get('policy')
        j.answer_ev.set()
        self.send_json({'ok': True})

    def api_post_jobs_dismiss(self, q):
        self._job().dismissed = True
        self.send_json({'ok': True})

    def api_put_upload(self, q):
        try:
            length = int(self.headers.get('Content-Length', ''))
        except ValueError:
            length = -1
        if length < 0:
            self.close_connection = True
            raise GCError('length_required')
        dest = norm(q.get('path'))
        policy = q.get('policy', 'overwrite')
        try:
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            if os.path.lexists(dest):
                if policy == 'skip':
                    remaining = length
                    while remaining > 0:
                        chunk = self.rfile.read(min(1 << 20, remaining))
                        if not chunk:
                            break
                        remaining -= len(chunk)
                    return self.send_json({'ok': True, 'skipped': True})
                if policy == 'rename':
                    dest = unique_name(dest)
                elif os.path.isdir(dest) and not os.path.islink(dest):
                    raise GCError('dir_exists', dest)
            with atomic_path(dest) as tmp, open(tmp, 'xb') as f:
                remaining = length
                while remaining > 0:
                    chunk = self.rfile.read(min(1 << 20, remaining))
                    if not chunk:
                        raise GCError('upload_interrupted')
                    f.write(chunk)
                    remaining -= len(chunk)
            mt = q.get('mtime')
            if mt:
                try:
                    t = float(mt) / 1000.0
                    os.utime(dest, (t, t))
                except (ValueError, OSError):
                    pass
        except BaseException:
            self.close_connection = True
            raise
        finally:
            size_touch([dest])
        self.send_json({'ok': True, 'path': dest})


class _StreamOut:
    """Csak írható kimenet a ZipFile-nak: a socketbe ír, a pozíciót számolja (seek nincs)."""

    def __init__(self, w):
        self.w, self.n = w, 0

    def write(self, b):
        self.w.write(b)
        self.n += len(b)
        return len(b)

    def tell(self):
        return self.n

    def flush(self):
        pass


def lan_ips():
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(('10.255.255.255', 1))
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    return sorted(ips) or ['127.0.0.1']


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128      # az alapértelmezett 5-nél sok egyszerre induló kapcsolatból néhányat elutasítana a rendszer
    # kapcsolatonként egy szál: egy kliens (vagy sok együtt) ne foglalhassa el mindet
    max_conns, max_conns_ip = 512, 64

    def __init__(self, *a, **k):
        self.conns, self.conns_lock = collections.Counter(), threading.Lock()
        super().__init__(*a, **k)

    def process_request(self, request, client_address):
        ip = client_address[0]
        with self.conns_lock:
            full = sum(self.conns.values()) >= self.max_conns or (
                self.conns[ip] >= self.max_conns_ip and ip not in ('127.0.0.1', '::1'))      # onnan a proxy jön, mindenki nevében
            if not full:
                self.conns[ip] += 1
        if full:
            return self.shutdown_request(request)
        try:
            super().process_request(request, client_address)
        except BaseException:             # nem indult el a szál
            self.conn_done(ip)
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.conn_done(client_address[0])

    def conn_done(self, ip):
        with self.conns_lock:
            self.conns[ip] -= 1
            if self.conns[ip] <= 0:
                del self.conns[ip]
