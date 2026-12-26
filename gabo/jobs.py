"""Changing files: background jobs (copy, move, delete), permissions, multi-rename."""

import collections
import contextlib
import errno
import os
import secrets
import shutil
import stat
import threading
import time
import traceback

try:
    import grp
    import pwd
except ImportError:  # Windows – csak fejlesztéshez
    grp = pwd = None

from .common import COPY_CHUNK, HAS_SENDFILE, IS_ROOT, IS_WIN, POLICIES, Cancelled, errtext, GCError, norm, tr
from .listing import size_touch

# ------------------------------------------------------------------ háttérfeladatok (másolás, törlés)

JOBS = collections.OrderedDict()
JOBS_LOCK = threading.Lock()


class Job:
    def __init__(self, kind, title, lang):
        self.id = secrets.token_hex(6)
        self.lang = lang
        self.kind = kind
        self.title = title
        self.state = 'scan'
        self.total_bytes = self.done_bytes = 0
        self.total_files = self.done_files = 0
        self.cur_total = self.cur_done = 0
        self.current = ''
        self.errors = []
        self.error_count = 0
        self.started = time.time()
        self.run_started = None
        self.finished = None
        self.cancel = False
        self.dismissed = False
        self.ask = None
        self.answer = None
        self.answer_ev = threading.Event()
        self.samples = collections.deque(maxlen=64)
        with JOBS_LOCK:
            JOBS[self.id] = self

    def t(self, key, *args):
        return tr(self.lang, key, *args)

    def fail(self, e):
        self.error(errtext(e, self.lang))

    def error(self, msg):
        self.error_count += 1
        if len(self.errors) < 300:
            self.errors.append(msg)

    def check(self):
        if self.cancel:
            raise Cancelled()

    def tick(self, force=False):
        now = time.time()
        if force or not self.samples or now - self.samples[-1][0] >= 0.25:
            self.samples.append((now, self.done_bytes, self.done_files))

    def set_running(self):
        self.state = 'run'
        self.run_started = time.time()
        self.samples.clear()
        self.tick(True)

    def rates(self, now):
        """Pillanatnyi sebesség az utolsó ~5 másodperc alapján (bájt/s, fájl/s)."""
        if self.run_started is None:
            return 0.0, 0.0
        base = None
        for s in self.samples:
            if now - s[0] <= 5.0:
                base = s
                break
        if base is None:
            base = self.samples[-1] if self.samples else (self.run_started, 0, 0)
        if now - base[0] < 1.0:
            base = (self.run_started, 0, 0)
        dt = now - base[0]
        if dt <= 0:
            return 0.0, 0.0
        return (self.done_bytes - base[1]) / dt, (self.done_files - base[2]) / dt

    def to_json(self):
        now = time.time()
        bps, fps = self.rates(now) if self.finished is None else (0.0, 0.0)
        eta = None
        if self.state == 'run':
            if self.total_bytes > 0 and bps > 0:
                eta = max(0, self.total_bytes - self.done_bytes) / bps
            elif self.total_bytes == 0 and fps > 0:
                eta = max(0, self.total_files - self.done_files) / fps
        end = self.finished or now
        return {
            'id': self.id, 'kind': self.kind, 'title': self.title, 'state': self.state,
            'total_bytes': self.total_bytes, 'done_bytes': self.done_bytes,
            'total_files': self.total_files, 'done_files': self.done_files,
            'cur_total': self.cur_total, 'cur_done': self.cur_done, 'current': self.current,
            'speed': bps, 'fspeed': fps, 'eta': eta, 'elapsed': end - (self.run_started or self.started),
            'errors': self.errors[-50:], 'error_count': self.error_count, 'ask': self.ask,
            'finished': self.finished is not None,
        }


def start_job(job, fn, *args, touch=()):
    """touch: a feladat által módosított útvonalak; a végén a mappaméret-tárból kikerülnek."""
    def target():
        try:
            fn(job, *args)
        except Cancelled:
            pass
        except (GCError, OSError) as e:
            job.fail(e)
        except Exception as e:  # pragma: no cover
            traceback.print_exc()
            job.error(job.t('internal', repr(e)))
        finally:
            if job.cancel:
                job.state = 'cancelled'
            elif job.error_count:
                job.state = 'error'
            else:
                job.state = 'done'
            job.current = ''
            size_touch(touch)
            job.finished = time.time()
    threading.Thread(target=target, daemon=True, name='job-' + job.id).start()


def unique_name(path):
    d, name = os.path.split(path)
    base, ext = os.path.splitext(name)
    i = 2
    while True:
        cand = os.path.join(d, '%s (%d)%s' % (base, i, ext))
        if not os.path.lexists(cand):
            return cand
        i += 1


def is_inside(child, parent):
    child, parent = os.path.realpath(child), os.path.realpath(parent)
    return child == parent or child.startswith(parent.rstrip(os.sep) + os.sep)


def same_path(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def same_inode(a, b):
    """Ugyanaz a fájl-e (más útvonalon is: symlinkelt mappa, hardlink, bind mount)."""
    try:
        sa, sb = os.lstat(a), os.lstat(b)
    except OSError:
        return False
    return (sa.st_dev, sa.st_ino) == (sb.st_dev, sb.st_ino) and sa.st_ino != 0


def same_dir_entry(a, b):
    """Ugyanaz a könyvtárbejegyzés-e (pl. symlinkelt mappán át), nem csak két hardlink ugyanarra a fájlra."""
    pa, pb = os.path.realpath(os.path.dirname(a)), os.path.realpath(os.path.dirname(b))
    if os.path.normcase(pa) != os.path.normcase(pb):
        return False
    na, nb = os.path.basename(a), os.path.basename(b)
    return na == nb or na.lower() == nb.lower()      # kis/nagybetűre nem érzékeny fájlrendszeren is


# Más helyi felhasználó által is írható mappában a már ellenőrzött útvonalat egy linkre cserélhetik. Ahol lehet
# (Linux), ezért nem útvonallal, hanem nyitott mappához viszonyítva, a linkeket nem követve dolgozunk.
HAS_DIRFD = hasattr(os, 'O_PATH') and hasattr(os, 'fwalk') and os.path.isdir('/proc/self/fd')


def open_dir(path, fd=None, flags=0):
    return os.open(path, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC | flags, dir_fd=fd)


@contextlib.contextmanager
def dir_handle(path):
    fd = open_dir(path)
    try:
        yield fd
    finally:
        os.close(fd)


class SafePaths:
    """Útvonal helyett a nyitott szülőmappán át vezető út (/proc/self/fd/N/név): azt közben nem téríthetik el.
    A base mappát egyszer nyitjuk meg; onnan lefelé a links dönt a linkekről: None – hiba, 'own' – a saját és
    a root linkjét követjük, 'inside' – azt, ami a base alá mutat. Ahol ez nem megy (nem Linux), a sima útvonalat adja.
    Az utak a következő néhány hívásig érvényesek."""

    def __init__(self):
        self.bases, self.open = {}, collections.OrderedDict()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        for fd in (*self.bases.values(), *self.open.values()):
            os.close(fd)

    def base(self, path):
        if not HAS_DIRFD:
            return path
        if path not in self.bases:
            self.bases[path] = open_dir(path)
        return '/proc/self/fd/%d' % self.bases[path]

    def at(self, path, base, links=None, make=False):
        folder, name = os.path.split(path)
        return os.path.join(self.folder(folder, base, links, make), name)

    def folder(self, path, base, links=None, make=False):
        """Maga a mappa. make: a hiányzó mappákat létrehozza."""
        top = self.base(base)
        if path == base or not HAS_DIRFD:
            return top if HAS_DIRFD else path
        key = (path, base, links)
        if key in self.open:
            self.open.move_to_end(key)
            return '/proc/self/fd/%d' % self.open[key]
        fd = os.dup(self.bases[base])
        try:
            for comp in os.path.relpath(path, base).split(os.sep):
                try:
                    sub = open_dir(comp, fd, os.O_NOFOLLOW)
                except FileNotFoundError:
                    if not make:
                        raise
                    os.mkdir(comp, dir_fd=fd)
                    sub = open_dir(comp, fd, os.O_NOFOLLOW)
                except NotADirectoryError:
                    if not links or not stat.S_ISLNK(os.stat(comp, dir_fd=fd, follow_symlinks=False).st_mode):
                        raise
                    sub = self._follow(comp, fd, top, links, path)
                    key = object()               # a linket közben másik válthatja fel: nem jegyezzük meg
                os.close(fd)
                fd = sub
        except BaseException as e:
            os.close(fd)
            if isinstance(e, OSError):
                e.filename = path
            raise
        self.open[key] = fd
        if len(self.open) > 4:
            os.close(self.open.popitem(last=False)[1])
        return '/proc/self/fd/%d' % fd

    @staticmethod
    def _follow(name, fd, top, links, path):
        if links == 'own':
            link = os.open(name, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
            try:                                 # a megvizsgált linket követjük, nem azt, ami közben a helyére került
                if os.fstat(link).st_uid not in (0, os.geteuid()):
                    raise GCError('link_target', path)
                return open_dir(os.readlink('', dir_fd=link), fd)
            finally:
                os.close(link)
        sub = open_dir(name, fd)
        if not is_inside('/proc/self/fd/%d' % sub, top):
            os.close(sub)
            raise GCError('unsafe_path', path)
        return sub


def create_private(path):
    """Új fájl, amit a végleges jogok beállításáig csak a tulajdonosa olvashat."""
    return open(path, 'xb', opener=lambda p, flags: os.open(p, flags, 0o600))


def open_regular(path):
    """Forrásfájl olvasásra: ha a felmérés óta linkre vagy speciális fájlra cserélték, hiba."""
    def opener(p, flags):
        return os.open(p, flags | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0))
    f = open(path, 'rb', opener=opener)
    if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
        f.close()
        raise OSError(errno.EINVAL, os.strerror(errno.EINVAL), path)
    return f


def foreign_link(path):
    """Más felhasználó linkje-e: azt a célban nem követjük, mert bárhová vezethet (a saját és a root linkjét igen)."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) and not IS_WIN and st.st_uid not in (0, os.geteuid())


@contextlib.contextmanager
def atomic_path(dst):
    """Ideiglenes útvonalat ad a cél mappájában, és csak a blokk sikeres végén cseréli le vele a célt:
    hibánál, megszakításkor, betelt lemeznél a korábbi célfájl épen marad. A név véletlen, így a
    felhasználó fájljával vagy egy párhuzamos művelettel nem ütközik."""
    tmp = os.path.join(os.path.dirname(dst), '.%s.gcpart' % secrets.token_hex(8))
    try:
        yield tmp
        os.replace(tmp, dst)
    finally:      # siker után is: ha a cél ugyanannak a fájlnak a hardlinkje, a rename nem csinál semmit
        try:
            os.unlink(tmp)
        except OSError:
            pass


def copy_file(job, src, dst, size):
    job.cur_total, job.cur_done = size, 0
    start_bytes = job.done_bytes
    try:
        with atomic_path(dst) as tmp:
            with open_regular(src) as fi, create_private(tmp) as fo:
                _copy_data(job, fi, fo)
                if HAS_DIRFD:              # a nyitott fájlokon, nem útvonallal: közben egyiket sem cserélhetik ki
                    fo.flush()
                    _copy_meta(fi.fileno(), fo.fileno())
            if not HAS_DIRFD:              # a macOS copystat-ja nem fogad el leírót
                _copy_meta(src, tmp)
    except BaseException:
        job.done_bytes = start_bytes + size
        raise


def _copy_meta(src, tmp):
    """(útvonal vagy fájlleíró) Tulajdonos (rootként, mint a cp -a), jogok, dátumok. Előbb a tulajdonos:
    a chown törli a setuid/setgid bitet, és egy másé volt setuid fájl egy pillanatra sem lehet a miénk (rootként az root jogot adna)."""
    st = os.stat(src)
    if IS_ROOT:
        try:
            os.chown(tmp, st.st_uid, st.st_gid)
            same_owner = True
        except OSError:
            same_owner = False
    else:
        same_owner = IS_WIN or st.st_uid == os.geteuid()
    try:
        if same_owner:
            shutil.copystat(src, tmp)
        else:                    # a setuid/setgid bit nélkül
            os.chmod(tmp, st.st_mode & 0o777)
            os.utime(tmp, ns=(st.st_atime_ns, st.st_mtime_ns))
    except OSError:              # pl. a dátum nem állítható: legalább a jogok legyenek meg (a fájl 0600-zal készült)
        try:
            os.chmod(tmp, st.st_mode & 0o777)
        except OSError:
            pass


def _copy_data(job, fi, fo):
    done = 0
    use_sendfile = HAS_SENDFILE
    if use_sendfile:
        try:
            while True:
                job.check()
                n = os.sendfile(fo.fileno(), fi.fileno(), done, COPY_CHUNK)
                if n == 0:
                    break
                done += n
                job.done_bytes += n
                job.cur_done = done
                job.tick()
        except OSError as e:
            if done or e.errno not in (errno.EINVAL, errno.ENOSYS, getattr(errno, 'EOPNOTSUPP', -1)):
                raise
            use_sendfile = False
    if not use_sendfile:
        buf = bytearray(4 << 20)
        mv = memoryview(buf)
        while True:
            job.check()
            n = fi.readinto(buf)
            if not n:
                break
            fo.write(mv[:n])
            done += n
            job.done_bytes += n
            job.cur_done = done
            job.tick()


def _keep_owner(src, dst):
    try:
        st = os.lstat(src)
        os.lchown(dst, st.st_uid, st.st_gid)
    except OSError:
        pass


def _copy_dir_meta(src, dst, made):
    """Mappa jogai, dátuma, és ha mi hoztuk létre (rootként), a tulajdonosa."""
    try:
        st = os.stat(src)
        if IS_ROOT and made:
            try:
                os.chown(dst, st.st_uid, st.st_gid)
            except OSError:
                pass
        try:
            shutil.copystat(src, dst)
        except OSError:
            if made:
                os.chmod(dst, st.st_mode & 0o777)
    except OSError:
        pass


def copy_job(job, sources, dest, move, policy):
    with SafePaths() as safe:
        _copy_job(job, safe, sources, dest, move, policy)


def _copy_job(job, safe, sources, dest, move, policy):
    sources = [norm(s) for s in sources]
    dest = norm(dest)
    if os.path.isdir(dest):
        plan = [(s, os.path.join(dest, os.path.basename(s))) for s in sources]
    elif len(sources) == 1:
        if not os.path.isdir(os.path.dirname(dest)):
            raise GCError('target_missing', os.path.dirname(dest))
        plan = [(sources[0], dest)]          # másolás/áthelyezés új néven
    else:
        os.makedirs(dest)
        plan = [(s, os.path.join(dest, os.path.basename(s))) for s in sources]

    rest = []
    for s, d in plan:
        job.check()
        if not os.path.lexists(s):
            job.error(job.t('not_found', s))
            continue
        if same_path(s, d):
            if move:
                continue                       # önmagára mozgatás: nincs teendő
            d = unique_name(d)                 # ugyanabba a mappába másolás: „név (2)”
        if os.path.isdir(s) and not os.path.islink(s) and is_inside(d, s):
            job.error(job.t('self_copy', s))
            continue
        try:
            ss, dd = safe.at(s, os.path.dirname(s)), safe.at(d, os.path.dirname(d))
            if move and not os.path.lexists(dd):
                os.rename(ss, dd)              # azonos fájlrendszeren azonnali
                job.total_files += 1
                job.done_files += 1
                continue
        except OSError as e:
            if e.errno != errno.EXDEV:
                job.fail(e)
                continue
        rest.append((s, d))

    # --- felmérés: mit kell másolni, mekkora
    ops = []   # [típus, forrás, cél, méret, sikeres, a kijelölt elem mappája, a célmappa]
    for top, d in rest:
        bases = os.path.dirname(top), os.path.dirname(d)
        stack = [(top, d)]
        while stack:
            job.check()
            ss, dd = stack.pop()
            try:
                st = os.lstat(ss)
            except OSError as e:
                job.fail(e)
                continue
            if stat.S_ISLNK(st.st_mode):
                ops.append(['link', ss, dd, 0, False, *bases])
                job.total_files += 1
            elif stat.S_ISDIR(st.st_mode):
                ops.append(['dir', ss, dd, 0, False, *bases])
                try:
                    names = sorted(os.listdir(ss), reverse=True)
                except OSError as e:
                    job.fail(e)
                    continue
                for n in names:
                    stack.append((os.path.join(ss, n), os.path.join(dd, n)))
            elif stat.S_ISREG(st.st_mode):
                ops.append(['file', ss, dd, st.st_size, False, *bases])
                job.total_files += 1
                job.total_bytes += st.st_size
            else:
                job.error(job.t('special_skipped', ss))

    conflicts = [op for op in ops if op[0] != 'dir' and os.path.lexists(op[2])]
    if conflicts and policy == 'ask':
        job.state = 'ask'
        job.ask = {'count': len(conflicts), 'sample': [os.path.basename(c[2]) for c in conflicts[:5]]}
        job.answer_ev.wait()
        job.ask = None
        policy = job.answer
        if job.cancel or policy not in POLICIES[1:]:
            job.cancel = True
            raise Cancelled()

    job.set_running()
    made = set()                   # az általunk létrehozott mappák
    barred = set()                 # célmappák, amikbe nem írunk (idegen link van a helyükön)
    for op in ops:
        kind, src, dst, size, _, sbase, dbase = op
        if job.cancel:
            break
        job.current = src
        before = job.done_bytes
        try:
            if os.path.dirname(dst) in barred:     # a hibát a mappájánál már jeleztük
                if kind == 'dir':
                    barred.add(dst)
                else:
                    job.done_bytes += size
                    job.done_files += 1
                continue
            s, d = safe.at(src, sbase), safe.at(dst, dbase, 'own')
            if kind == 'dir':
                if foreign_link(d):
                    barred.add(dst)
                    raise GCError('link_target', dst)
                if not os.path.isdir(d):
                    os.mkdir(d, 0o700)             # a végleges jogokat a végén kapja meg
                    made.add(dst)
                op[4] = True
                continue
            if os.path.lexists(d) and same_inode(s, d):
                # Ugyanaz a fájl. Felülírni nem szabad: írás közben kiürülne (áthelyezésnél utána törlődne is).
                if same_dir_entry(s, d):        # ugyanaz a bejegyzés más úton (symlinkelt mappa): nincs teendő
                    raise GCError('same_file', dst)
                # Hardlink: a célban már ott van a tartalom. Másolásnál kész; áthelyezésnél csak a forrás
                # nevét töröljük – a cél (és a tartalom) megmarad, pont mint egy sikeres áthelyezés után.
                if move:
                    os.unlink(s)
                job.done_bytes += size
                job.done_files += 1
                job.tick()
                continue
            if os.path.lexists(d):
                if policy == 'skip' or (policy == 'newer' and os.lstat(d).st_mtime >= os.lstat(s).st_mtime):
                    job.done_bytes += size
                    job.done_files += 1
                    job.tick()
                    continue
                if policy == 'rename':
                    d = unique_name(d)
                elif os.path.isdir(d) and not os.path.islink(d):
                    raise GCError('dir_exists', dst)
                elif os.path.islink(d) or kind == 'link':
                    os.unlink(d)
            if kind == 'link':
                os.symlink(os.readlink(s), d)
                if IS_ROOT:
                    _keep_owner(s, d)
            else:
                copy_file(job, s, d, size)
            op[4] = True
            job.done_files += 1
        except Cancelled:
            break
        except (OSError, GCError) as e:
            job.fail(e)
            job.done_bytes = before + size
            job.done_files += 1
        job.tick()

    for kind, src, dst, _, ok, sbase, dbase in reversed(ops):       # mappák tulajdonosa (rootként), jogai és dátuma
        if kind == 'dir' and ok:
            try:
                target = safe.folder(dst, dbase, None if dst in made else 'own')
                _copy_dir_meta(safe.folder(src, sbase), target, dst in made)
            except (OSError, GCError):
                pass

    if move and not job.cancel:    # áthelyezésnél a sikeresen átmásolt forrás törlése
        job.current = job.t('deleting_source')
        for kind, src, _, _, ok, sbase, _ in reversed(ops):
            if not ok:
                continue
            try:
                (os.rmdir if kind == 'dir' else os.unlink)(safe.at(src, sbase))
            except OSError as e:
                if kind != 'dir':
                    job.fail(e)


def delete_job(job, paths):
    items = []   # (mappa-e, útvonal) – alulról felfelé sorrendben
    tops, parents = [], {}
    with contextlib.ExitStack() as stack:
        for p in map(norm, paths):
            job.check()
            if not os.path.lexists(p):
                job.error(job.t('not_found', p))
                continue
            d = os.path.dirname(p)
            if HAS_DIRFD and d not in parents:
                parents[d] = stack.enter_context(dir_handle(d))
            tops.append((p, parents.get(d)))
            if os.path.isdir(p) and not os.path.islink(p):
                for root, dirs, files in os.walk(p, topdown=False, onerror=job.fail):
                    job.check()
                    items.extend((False, os.path.join(root, f)) for f in files)
                    items.extend((False, os.path.join(root, d)) for d in dirs if os.path.islink(os.path.join(root, d)))
                    items.append((True, root))
                    job.total_files = len(items)
            else:
                items.append((False, p))
            job.total_files = len(items)
        job.set_running()
        if HAS_DIRFD:
            for p, fd in tops:
                _delete_tree(job, p, fd)
            return
        for is_dir, path in items:
            _delete_one(job, path, is_dir)


def _delete_one(job, path, is_dir, name=None, fd=None):
    job.check()
    job.current = path
    try:
        (os.rmdir if is_dir else os.unlink)(name or path, dir_fd=fd)
    except OSError as e:
        job.fail(e)
    job.done_files += 1
    job.tick()


def _delete_tree(job, path, pfd):
    """Törlés a szülőmappa leírójához (pfd) viszonyítva; a felmérés óta linkre cserélt mappába nem lép be."""
    def is_dir(name, fd):
        try:
            return stat.S_ISDIR(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode)
        except OSError:
            return False

    parent, name = os.path.split(path)
    if is_dir(name, pfd):
        # az olvashatatlan mappák hibáját a felmérés már jelezte
        for root, dirs, files, fd in os.fwalk(name, topdown=False, dir_fd=pfd):
            for n in files + dirs:
                _delete_one(job, os.path.join(parent, root, n), is_dir(n, fd), n, fd)
    _delete_one(job, path, is_dir(name, pfd), name, pfd)


# ------------------------------------------------------------------ jogosultságok

def do_chmod(paths, mode, recursive, owner, group, lang, special=False):
    """special: a mode a setuid/setgid/sticky bitet is megadja (négyjegyű); különben azok maradnak, ahogy vannak."""
    mask = 0o7777 if special else 0o777
    uid = gid = -1
    if (owner or group) and not hasattr(os, 'chown'):
        raise GCError('chown_unsupported')
    if owner:
        try:
            uid = int(owner) if owner.isdigit() else pwd.getpwnam(owner).pw_uid
        except KeyError:
            raise GCError('unknown_user', owner)
    if group:
        try:
            gid = int(group) if group.isdigit() else grp.getgrnam(group).gr_gid
        except KeyError:
            raise GCError('unknown_group', group)
    errors = []
    count = [0]

    def one(p, dfd=None, shown=None):
        fd, shown = None, shown or p
        try:
            if HAS_DIRFD:       # a megnyitott elemen dolgozunk (nem az útvonalán): közben nem cserélhetik linkre
                fd = os.open(p, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=dfd)
            st = os.lstat(p) if fd is None else os.fstat(fd)
            is_link = stat.S_ISLNK(st.st_mode)
            if fd is not None and not is_link:
                p = '/proc/self/fd/%d' % fd
            if uid not in (-1, st.st_uid) or gid not in (-1, st.st_gid):
                if is_link:
                    os.chown(p, uid, gid, dir_fd=dfd, follow_symlinks=False)
                else:           # törli a fájl setuid/setgid bitjét; nem is tesszük vissza: az új tulajdonos jogát adná
                    os.chown(p, uid, gid)
                    st = os.stat(p)
            if not stat.S_ISLNK(st.st_mode) and mode is not None:
                m = mode & mask
                if recursive and stat.S_ISDIR(st.st_mode):
                    m |= (m & 0o444) >> 2          # mappák x jogot kapnak, ahol r van
                os.chmod(p, (stat.S_IMODE(st.st_mode) & ~mask) | m)
            count[0] += 1
        except OSError as e:
            e.filename = shown
            errors.append(errtext(e, lang))
        finally:
            if fd is not None:
                os.close(fd)

    for p in map(norm, paths):
        if not HAS_DIRFD:
            one(p)
            if recursive and os.path.isdir(p) and not os.path.islink(p):
                for root, dirs, files in os.walk(p):
                    for n in dirs + files:
                        one(os.path.join(root, n))
            continue
        with dir_handle(os.path.dirname(p)) as pfd:
            name = os.path.basename(p) or '.'
            one(name, pfd, p)
            if recursive and os.path.isdir(p) and not os.path.islink(p):
                for root, dirs, files, fd in os.fwalk(name, dir_fd=pfd):
                    for n in dirs + files:
                        one(n, fd, os.path.join(os.path.dirname(p), root, n))
    return {'count': count[0], 'errors': errors[:100], 'error_count': len(errors)}


# ------------------------------------------------------------------ csoportos átnevezés / multi-rename

MAX_RENAME = 50000


def valid_name(name):
    return (isinstance(name, str) and name not in ('', '.', '..') and '/' not in name and '\0' not in name
            and not (IS_WIN and ('\\' in name or ':' in name)) and len(os.fsencode(name)) <= 255)


def same_entry(a, b):
    """Ugyanaz a bejegyzés-e (kis/nagybetűre nem érzékeny fájlrendszeren a csak betűméretben eltérő név)."""
    return same_inode(a, b) and os.path.basename(a).lower() == os.path.basename(b).lower()


def multi_rename(base, pairs, lang=None):
    """Egy mappán belüli átnevezések; láncok (a→b, b→c) és körök (a→b, b→a) is működnek.
    Előbb mindent ellenőriz, és ha bármi gond van, semmit nem nevez át."""
    if not os.path.isdir(base):
        raise GCError('not_dir', base)
    if len(pairs) > MAX_RENAME:
        raise GCError('too_many', MAX_RENAME)
    todo = collections.OrderedDict()
    for p in pairs:
        if not isinstance(p, (list, tuple)) or len(p) != 2:
            raise GCError('bad_json')
        src, dst = p
        for n in (src, dst):
            if not valid_name(n):
                raise GCError('bad_name_x', str(n))
        if src in todo:
            raise GCError('dup_target', src)
        if src != dst:
            todo[src] = dst
    seen = set()
    for src, dst in todo.items():
        if not os.path.lexists(os.path.join(base, src)):
            raise GCError('not_found', src)
        key = dst.lower() if IS_WIN else dst
        if key in seen:
            raise GCError('dup_target', dst)
        seen.add(key)
        full = os.path.join(base, dst)
        if dst not in todo and os.path.lexists(full) and not same_entry(os.path.join(base, src), full):
            raise GCError('exists', dst)

    done, errors, orig = [], [], {}
    pending = todo
    while pending:
        progress = False
        for src, dst in list(pending.items()):
            if dst in pending:                       # a cél még foglalt: egy másik elem vár átnevezésre
                continue
            del pending[src]
            progress = True
            a, b = os.path.join(base, src), os.path.join(base, dst)
            first = orig.pop(src, src)
            try:
                if os.path.lexists(b) and not same_entry(a, b):   # az os.rename felülírná!
                    raise GCError('exists', dst)
                os.rename(a, b)
                done.append([first, dst])
            except (OSError, GCError) as e:
                errors.append('%s → %s: %s' % (first, dst, errtext(e, lang)))
                if first != src:                     # ideiglenes névről vissza az eredetire, ha lehet
                    try:
                        if not os.path.lexists(os.path.join(base, first)):
                            os.rename(a, os.path.join(base, first))
                    except OSError:
                        pass
        if not progress:                             # kör: az egyiket ideiglenes névre tesszük
            src, dst = next(iter(pending.items()))
            tmp = '.gc-rename-%s' % secrets.token_hex(4)
            try:
                os.rename(os.path.join(base, src), os.path.join(base, tmp))
                orig[tmp] = orig.pop(src, src)
                pending[tmp] = dst
            except OSError as e:
                errors.append('%s → %s: %s' % (src, dst, errtext(e, lang)))
            del pending[src]
    return {'done': done, 'errors': errors}
