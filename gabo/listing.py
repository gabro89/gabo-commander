"""Reading the file system: folder listing, drives, free space, folder sizes."""

import collections
import ctypes
import os
import re
import shutil
import stat
import struct
import sys
import threading
import time

try:
    import grp
    import pwd
except ImportError:  # Windows – csak fejlesztéshez
    grp = pwd = None

from .common import IS_WIN, GCError

# ------------------------------------------------------------------ létrehozás dátuma
# Linuxon az os.stat() nem adja vissza a születési időt, ezért a statx() rendszerhívást
# hívjuk ctypes-szal (glibc 2.28+, kernel 4.11+; ext4/btrfs/xfs támogatja).

_statx = None
if sys.platform.startswith('linux'):
    try:
        _libc = ctypes.CDLL(None, use_errno=True)
        _statx = _libc.statx
        _statx.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_uint, ctypes.c_void_p]
        _statx.restype = ctypes.c_int
    except (OSError, AttributeError):
        _statx = None
_tls = threading.local()
AT_FDCWD, AT_SYMLINK_NOFOLLOW, STATX_BTIME = -100, 0x100, 0x800


def birth_time(path, st):
    if _statx is not None:
        buf = getattr(_tls, 'buf', None)
        if buf is None:
            buf = _tls.buf = ctypes.create_string_buffer(256)
        if _statx(AT_FDCWD, os.fsencode(path), AT_SYMLINK_NOFOLLOW, STATX_BTIME, buf) == 0:
            if struct.unpack_from('=I', buf, 0)[0] & STATX_BTIME:
                sec, nsec = struct.unpack_from('=qI', buf, 80)
                return sec + nsec / 1e9
        return None
    bt = getattr(st, 'st_birthtime', None)
    if bt is not None:
        return bt
    return st.st_ctime if IS_WIN else None


# ------------------------------------------------------------------ felhasználó/csoport nevek

_uid_cache, _gid_cache = {}, {}


def uname(uid):
    if pwd is None:
        return ''
    n = _uid_cache.get(uid)
    if n is None:
        try:
            n = pwd.getpwuid(uid).pw_name
        except KeyError:
            n = str(uid)
        _uid_cache[uid] = n
    return n


def gname(gid):
    if grp is None:
        return ''
    n = _gid_cache.get(gid)
    if n is None:
        try:
            n = grp.getgrgid(gid).gr_name
        except KeyError:
            n = str(gid)
        _gid_cache[gid] = n
    return n


# ------------------------------------------------------------------ listázás, meghajtók

def usage(path):
    try:
        u = shutil.disk_usage(path)
        return u.total, u.free
    except OSError:
        return 0, 0


def list_dir(path):
    if not os.path.isdir(path):
        raise GCError('not_dir', path)
    entries = []
    with os.scandir(path) as it:
        for de in it:
            try:
                st = de.stat(follow_symlinks=False)
            except OSError:
                continue
            is_link = stat.S_ISLNK(st.st_mode)
            is_dir = stat.S_ISDIR(st.st_mode)
            size = st.st_size
            e = {'n': de.name, 'l': is_link}
            if is_link:
                try:
                    e['t'] = os.readlink(de.path)
                except OSError:
                    pass
                try:
                    tst = os.stat(de.path)
                    is_dir = stat.S_ISDIR(tst.st_mode)
                    size = tst.st_size
                except OSError:
                    e['broken'] = True
            e.update({
                'd': is_dir,
                's': 0 if is_dir else size,
                'm': st.st_mtime,
                'b': birth_time(de.path, st),
                'p': stat.filemode(st.st_mode),
                'o': uname(st.st_uid),
                'g': gname(st.st_gid),
            })
            if is_dir:
                ds = cached_size(os.path.join(path, de.name))
                if ds:
                    e['ds'] = ds[0]
                    if time.time() - ds[3] > SIZE_TTL:
                        e['dso'] = True    # régebbi egy óránál: a kliens ellenőrizteti (gyorsan, mode='cache')
            entries.append(e)
    parent = os.path.dirname(path)
    total, free = usage(path)
    return {'path': path, 'parent': parent if parent != path else None,
            'entries': entries, 'total': total, 'free': free}


NET_FS = {'nfs', 'nfs4', 'cifs', 'smb3', 'smbfs', '9p', 'ceph', 'glusterfs', 'davfs',
          'fuse.sshfs', 'fuse.rclone', 'fuse.davfs2', 'fuse.s3fs'}
LOCAL_FS = {'zfs', 'btrfs', 'fuseblk', 'fuse.mergerfs', 'fuse.ntfs-3g', 'fuse.exfat'}
SKIP_PREFIX = ('/snap/', '/var/snap/', '/var/lib/docker/', '/var/lib/containers/',
               '/run/', '/sys/', '/proc/', '/dev/', '/boot/')


_NET_USAGE, _NET_BUSY = {}, set()      # hálózati meghajtók utolsó ismert mérete; épp lekérdezés alatt állók
_NET_LOCK = threading.Lock()


def usage_net(mp, wait=1.5):
    """Hálózati meghajtó mérete úgy, hogy egy nem válaszoló (pl. elérhetetlen NFS) ne akassza meg a kérést:
    legfeljebb `wait` másodpercig vár, utána az utolsó ismert értéket adja. Meghajtónként egyszerre egy lekérdezés fut."""
    with _NET_LOCK:
        cached = _NET_USAGE.get(mp)
        if mp in _NET_BUSY:
            return cached or (0, 0)
        _NET_BUSY.add(mp)
    res = {}

    def run():
        try:
            res['v'] = usage(mp)
        finally:
            with _NET_LOCK:
                _NET_BUSY.discard(mp)
                if 'v' in res:
                    _NET_USAGE[mp] = res['v']

    th = threading.Thread(target=run, daemon=True, name='statvfs ' + mp)
    th.start()
    th.join(wait)
    return res.get('v') or cached or (0, 0)


def _unescape(s):
    return re.sub(r'\\([0-7]{3})', lambda m: chr(int(m.group(1), 8)), s)


def _block_kind(dev):
    """USB/cserélhető eszköz felismerése a /sys alapján."""
    try:
        base = os.path.basename(os.path.realpath(dev))
        sys_path = os.path.realpath('/sys/class/block/' + base)
        if '/usb' in sys_path:
            return 'usb'
        for p in (sys_path, os.path.dirname(sys_path)):
            f = os.path.join(p, 'removable')
            if os.path.exists(f):
                with open(f) as fh:
                    return 'usb' if fh.read().strip() == '1' else 'hdd'
    except OSError:
        pass
    return 'hdd'


def drives():
    out = []
    if IS_WIN:
        if hasattr(os, 'listdrives'):
            letters = os.listdrives()
        else:
            letters = ['%s:\\' % c for c in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ' if os.path.exists('%s:\\' % c)]
        for d in letters:
            total, free = usage(d)
            out.append({'path': d, 'label': d.rstrip('\\'), 'kind': 'hdd', 'dev': d, 'fs': '',
                        'total': total, 'free': free})
    else:
        seen = set()
        try:
            with open('/proc/self/mounts', encoding='utf-8', errors='replace') as f:
                lines = f.read().splitlines()
        except OSError:
            lines = ['rootfs / rootfs']
        for line in lines:
            parts = line.split()
            if len(parts) < 3:
                continue
            dev, mp, fs = parts[0], _unescape(parts[1]), parts[2]
            if mp in seen:
                continue
            if mp == '/':
                kind = 'root'
            elif mp == '/boot' or mp.startswith(SKIP_PREFIX):
                continue
            elif fs in NET_FS:
                kind = 'net'
            elif dev.startswith('/dev/') and fs != 'squashfs':
                kind = _block_kind(dev)
            elif fs in LOCAL_FS:
                kind = 'hdd'
            else:
                continue
            seen.add(mp)
            total, free = usage_net(mp) if kind == 'net' else usage(mp)
            out.append({'path': mp, 'label': '/' if mp == '/' else os.path.basename(mp), 'kind': kind,
                        'dev': dev, 'fs': fs, 'total': total, 'free': free})
        out.sort(key=lambda d: (d['path'] != '/', d['path']))
    home = os.path.expanduser('~')
    if os.path.isdir(home):
        total, free = usage(home)
        out.insert(1 if out else 0, {'path': home, 'label': '~', 'kind': 'home', 'dev': '', 'fs': '',
                                     'total': total, 'free': free})
    return out


# ------------------------------------------------------------------ mappaméret (gyorsítótárral)
# Mappánként megjegyezzük a közvetlen fájlok összméretét, az almappák nevét és a mappa mtime-ját,
# meg a legutóbb kiszámolt teljes méretet. Ellenőrző újraszámolásnál (mode='check') csak azt a mappát
# olvassuk újra, amelynek változott az mtime-ja (benne fájl/mappa jött létre, törlődött, átnevezték);
# a többinél elég egy stat. Ha egy meglévő fájl helyben nő (pl. napló), attól a mappa mtime-ja nem
# változik: ezt csak a teljes újraszámolás (mode='full') veszi észre. A saját műveleteink után
# a size_touch() érvényteleníti az érintett ágat.

class _SizeNode:
    __slots__ = ('mtime', 'own', 'nfiles', 'subs', 'total')

    def __init__(self, mtime, own, nfiles, subs):
        self.mtime, self.own, self.nfiles, self.subs = mtime, own, nfiles, subs
        self.total = None          # (bájt, fájl, mappa, mikor) az egész ágra, ahogy legutóbb kiszámoltuk


SIZE_LOCK = threading.Lock()
SIZE_NODES = collections.OrderedDict()     # mappa útvonala → _SizeNode (LRU)
SIZE_TTL = 3600                            # ennél régebbi összeget ellenőrizni kell, mielőtt elhisszük
SIZE_GEN = [0]                             # size_touch() lépteti: a közben futó bejárás nem ír vissza elavult összeget
SIZE_NODES_MAX = 60000                     # mappánként ~0,5 KB → kb. 30 MB; csak memóriában, lemezre nem ír


def _size_store(p, n, keep):
    """SIZE_LOCK alatt. keep: a tár „friss” végére kerül; különben az elejére, így betelt tárnál
    a mély mappák esnek ki először, a bejárás gyökeréhez közeliek (amiket a lista mutat) megmaradnak."""
    SIZE_NODES[p] = n
    SIZE_NODES.move_to_end(p, last=keep)
    while len(SIZE_NODES) > SIZE_NODES_MAX:
        SIZE_NODES.popitem(last=False)


def _size_node(p, reuse, keep=True):
    st = os.stat(p)
    if reuse:
        with SIZE_LOCK:
            n = SIZE_NODES.get(p)
            if n is not None and n.mtime == st.st_mtime_ns:
                if keep:
                    SIZE_NODES.move_to_end(p)
                return n
    own = nfiles = 0
    subs = []
    with os.scandir(p) as it:
        for de in it:
            try:
                if de.is_dir(follow_symlinks=False):
                    subs.append(de.name)
                else:
                    own += de.stat(follow_symlinks=False).st_size
                    nfiles += 1
            except OSError:
                pass
    n = _SizeNode(st.st_mtime_ns, own, nfiles, tuple(subs))   # a beolvasás előtti mtime: ha közben változik, legközelebb újraolvassuk
    with SIZE_LOCK:
        _size_store(p, n, keep)
    return n


def cached_size(path):
    with SIZE_LOCK:
        n = SIZE_NODES.get(path)
        return n.total if n is not None else None


def dir_size(path, mode='cache'):
    """mode: 'cache' – a tárolt értéket adja, ha van; 'check' – a változatlan mappákat nem olvassa újra;
    'full' – mindent újraolvas."""
    if mode == 'cache':
        t = cached_size(path)
        if t and time.time() - t[3] <= SIZE_TTL:
            return {'size': t[0], 'files': t[1], 'dirs': t[2], 'cached': True}
    reuse = mode != 'full'
    gen = SIZE_GEN[0]
    # mélységi bejárás, a mappa összegét akkor zárjuk le, amikor az összes almappája megvolt:
    # a memóriában csak az aktuális ág van (mélység × [útvonal, adat, hol tart, részösszeg]),
    # nem az egész fa – több millió mappánál sem nő meg
    try:
        n = _size_node(path, reuse)
    except OSError:
        return {'size': 0, 'files': 0, 'dirs': 0}
    root_node = n
    frames = [[path, n, 0, n.own, n.nfiles, len(n.subs)]]
    top = []                               # a gyökér közvetlen almappái: ezeket mutatja a lista
    t = (0, 0, 0)
    while frames:
        f = frames[-1]
        p, n, i = f[0], f[1], f[2]
        if i < len(n.subs):
            f[2] = i + 1
            c = os.path.join(p, n.subs[i])
            try:
                cn = _size_node(c, reuse, len(frames) <= 2)
            except OSError:
                continue
            frames.append([c, cn, 0, cn.own, cn.nfiles, len(cn.subs)])
            continue
        frames.pop()
        t = (f[3], f[4], f[5], time.time())
        with SIZE_LOCK:                    # a gyökér és az alatta lévő két szint összege marad meg, ha betelik
            if SIZE_GEN[0] == gen:
                n.total = t
                _size_store(p, n, len(frames) <= 2)
        if frames:
            up = frames[-1]
            up[3] += t[0]; up[4] += t[1]; up[5] += t[2]
            if len(frames) == 1:
                top.append((p, n))
    with SIZE_LOCK:                        # akkor is megmaradjanak, ha a mélyebb szintek kiszorították volna őket
        if SIZE_GEN[0] == gen:
            for p, n in top + [(path, root_node)]:
                _size_store(p, n, True)
    return {'size': t[0], 'files': t[1], 'dirs': t[2]}


def size_touch(paths):
    """Saját módosítás után: az ág tárolt adatai és a szülőmappáé érvénytelenek (helyben írt fájlnál
    az mtime nem árulja el), a felmenők teljes mérete elavult. A testvérmappák adatai megmaradnak."""
    with SIZE_LOCK:
        SIZE_GEN[0] += 1
        for path in paths:
            if not isinstance(path, str) or not path:
                continue
            path = os.path.abspath(os.path.expanduser(path))
            stack = [path]
            while stack:                   # az ág a tárolt almappa-listák mentén
                p = stack.pop()
                n = SIZE_NODES.pop(p, None)
                if n is not None:
                    stack.extend(os.path.join(p, s) for s in n.subs)
            a = os.path.dirname(path)
            SIZE_NODES.pop(a, None)
            while True:
                n = SIZE_NODES.get(a)
                if n is not None:
                    n.total = None
                up = os.path.dirname(a)
                if up == a:
                    break
                a = up
