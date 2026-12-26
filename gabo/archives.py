"""Zip and tar: pack, unpack, browse and extract."""

import collections
import os
import re
import stat
import tarfile
import threading
import time
import zipfile
import zlib

try:
    import lzma
    LZMA_ERRORS = (lzma.LZMAError,)
except ImportError:    # lzma nélkül fordított Python
    LZMA_ERRORS = ()

from .common import CONFIG, IS_WIN, errtext, GCError, norm
from .listing import usage
from .jobs import HAS_DIRFD, SafePaths, atomic_path, create_private, is_inside, open_regular

# ------------------------------------------------------------------ archívumok / archives

PACK_FORMATS = {'zip': None, 'tar.gz': 'w:gz', 'tar.xz': 'w:xz', 'tar.bz2': 'w:bz2', 'tar': 'w'}
ARCHIVE_EXTS = ('.tar.gz', '.tgz', '.tar.xz', '.txz', '.tar.bz2', '.tbz2', '.tbz', '.tar', '.zip')
NO_DEFLATE = {'zip', 'gz', 'tgz', 'xz', 'bz2', '7z', 'rar', 'zst', 'jpg', 'jpeg', 'png', 'gif', 'webp', 'avif', 'heic',
              'mp3', 'm4a', 'aac', 'ogg', 'opus', 'flac', 'mp4', 'mkv', 'avi', 'mov', 'webm', 'm4v', 'iso', 'deb', 'rpm'}


def archive_base(name):
    low = name.lower()
    base = os.path.splitext(name)[0] or name
    for ext in ARCHIVE_EXTS:
        if low.endswith(ext) and len(name) > len(ext):
            base = name[:-len(ext)]
            break
    return base if base.strip('. ') else 'archive'     # a „...zip” neve „..” lenne: a célmappa fölé csomagolnánk


def walk_items(sources, job=None, errors=None):
    """(teljes útvonal, archívumbeli név, lstat) minden elemre, mappák is; a hibákat a feladatba vagy az errors listába írja."""
    out = []

    def fail(arc, e):
        if job:
            job.fail(e)
        if errors is not None:
            errors.append(zip_error(arc, e))

    for src in sources:
        stack = [(src, os.path.basename(src.rstrip('/\\')) or 'root')]
        while stack:
            if job:
                job.check()
            path, arc = stack.pop()
            try:
                st = os.lstat(path)
            except OSError as e:
                fail(arc, e)
                continue
            out.append((path, arc, st))
            if stat.S_ISDIR(st.st_mode):
                try:
                    names = sorted(os.listdir(path), reverse=True)
                except OSError as e:
                    fail(arc, e)
                    continue
                stack.extend((os.path.join(path, n), arc + '/' + n) for n in names)
            elif stat.S_ISREG(st.st_mode) and job:
                job.total_files += 1
                job.total_bytes += st.st_size
    return out


def zip_arcname(name):
    """A zipben csak érvényes Unicode név lehet: a nem UTF-8 bájtok helyére � kerül."""
    return os.fsencode(name).decode('utf-8', 'replace')


def zip_error(arc, e):
    if isinstance(e, GCError):
        return zip_arcname(e.text(CONFIG['lang']))
    return '%s: %s' % (zip_arcname(arc), getattr(e, 'strerror', None) or e)


def _top(path, arc):
    """A kijelölt elem, amiből a walk_items() az adott elemet adta."""
    for _ in range(arc.count('/')):
        path = os.path.dirname(path)
    return path


def zip_items(zf, safe, items, job=None, errors=None):
    """Elemek írása egy nyitott ZipFile-ba (lehet nem kereshető adatfolyam is, pl. a letöltés)."""
    for path, arc, st in items:
        top = _top(path, arc)
        base = os.path.dirname(top)
        arc = zip_arcname(arc)
        if job:
            job.check()
            job.current = path
        try:
            if stat.S_ISDIR(st.st_mode):
                zf.write(safe.folder(path, base), arc)
                continue
            src = safe.at(path, base)
            inside = None
            if stat.S_ISLNK(st.st_mode):      # a fájlra mutató linket a tartalmával tesszük bele
                try:
                    src = os.path.realpath(src)
                    st = os.lstat(src)
                except OSError:
                    continue
                if not stat.S_ISREG(st.st_mode):
                    continue
                # kifelé mutatót csak akkor, ha magát a linket jelölték ki: más linkje bármilyen titkos fájlra mutathat
                if path != top:
                    inside = safe.folder(top, base)
                    if not is_inside(src, inside):
                        raise GCError('link_outside', path)
            if not stat.S_ISREG(st.st_mode):
                continue
            zi = zipfile.ZipInfo.from_file(src, arc, strict_timestamps=False)
            ext = arc.rsplit('.', 1)[-1].lower() if '.' in arc else ''
            zi.compress_type = zipfile.ZIP_STORED if ext in NO_DEFLATE else zipfile.ZIP_DEFLATED
            with open_regular(src) as fi:
                if inside and HAS_DIRFD and not is_inside('/proc/self/fd/%d' % fi.fileno(), inside):
                    raise GCError('link_outside', path)       # az ellenőrzés óta cserélték ki
                with zf.open(zi, 'w', force_zip64=st.st_size >= zipfile.ZIP64_LIMIT) as fo:
                    while True:
                        if job:
                            job.check()
                        b = fi.read(1 << 20)
                        if not b:
                            break
                        fo.write(b)
                        if job:
                            job.done_bytes += len(b)
                            job.tick()
            if job:
                job.done_files += 1
        except (OSError, ValueError, GCError) as e:
            if job:
                job.fail(e)
            if errors is not None:
                errors.append(zip_error(arc, e))


class _JobReader:
    """Fájl olvasása közben frissíti a feladat előrehaladását és figyeli a megszakítást."""

    def __init__(self, f, job):
        self.f, self.job = f, job

    def read(self, n=-1):
        self.job.check()
        b = self.f.read(n)
        self.job.done_bytes += len(b)
        self.job.tick()
        return b


class _ExactReader(_JobReader):
    """Pontosan `size` bájtot ad a tarba. Ha a fájl közben rövidebb lett vagy nem olvasható végig, nullákkal
    tölti ki (mint a GNU tar): különben az archívumban az összes utána jövő elem elveszne. A hiba: err."""

    def __init__(self, f, job, path, size):
        super().__init__(f, job)
        self.path, self.left, self.err = path, size, None

    def read(self, n=-1):
        n = self.left if n < 0 else min(n, self.left)
        b = b''
        if self.err is None:
            try:
                b = super().read(n)
            except OSError as e:
                self.err = '%s: %s' % (self.path, errtext(e, self.job.lang))
            if len(b) < n and self.err is None:
                self.err = self.job.t('changed_packing', self.path)
        self.job.check()
        self.left -= n
        return b + bytes(n - len(b))


def pack_job(job, sources, dest, fmt):
    sources = [norm(x) for x in sources]
    dest = norm(dest)
    if os.path.lexists(dest):
        raise GCError('exists', dest)
    with SafePaths() as safe:
        for d in [dest] + sources:
            safe.base(os.path.dirname(d))
        _pack(job, safe, walk_items(sources, job), dest, fmt)


def _pack(job, safe, items, dest, fmt):
    job.set_running()
    with atomic_path(safe.at(dest, os.path.dirname(dest))) as tmp:
        if fmt == 'zip':
            with zipfile.ZipFile(tmp, 'w', allowZip64=True, strict_timestamps=False) as zf:
                zip_items(zf, safe, items, job)
        else:
            with tarfile.open(tmp, PACK_FORMATS[fmt], format=tarfile.PAX_FORMAT) as tf:
                for path, arc, st in items:
                    job.check()
                    job.current = path
                    try:
                        src = safe.at(path, os.path.dirname(_top(path, arc)))
                        ti = tf.gettarinfo(src, arc)
                        f = open_regular(src) if ti is not None and ti.isreg() else None
                    except OSError as e:
                        job.fail(e)
                        continue
                    if ti is None:
                        continue
                    if f is None:
                        tf.addfile(ti)
                        continue
                    with f:                       # az archívum írási hibája (pl. betelt lemez) megszakítja a feladatot
                        r = _ExactReader(f, job, path, ti.size)
                        tf.addfile(ti, r)
                    if r.err:
                        job.error(r.err)
                    job.done_files += 1
        job.check()


class _ProgressFile:
    """A nyers archívumfájl olvasási pozíciója adja az előrehaladást (tömörített tarnál is)."""

    def __init__(self, f, job, base):
        self.f, self.job, self.base = f, job, base

    def read(self, n=-1):
        self.job.check()
        b = self.f.read(n)
        self.job.done_bytes = self.base + self.f.tell()
        self.job.tick()
        return b

    def seek(self, *a):
        return self.f.seek(*a)

    def tell(self):
        return self.f.tell()

    def readable(self):
        return True

    def seekable(self):
        return True

    def close(self):
        pass


def clean_parts(name):
    """Az archívumbeli név részei; a kezdő '/' és a meghajtóbetű elhagyva (mint a GNU tarnál).
    None, ha '..' van benne vagy üres – ezek kiléphetnének a célmappából."""
    if len(name) > 4096:          # ennél hosszabb út a fájlrendszeren sem lehet; a böngészésnél a memóriát enné
        return None
    name = re.sub(r'^[A-Za-z]:', '', name.replace('\\', '/'))
    parts = [x for x in name.split('/') if x not in ('', '.')]
    if not parts or '..' in parts:
        return None
    return parts


def safe_member(root, name, pick=None):
    """Az archívumbeli név célútvonala, vagy None, ha veszélyes / nincs a kiválasztottak között.
    A pick(részek) a kiválasztott elemeknél a célmappához viszonyított részeket adja (különben None)."""
    parts = clean_parts(name)
    if parts is not None and pick is not None:
        parts = pick(parts)
    return os.path.join(root, *parts) if parts else None


def zip_name(info):
    """Zip-beli név: UTF-8 jelző nélkül a cp437-ként olvasott név gyakran valójában UTF-8."""
    if info.flag_bits & 0x800:
        return info.filename
    try:
        return info.filename.encode('cp437').decode('utf-8')
    except (UnicodeEncodeError, UnicodeDecodeError):
        return info.filename


# egy hibás archívumelem kivételei: csak az az elem marad ki, a kicsomagolás megy tovább
MEMBER_ERRORS = (OSError, GCError, zipfile.BadZipFile, tarfile.TarError, zlib.error, EOFError, ValueError,
                 OverflowError, KeyError, NotImplementedError) + LZMA_ERRORS


def _prepare_target(safe, root, target, policy, is_dir):
    """A cél biztonságos útja (SafePaths), ha írhatunk bele, különben None; a szülőmappát létrehozza.
    A létező fájlt nem törli: azt az atomic_path cseréli le."""
    # a valódi (symlinkeket követő) útvonal számít: egymásra épülő linkekkel (a → ., b → a/..) ki lehetne jutni
    if not HAS_DIRFD:
        if not is_inside(os.path.dirname(target), root):
            raise GCError('unsafe_path', target)
        os.makedirs(os.path.dirname(target), exist_ok=True)
    t = safe.at(target, root, 'inside', make=True)
    if not os.path.lexists(t):
        return t
    if is_dir:
        if os.path.isdir(t) and not os.path.islink(t):
            return t
        raise GCError('exists', target)
    if policy == 'skip':
        return None
    if os.path.isdir(t) and not os.path.islink(t):
        raise GCError('dir_exists', target)
    return t


def _real_target(safe, root, t):
    """A cél linkek nélküli útja a root alatt: a végén is ugyanazt az elemet érjük el, ha közben egy linket lecseréltek."""
    rel = os.path.relpath(os.path.realpath(os.path.dirname(t)), os.path.realpath(safe.base(root)))
    return os.path.normpath(os.path.join(root, rel, os.path.basename(t)))


class LowSpace(GCError):
    """Az egész kicsomagolást leállítja, nem csak az adott elemet."""


def check_space(path):
    """Egy kis archívumból (zip-bomba) is lehet több ezer GB: mielőtt betelne a lemez, megállunk."""
    if IS_WIN:
        return
    d = os.path.realpath(os.path.dirname(path))
    s = os.statvfs(d)
    if s.f_bavail * s.f_frsize < min(1 << 30, s.f_blocks * s.f_frsize // 50) or 0 < s.f_files and s.f_favail < s.f_files // 100:
        raise LowSpace('low_space', d)


def _copy_stream(job, fi, target, mode=None, mtime=None):
    with (open(target, 'xb') if mode is None else create_private(target)) as fo:
        n = 0
        while True:
            job.check()
            if n % 64 == 0:                    # 64 MB-onként
                check_space(target)
            n += 1
            b = fi.read(1 << 20)
            if not b:
                break
            fo.write(b)
        fo.flush()
        if not IS_WIN:           # a nyitott fájlon, nem útvonallal: az ideiglenes fájlt linkre cserélhetik
            if mode is not None:
                os.chmod(fo.fileno(), mode)
            if mtime is not None:
                os.utime(fo.fileno(), (mtime, mtime))
    if IS_WIN and mtime is not None:
        os.utime(target, (mtime, mtime))


def unpack_zip(job, arc, root, policy, pick=None):
    with zipfile.ZipFile(arc) as zf, SafePaths() as safe:
        todo = []
        for info in zf.infolist():
            name = zip_name(info)
            if clean_parts(name) is None:
                job.error(job.t('unsafe_path', name))
                continue
            target = safe_member(root, name, pick)
            if target is not None:
                todo.append((info, target))
        base = job.done_bytes
        job.total_bytes += sum(i.file_size for i, _ in todo)
        job.total_files += sum(1 for i, _ in todo if not i.is_dir())
        for info, target in todo:
            job.check()
            job.current = target
            try:
                if info.is_dir():
                    t = _prepare_target(safe, root, target, policy, True)
                    if not os.path.isdir(t):
                        os.mkdir(t)
                    continue
                t = _prepare_target(safe, root, target, policy, False)
                if t:
                    with atomic_path(t) as tmp:
                        mode = (info.external_attr >> 16) & 0o777
                        with zf.open(info) as fi:
                            _copy_stream(job, _JobReader(fi, job), tmp, mode | 0o200 if mode else None, _zip_time(info) or None)
                job.done_files += 1
            except LowSpace:
                raise
            except MEMBER_ERRORS as e:
                job.fail(e)
            except RuntimeError:                  # jelszóval védett tag
                job.error(job.t('encrypted', info.filename))
            base += info.file_size
            job.done_bytes = base
            job.tick()


def unpack_tar(job, arc, root, policy, pick=None):
    size = os.path.getsize(arc)
    base = job.done_bytes
    job.total_bytes += size
    dirs, links = [], []
    with SafePaths() as safe:
        safe.base(root)
        try:
            _unpack_tar(job, safe, arc, root, policy, pick, base, dirs, links)
        finally:                              # megszakításkor is
            _finish_tar(job, safe, root, dirs, links)
    job.done_bytes = base + size


def _unpack_tar(job, safe, arc, root, policy, pick, base, dirs, links):
    with open(arc, 'rb') as raw:
        with tarfile.open(fileobj=_ProgressFile(raw, job, base), mode='r:*') as tf:
            for m in tf:
                job.check()
                if clean_parts(m.name) is None:
                    job.error(job.t('unsafe_path', m.name))
                    continue
                target = safe_member(root, m.name, pick)
                if target is None:
                    continue
                job.current = target
                try:
                    if m.isdir():
                        t = _prepare_target(safe, root, target, policy, True)
                        if not os.path.isdir(t):
                            os.mkdir(t, 0o700)                 # a végleges jogokat a végén kapja meg
                        dirs.append((_real_target(safe, root, t), m))
                        continue
                    if m.isreg():
                        job.total_files += 1
                        t = _prepare_target(safe, root, target, policy, False)
                        if t:
                            with atomic_path(t) as tmp:
                                _copy_stream(job, tf.extractfile(m), tmp, (m.mode & 0o777) | 0o200, m.mtime)
                        job.done_files += 1
                    elif m.issym():
                        t = _prepare_target(safe, root, target, policy, False)
                        if t:
                            link = os.path.join(os.path.dirname(t), m.linkname)
                            if os.path.isabs(m.linkname) or not is_inside(link, safe.base(root)):
                                raise GCError('unsafe_path', '%s -> %s' % (m.name, m.linkname))
                            with atomic_path(t) as tmp:
                                os.symlink(m.linkname, tmp)
                            links.append(_real_target(safe, root, t))
                    elif m.islnk():
                        if clean_parts(m.linkname) is None:
                            raise GCError('unsafe_path', '%s -> %s' % (m.name, m.linkname))
                        t = _prepare_target(safe, root, target, policy, False)
                        if t:
                            src = safe_member(root, m.linkname, pick)
                            with atomic_path(t) as tmp:
                                try:
                                    src = safe.at(src, root, 'inside')
                                    if not is_inside(src, safe.base(root)):
                                        raise GCError('unsafe_path', '%s -> %s' % (m.name, m.linkname))
                                    os.link(src, tmp)
                                except (OSError, TypeError):   # a cél nincs kibontva: a tartalmát írjuk ki
                                    _copy_stream(job, tf.extractfile(m), tmp)
                    # eszközfájlokat, FIFO-kat nem hozunk létre
                except LowSpace:
                    raise
                except MEMBER_ERRORS as e:
                    job.fail(e)


def _finish_tar(job, safe, root, dirs, links):
    # egy később lecserélt link miatt egy korábban még befelé mutató link is kifelé mutathat: az ilyet töröljük
    again = True
    while again:
        again = False
        for p in links:
            try:
                t = safe.at(p, root)
                if os.path.islink(t) and not is_inside(t, safe.base(root)):
                    job.error(job.t('unsafe_path', p))
                    os.unlink(t)
                    again = True
            except OSError:
                pass
    for target, m in reversed(dirs):    # a mappák jogai és dátuma a végén (különben nem írhatnánk beléjük)
        try:
            d = safe.folder(target, root)
            if os.path.islink(target) or not is_inside(d, safe.base(root)):
                continue
            if not IS_WIN:
                os.chmod(d, (m.mode & 0o777) | 0o700)
            os.utime(d, (m.mtime, m.mtime))
        except OSError:
            pass


def unpack_job(job, archives, dest, subdir, policy):
    dest = norm(dest)
    jobs = []
    for a in map(norm, archives):
        try:
            open(a, 'rb').close()              # ha nem olvasható, az legyen a hiba, ne a „nem támogatott”
        except OSError as e:
            job.fail(e)
            continue
        kind = arc_kind(a)
        if not kind:
            job.error(job.t('not_archive', a))
            continue
        root = os.path.join(dest, archive_base(os.path.basename(a))) if subdir else dest
        jobs.append((kind, a, root))
    job.set_running()
    for kind, a, root in jobs:
        job.check()
        os.makedirs(root, exist_ok=True)
        (unpack_zip if kind == 'zip' else unpack_tar)(job, a, root, policy)


# ------------------------------------------------------------------ archívum böngészése / browsing archives
# Az archívumon belüli útvonal „virtuális”: /home/x/a.zip/mappa/fajl.txt. A panel ugyanúgy kezeli,
# mint egy mappát; a tartalomjegyzéket a memóriában tartjuk, amíg az archívum nem változik.

def arc_kind(path):
    # a tar az első: az is_zipfile() a fájl végét nézi, így egy zipet tartalmazó kis tart is zipnek látna
    for kind, check in (('tar', tarfile.is_tarfile), ('zip', zipfile.is_zipfile)):
        try:
            if check(path):
                return kind
        except (OSError, EOFError, tarfile.TarError):
            pass
    return None


def split_arc(path):
    """(archívum, belső '/'-útvonal, fajta), ha az útvonal egy archívumba mutat, különben None."""
    p, rest = path, []
    while not os.path.exists(p):
        head, tail = os.path.split(p)
        if head == p or not tail:
            return None
        rest.append(tail)
        p = head
    if not os.path.isfile(p):
        return None
    kind = arc_kind(p)
    return (p, '/'.join(reversed(rest)), kind) if kind else None


def _zip_time(info):
    try:
        return time.mktime(info.date_time + (0, 0, -1))
    except (OverflowError, ValueError):
        return 0


MAX_INDEX = 500 * 1000 * 1000     # kb. bájt: jóval egymillió elem fölött


class ArcIndex:
    """Egy archívum tartalomjegyzéke mappánként: dirs[belső mappa][név] = [mappa?, méret, idő, jogok, link?, cél, tulaj, csoport]."""

    def __init__(self, path, kind):
        self.path, self.kind = path, kind
        self.dirs = {'': {}}
        self.files = {}                       # belső fájlútvonal -> eredeti tagnév
        self.chars = 0                        # az összes tárolt útvonal hossza
        self.dsize = collections.Counter()    # belső mappa -> a benne lévő fájlok összmérete
        if kind == 'zip':
            with zipfile.ZipFile(path) as zf:
                for info in zf.infolist():
                    mode = info.external_attr >> 16
                    is_dir = info.is_dir()
                    if not stat.S_IFMT(mode):
                        mode |= (stat.S_IFDIR | 0o755) if is_dir else (stat.S_IFREG | 0o644)
                    self._add(zip_name(info), info.filename, is_dir, info.file_size, _zip_time(info),
                              stat.filemode(mode), stat.S_ISLNK(mode), '', '', '')
        else:
            with tarfile.open(path, 'r:*') as tf:
                for m in tf:
                    ftype = stat.S_IFDIR if m.isdir() else stat.S_IFLNK if m.issym() else stat.S_IFREG
                    self._add(m.name, m.name, m.isdir(), m.size if m.isreg() else 0, m.mtime,
                              stat.filemode(ftype | (m.mode & 0o7777)), m.issym(),
                              m.linkname if (m.issym() or m.islnk()) else '', m.uname, m.gname)

    def _count(self, p):
        self.chars += len(p) + 200            # a bejegyzés többi része kb. ennyi
        if self.chars > MAX_INDEX:
            raise GCError('arc_too_big', self.path)

    def _bump(self, d, delta):
        while True:
            self.dsize[d] += delta
            if not d:
                return
            d = d.rpartition('/')[0]

    def _add(self, name, orig, is_dir, size, mtime, perm, is_link, link, owner, group):
        parts = clean_parts(name)
        if parts is None:
            return
        d = ''
        for comp in parts[:-1]:               # a hiányzó szülőmappák (a zipben gyakran nincsenek külön)
            sub = d + '/' + comp if d else comp
            if sub not in self.dirs:
                self._count(sub)
                self.dirs[sub] = {}
                self.dirs[d][comp] = [True, 0, mtime, 'drwxr-xr-x', False, '', '', '']
                self.files.pop(sub, None)
            d = sub
        leaf = parts[-1]
        full = d + '/' + leaf if d else leaf
        self._count(full)
        kids = self.dirs[d]
        if is_dir:
            self.dirs.setdefault(full, {})
            kids[leaf] = [True, 0, mtime, perm, False, '', owner, group]
            return
        if full in self.dirs:
            return
        old = kids.get(leaf)
        if old and not old[0]:                # ugyanaz a név többször (tar): az utolsó számít
            self._bump(d, -old[1])
        kids[leaf] = [False, size, mtime, perm, is_link, link, owner, group]
        self.files[full] = orig
        self._bump(d, size)

    def entries(self, inner):
        kids = self.dirs.get(inner)
        if kids is None:
            raise GCError('not_dir' if inner in self.files else 'not_found', arc_vpath(self.path, inner))
        out = []
        for n, (d, s, m, p, lnk, tgt, o, g) in kids.items():
            e = {'n': n, 'l': lnk, 'd': d, 's': s, 'm': m, 'b': None, 'p': p, 'o': o, 'g': g}
            if tgt:
                e['t'] = tgt
            if d:
                e['ds'] = self.dsize.get(inner + '/' + n if inner else n, 0)
            out.append(e)
        return out


ARC_CACHE = collections.OrderedDict()
ARC_LOCK = threading.Lock()


def arc_index(path, kind):
    st = os.stat(path)
    key = (path, st.st_mtime_ns, st.st_size)
    with ARC_LOCK:
        idx = ARC_CACHE.get(key)
        if idx is not None:
            ARC_CACHE.move_to_end(key)
            return idx
    try:
        idx = ArcIndex(path, kind)
    except (zipfile.BadZipFile, tarfile.TarError, EOFError, ValueError) as e:
        raise GCError('not_archive', '%s (%s)' % (path, e))
    with ARC_LOCK:
        for k in [k for k in ARC_CACHE if k[0] == path]:
            del ARC_CACHE[k]
        ARC_CACHE[key] = idx
        while len(ARC_CACHE) > 4:
            ARC_CACHE.popitem(last=False)
    return idx


def arc_vpath(arc, inner):
    return arc + os.sep + inner.replace('/', os.sep) if inner else arc


def list_arc(arc, inner, kind):
    idx = arc_index(arc, kind)
    inner = '/'.join(clean_parts(inner) or [])
    entries = idx.entries(inner)
    parent = arc_vpath(arc, inner.rpartition('/')[0]) if inner else os.path.dirname(arc)
    total, free = usage(os.path.dirname(arc))
    return {'path': arc_vpath(arc, inner), 'parent': parent, 'entries': entries,
            'total': total, 'free': free, 'archive': arc, 'inner': inner}


class _Member:
    """Archívumbeli fájl olvasásra; a close() az archívumot is lezárja."""

    def __init__(self, f, owner, size):
        self.f, self.owner, self.size = f, owner, size

    def read(self, n=-1):
        return self.f.read(n)

    def close(self):
        try:
            self.f.close()
        finally:
            self.owner.close()


def arc_open(arc, inner, kind):
    """Egy archívumbeli fájl megnyitása. A size None, ha előre nem tudható (tar hardlink)."""
    idx = arc_index(arc, kind)
    inner = '/'.join(clean_parts(inner) or [])
    if inner in idx.dirs:
        raise GCError('is_dir')
    orig = idx.files.get(inner)
    if orig is None:
        raise GCError('not_found', arc_vpath(arc, inner))
    if kind == 'zip':
        zf = zipfile.ZipFile(arc)
        try:
            info = zf.getinfo(orig)
            return _Member(zf.open(info), zf, info.file_size)
        except RuntimeError:
            zf.close()
            raise GCError('encrypted', inner)
        except BaseException:
            zf.close()
            raise
    tf = tarfile.open(arc, 'r:*')
    try:
        for m in tf:
            if m.name == orig and (m.isreg() or m.islnk() or m.issym()):
                f = tf.extractfile(m)
                if f is not None:
                    return _Member(f, tf, m.size if m.isreg() else None)
        raise GCError('not_found', arc_vpath(arc, inner))
    except BaseException:
        tf.close()
        raise


def refuse_special(path):
    """Eszközfájlt, FIFO-t nem nyitunk meg: örökre várhatna, vagy (pl. /dev/watchdog) már a megnyitása is árthat."""
    if os.path.exists(path) and not os.path.isfile(path):
        raise GCError('special_skipped', path)


def read_start(path, limit):
    """Egy fájl első limit bájtja és a teljes mérete – archívumon belül is."""
    if not os.path.lexists(path):
        s = split_arc(path)
        if s:
            f = arc_open(*s)
            try:
                data = f.read(limit)
            finally:
                f.close()
            return data, f.size if f.size is not None else len(data)
    if os.path.isdir(path):
        raise GCError('is_dir')
    refuse_special(path)
    with open(path, 'rb') as f:
        return f.read(limit), os.fstat(f.fileno()).st_size


def extract_job(job, arc, inner, kind, names, dest, policy):
    """Kiválasztott elemek kibontása egy archívum belső mappájából (a mappák tartalmával együtt)."""
    if not os.path.isdir(dest):
        raise GCError('target_missing', dest)
    pre = clean_parts(inner) or []
    sel, k = set(names), len(pre)

    def pick(parts):
        return parts[k:] if len(parts) > k and parts[:k] == pre and parts[k] in sel else None

    job.set_running()
    (unpack_zip if kind == 'zip' else unpack_tar)(job, arc, dest, policy, pick)
