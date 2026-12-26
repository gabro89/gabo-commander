"""Server tests (standard library only):  python3 -m unittest discover tests"""
import errno
import http.client
import io
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
import urllib.parse
import zipfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from gabo import archives, auth, common, jobs, web  # noqa: E402


def write(path, data=b''):
    with open(path, 'wb') as f:
        f.write(data)


def read(path):
    with open(path, 'rb') as f:
        return f.read()


class TempDir(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = os.path.realpath(tmp.name)
        self.job = jobs.Job('test', 'test', 'en')

    def path(self, *parts):
        return os.path.join(self.dir, *parts)

    def mkdir(self, *names):
        os.mkdir(self.path(*names))
        return self.path(*names)

    def need_symlinks(self):
        try:
            os.symlink('x', self.path('probe'))
        except (OSError, NotImplementedError):
            self.skipTest('no symlinks here')
        os.unlink(self.path('probe'))

    def assertNoTemp(self):
        left = [f for _, _, files in os.walk(self.dir) for f in files if f.endswith('.gcpart')]
        self.assertEqual(left, [])


class Unpack(TempDir):
    def tar(self, *members):
        """members: (name, bytes) = file, (name, 'target') = symlink, (name, ['target']) = hardlink"""
        with tarfile.open(self.path('t.tar'), 'w') as tf:
            for name, what in members:
                ti = tarfile.TarInfo(name)
                if isinstance(what, bytes):
                    ti.size = len(what)
                    tf.addfile(ti, io.BytesIO(what))
                    continue
                ti.type = tarfile.SYMTYPE if isinstance(what, str) else tarfile.LNKTYPE
                ti.linkname = what if isinstance(what, str) else what[0]
                tf.addfile(ti)
        return self.path('t.tar')

    @unittest.skipIf(common.IS_WIN, 'POSIX path resolution')
    def test_chained_symlinks_cannot_escape(self):
        for links in ([('a', '.'), ('b', 'a/..')], [('b', 'a/..'), ('a', '.')]):
            with self.subTest(links=links), tempfile.TemporaryDirectory(dir=self.dir) as d:
                root = os.path.join(d, 'out')
                os.mkdir(root)
                job = jobs.Job('test', 'test', 'en')
                arc = self.tar(*links, ('b/pwned.txt', b'x'), ('ok.txt', b'ok'))
                archives.unpack_tar(job, arc, root, 'overwrite')
                self.assertFalse(os.path.exists(os.path.join(d, 'pwned.txt')))
                self.assertEqual(read(os.path.join(root, 'ok.txt')), b'ok')
                self.assertTrue(job.error_count)

    def test_existing_symlink_out_of_target_is_refused(self):
        self.need_symlinks()
        root, outside = self.mkdir('out'), self.mkdir('outside')
        os.symlink(outside, os.path.join(root, 'd'), target_is_directory=True)
        archives.unpack_tar(self.job, self.tar(('d/f', b'x')), root, 'overwrite')
        with zipfile.ZipFile(self.path('z.zip'), 'w') as zf:
            zf.writestr('d/f', 'x')
        archives.unpack_zip(self.job, self.path('z.zip'), root, 'overwrite')
        self.assertEqual(os.listdir(outside), [])
        self.assertEqual(self.job.error_count, 2)

    def test_normal_links(self):
        self.need_symlinks()
        root = self.mkdir('out')
        arc = self.tar(('d/f', b'data'), ('d/s', 'f'), ('h', ['d/f']))
        for _ in range(2):      # the second time over the existing files
            archives.unpack_tar(self.job, arc, root, 'overwrite')
        self.assertEqual(self.job.errors, [])
        self.assertEqual(os.readlink(os.path.join(root, 'd', 's')), 'f')
        self.assertTrue(jobs.same_inode(os.path.join(root, 'h'), os.path.join(root, 'd', 'f')))
        self.assertNoTemp()

    def test_damaged_zip_member(self):
        arc, root = self.path('z.zip'), self.mkdir('out')
        with zipfile.ZipFile(arc, 'w') as zf:
            zf.writestr('one.txt', 'AAAAAAAA')
            zf.writestr('two.txt', 'BBBB')
        write(arc, read(arc).replace(b'AAAAAAAA', b'AAAAAAAZ'))
        write(os.path.join(root, 'one.txt'), b'original')
        archives.unpack_zip(self.job, arc, root, 'overwrite')
        self.assertEqual(read(os.path.join(root, 'one.txt')), b'original')
        self.assertEqual(read(os.path.join(root, 'two.txt')), b'BBBB')
        self.assertEqual(self.job.error_count, 1)
        self.assertNoTemp()


    def test_name_of_only_dots_stays_in_the_target(self):
        for name in ('...zip', '..zip', '.. .zip', '...tar.gz'):
            self.assertEqual(archives.archive_base(name), 'archive')
        self.assertEqual(archives.archive_base('a.tar.gz'), 'a')

    @unittest.skipIf(common.IS_WIN, 'needs statvfs')
    def test_stops_before_the_disk_is_full(self):
        with zipfile.ZipFile(self.path('z.zip'), 'w') as zf:
            for n in 'abc':
                zf.writestr(n, b'x')
        self.mkdir('out')
        real = os.statvfs(self.dir)
        low = mock.Mock(f_bavail=1, f_frsize=4096, f_blocks=real.f_blocks, f_files=0, f_favail=0)
        for arc, fn in ((self.path('z.zip'), archives.unpack_zip), (self.tar(('a', b'x'), ('b', b'x')), archives.unpack_tar)):
            with mock.patch.object(os, 'statvfs', return_value=low), self.assertRaises(common.GCError):
                fn(self.job, arc, self.path('out'), 'overwrite')
        self.assertEqual(os.listdir(self.path('out')), [])

    def test_very_deep_name_is_not_indexed(self):
        with zipfile.ZipFile(self.path('z.zip'), 'w') as zf:
            zf.writestr('a/' * 30000 + 'f', b'')
            zf.writestr('ok', b'')
        self.assertEqual(list(archives.ArcIndex(self.path('z.zip'), 'zip').dirs), [''])
        with mock.patch.object(archives, 'MAX_INDEX', 100), self.assertRaises(common.GCError):
            archives.ArcIndex(self.path('z.zip'), 'zip')

    @unittest.skipIf(common.IS_WIN, 'POSIX path resolution')
    def test_replaced_link_cannot_redirect_folder_modes(self):
        root, outside = self.mkdir('out'), self.mkdir('outside')
        victim = self.mkdir('outside', 'victim')
        os.chmod(victim, 0o755)
        deep = 'x/y'
        with tarfile.open(self.path('t.tar'), 'w') as tf:
            def add(name, link=None):
                ti = tarfile.TarInfo(name)
                ti.type, ti.linkname, ti.mode = (tarfile.SYMTYPE, link, 0o777) if link else (tarfile.DIRTYPE, '', 0o777)
                tf.addfile(ti)
            for n in ('x', deep, 'outside'):
                add(n)
            add('c', deep)
            add('d', 'c/../../outside')       # x/y/../../outside = out/outside; with c -> x it is out/../outside
            add('d/victim')
            add('c', 'x')
        archives.unpack_tar(self.job, self.path('t.tar'), root, 'overwrite')
        self.assertEqual(stat.S_IMODE(os.stat(victim).st_mode), 0o755)
        for n in os.listdir(root):
            self.assertTrue(jobs.is_inside(os.path.join(root, n), root), n)
        self.assertEqual(os.listdir(outside), ['victim'])

    @unittest.skipIf(common.IS_WIN, 'POSIX permissions')
    def test_modes_after_unpacking(self):
        for kind in ('zip', 'tar'):
            src, root = self.mkdir('s' + kind), self.mkdir('o' + kind)
            os.mkdir(os.path.join(src, 'd'))
            write(os.path.join(src, 'd', 'f'), b'x')
            os.chmod(os.path.join(src, 'd', 'f'), 0o640)
            os.utime(os.path.join(src, 'd', 'f'), (1e9, 1e9))
            arc = self.path('a.' + kind)
            jobs_ok = jobs.Job('test', 'test', 'en')
            archives.pack_job(jobs_ok, [src], arc, kind)
            archives.unpack_job(jobs_ok, [arc], root, False, 'overwrite')
            st = os.stat(os.path.join(root, 's' + kind, 'd', 'f'))
            self.assertEqual((stat.S_IMODE(st.st_mode), st.st_mtime, jobs_ok.errors), (0o640, 1e9, []))


class CopyAndPack(TempDir):
    def test_users_gcpart_file_survives_copy(self):
        write(self.path('s'), b'new')
        d = self.mkdir('d')
        write(os.path.join(d, 's.gcpart'), b'mine')
        jobs.copy_job(self.job, [self.path('s')], d, False, 'overwrite')
        self.assertEqual(read(os.path.join(d, 's.gcpart')), b'mine')
        self.assertEqual(read(os.path.join(d, 's')), b'new')

    def test_cancelled_copy_keeps_target(self):
        write(self.path('s'), b'new')
        write(self.path('t'), b'old')
        self.job.cancel = True
        with self.assertRaises(common.Cancelled):
            jobs.copy_file(self.job, self.path('s'), self.path('t'), 3)
        self.assertEqual(read(self.path('t')), b'old')
        self.assertNoTemp()

    def test_file_shrinking_while_packed(self):
        src = self.mkdir('src')
        write(os.path.join(src, 'a.log'), b'x' * 50000)
        write(os.path.join(src, 'b.txt'), b'keep')
        orig = tarfile.TarFile.gettarinfo

        def shrink(tf, name=None, arcname=None, fileobj=None):
            ti = orig(tf, name, arcname, fileobj)
            if name.endswith('a.log'):
                write(name, b'x' * 100)
            return ti

        with mock.patch.object(tarfile.TarFile, 'gettarinfo', shrink):
            archives.pack_job(self.job, [src], self.path('t.tar'), 'tar')
        with tarfile.open(self.path('t.tar')) as tf:
            self.assertEqual(tf.extractfile('src/b.txt').read(), b'keep')
            self.assertEqual(tf.extractfile('src/a.log').read(), b'x' * 100 + bytes(49900))
        self.assertEqual(self.job.error_count, 1)


    def test_tar_holding_a_zip(self):
        z = io.BytesIO()
        with zipfile.ZipFile(z, 'w') as zf:
            zf.writestr('inner', 'x')
        write(self.path('in.zip'), z.getvalue())
        with tarfile.open(self.path('t.tar'), 'w') as tf:
            tf.add(self.path('in.zip'), 'in.zip')
        self.assertEqual(archives.arc_kind(self.path('t.tar')), 'tar')
        self.assertEqual(archives.arc_kind(self.path('in.zip')), 'zip')
        write(self.path('x'), b'neither')
        self.assertIsNone(archives.arc_kind(self.path('x')))
        archives.unpack_job(self.job, [self.path('t.tar'), self.path('missing')], self.path('out'), False, 'overwrite')
        self.assertEqual(os.listdir(self.path('out')), ['in.zip'])
        self.assertEqual(self.job.error_count, 1)

    def test_root_copy_keeps_folder_owner(self):
        src = self.mkdir('src')
        os.mkdir(os.path.join(src, 'new'))
        os.mkdir(os.path.join(src, 'old'))
        os.makedirs(self.path('dst', 'src', 'old'))
        seen = []
        with mock.patch.object(jobs, 'IS_ROOT', True), \
                mock.patch.object(os, 'chown', lambda p, *_: seen.append(os.path.realpath(p)), create=True):
            jobs.copy_job(self.job, [src], self.path('dst'), False, 'overwrite')
        self.assertEqual(seen, [self.path('dst', 'src', 'new')])
        self.assertEqual(self.job.errors, [])


    @unittest.skipIf(common.IS_WIN, 'POSIX permissions')
    def test_setuid_only_with_the_same_owner(self):
        src = self.path('src')
        write(src, b'x')
        os.chmod(src, 0o4755)
        uid = os.getuid()
        for root, chown, want in ((True, None, 0o4755), (True, OSError(errno.EPERM, 'no'), 0o755), (False, None, 0o4755)):
            write(self.path('tmp'))
            with mock.patch.object(jobs, 'IS_ROOT', root), mock.patch.object(os, 'chown', side_effect=chown):
                jobs._copy_meta(src, self.path('tmp'))
            self.assertEqual(stat.S_IMODE(os.stat(self.path('tmp')).st_mode), want)
        write(self.path('tmp'))
        with mock.patch.object(jobs, 'IS_ROOT', False), mock.patch.object(os, 'geteuid', return_value=uid + 1):
            jobs._copy_meta(src, self.path('tmp'))
        self.assertEqual(stat.S_IMODE(os.stat(self.path('tmp')).st_mode), 0o755)


    def test_zip_leaves_out_links_to_the_outside(self):
        self.need_symlinks()
        write(self.path('secret'), b'secret')
        src = self.mkdir('src')
        write(os.path.join(src, 'f'), b'data')
        os.symlink(self.path('secret'), os.path.join(src, 'out'))
        os.symlink('f', os.path.join(src, 'in'))
        archives.pack_job(self.job, [src], self.path('z.zip'), 'zip')
        with zipfile.ZipFile(self.path('z.zip')) as zf:
            self.assertEqual(sorted(zf.namelist()), ['src/', 'src/f', 'src/in'])
        self.assertEqual(self.job.error_count, 1)
        job = jobs.Job('test', 'test', 'en')
        archives.pack_job(job, [os.path.join(src, 'out')], self.path('one.zip'), 'zip')     # the link itself was selected
        self.assertEqual(job.errors, [])

    def test_copy_and_delete_a_tree(self):
        src = self.mkdir('src')
        os.makedirs(os.path.join(src, 'a', 'b'))
        write(os.path.join(src, 'a', 'b', 'f'), b'x')
        write(os.path.join(src, 'g'), b'y')
        jobs.copy_job(self.job, [src], self.mkdir('dst'), False, 'overwrite')
        self.assertEqual(read(self.path('dst', 'src', 'a', 'b', 'f')), b'x')
        jobs.delete_job(self.job, [self.path('dst', 'src'), self.path('nope')])
        self.assertEqual((os.listdir(self.path('dst')), self.job.error_count), ([], 1))


@unittest.skipIf(common.IS_WIN, 'needs openat')
class SwappedLinks(TempDir):
    """Another local user replaces a folder with a link after the job has looked at it."""

    def setUp(self):
        super().setUp()
        self.outside, self.tree = self.mkdir('outside'), self.mkdir('tree')
        os.mkdir(os.path.join(self.tree, 'sub'))
        for d in (self.outside, os.path.join(self.tree, 'sub')):
            write(os.path.join(d, 'f'), b'x')

    def swap(self):
        os.rename(os.path.join(self.tree, 'sub'), self.path('moved'))
        os.symlink(self.outside, os.path.join(self.tree, 'sub'))

    def test_delete(self):
        with mock.patch.object(self.job, 'set_running', self.swap):
            jobs.delete_job(self.job, [self.tree])
        self.assertEqual(os.listdir(self.outside), ['f'])
        self.assertFalse(os.path.lexists(self.tree))

    def test_move_to_another_disk(self):
        real = jobs._copy_dir_meta

        def meta(*a):
            if os.path.isdir(self.tree) and not os.path.lexists(self.path('moved')):
                self.swap()
            real(*a)
        with mock.patch.object(os, 'rename', side_effect=OSError(errno.EXDEV, 'x')) as ren, \
                mock.patch.object(jobs, '_copy_dir_meta', lambda *a: (ren.configure_mock(side_effect=os.replace), meta(*a))):
            jobs.copy_job(self.job, [self.tree], self.mkdir('dst'), True, 'overwrite')
        self.assertEqual(os.listdir(self.outside), ['f'])
        self.assertEqual(read(self.path('dst', 'tree', 'sub', 'f')), b'x')

    def test_copy_does_not_follow_a_swapped_file(self):
        write(self.path('s'), b'mine')

        def swap():
            os.unlink(self.path('s'))
            os.symlink(os.path.join(self.outside, 'f'), self.path('s'))
        with mock.patch.object(self.job, 'set_running', swap):
            jobs.copy_job(self.job, [self.path('s')], self.path('t'), False, 'overwrite')
        self.assertFalse(os.path.exists(self.path('t')))
        self.assertEqual(self.job.error_count, 1)

    def swapping(self, obj, name, folder):
        """obj.name(), but at its first call the folder is replaced by a link to the outside."""
        real = getattr(obj, name)

        def fn(*a, **k):
            if not os.path.lexists(self.path('moved')):
                os.rename(folder, self.path('moved'))
                os.symlink(self.outside, folder)
            return real(*a, **k)
        return mock.patch.object(obj, name, fn)

    def test_copy_from_a_swapped_folder(self):
        write(os.path.join(self.outside, 'f'), b'secret')
        for folder in (os.path.join(self.tree, 'sub'), self.tree):
            shutil.rmtree(self.path('dst'), ignore_errors=True)
            dst = self.mkdir('dst')
            with self.swapping(self.job, 'set_running', folder):
                jobs.copy_job(self.job, [self.tree], dst, False, 'overwrite')
            for root, _, files in os.walk(dst):
                for f in files:
                    self.assertNotEqual(read(os.path.join(root, f)), b'secret')
            self.assertTrue(self.job.errors)
            self.assertNotIn('/proc/', ''.join(self.job.errors))
            os.unlink(folder)
            os.rename(self.path('moved'), folder)

    def test_copy_into_a_swapped_folder(self):
        for folder in ('dst', 'dst/tree', 'dst/tree/sub'):
            shutil.rmtree(self.path('dst'), ignore_errors=True)
            os.makedirs(self.path('dst', 'tree', 'sub'))
            euid = os.geteuid()
            # for the copy the link belongs to another user
            with self.swapping(jobs, 'copy_file', self.path(folder)), mock.patch.object(jobs, 'IS_ROOT', False), \
                    mock.patch.object(os, 'geteuid', return_value=euid + 1000):
                jobs.copy_job(self.job, [self.tree], self.path('dst'), False, 'overwrite')
            self.assertEqual((os.listdir(self.outside), read(os.path.join(self.outside, 'f'))), (['f'], b'x'))
            os.unlink(self.path(folder))
            shutil.rmtree(self.path('moved'))

    def test_pack_a_swapped_folder(self):
        write(os.path.join(self.outside, 'f'), b'secret')
        for fmt in ('zip', 'tar'):
            for folder in (os.path.join(self.tree, 'sub'), self.tree):
                with self.swapping(self.job, 'set_running', folder):
                    archives.pack_job(self.job, [self.tree], self.path('a.' + fmt), fmt)
                self.assertNotIn(b'secret', read(self.path('a.' + fmt)))
                self.assertNotIn('/proc/', ''.join(self.job.errors))
                for p in (self.path('a.' + fmt), folder):
                    os.unlink(p)
                os.rename(self.path('moved'), folder)

    def test_pack_a_folder_replaced_by_a_file_link(self):
        write(os.path.join(self.outside, 'f'), b'secret')
        sub = os.path.join(self.tree, 'sub')

        def swap():
            os.rename(sub, self.path('moved'))
            os.symlink(os.path.join(self.outside, 'f'), sub)
        with mock.patch.object(self.job, 'set_running', swap):
            archives.pack_job(self.job, [self.tree], self.path('a.zip'), 'zip')
        self.assertNotIn(b'secret', read(self.path('a.zip')))

    def test_unpack_into_a_swapped_folder(self):
        for fmt in ('zip', 'tar'):
            archives.pack_job(self.job, [self.tree], self.path('a.' + fmt), fmt)
            for folder in ('dst', 'dst/tree', 'dst/tree/sub'):
                os.makedirs(self.path('dst', 'tree', 'sub'))
                with self.swapping(archives, '_copy_stream', self.path(folder)):
                    archives.unpack_job(self.job, [self.path('a.' + fmt)], self.path('dst'), False, 'overwrite')
                self.assertEqual((os.listdir(self.outside), read(os.path.join(self.outside, 'f'))), (['f'], b'x'))
                os.unlink(self.path(folder))
                shutil.rmtree(self.path('moved'))
                shutil.rmtree(self.path('dst'), ignore_errors=True)

    def test_link_of_another_user_in_the_target(self):
        dst = self.mkdir('dst')
        os.symlink(self.outside, os.path.join(dst, 'tree'))
        euid = os.geteuid()
        with mock.patch.object(os, 'geteuid', return_value=euid + 1000), mock.patch.object(jobs, 'IS_ROOT', False):
            jobs.copy_job(self.job, [self.tree], dst, False, 'overwrite')
        if euid:
            self.assertEqual((os.listdir(self.outside), self.job.error_count), (['f'], 1))
        jobs.copy_job(self.job, [self.tree], dst, False, 'overwrite')       # my own link is followed
        self.assertEqual(sorted(os.listdir(self.outside)), ['f', 'sub'])

    def test_private_while_copying(self):
        seen = []
        real = jobs._copy_data

        def data(job, fi, fo):
            seen.append(stat.S_IMODE(os.fstat(fo.fileno()).st_mode))
            real(job, fi, fo)
        with mock.patch.object(jobs, '_copy_data', data):
            jobs.copy_job(self.job, [self.tree], self.mkdir('dst'), False, 'overwrite')
        self.assertEqual(seen, [0o600])
        self.assertEqual(stat.S_IMODE(os.stat(self.path('dst', 'tree', 'sub', 'f')).st_mode),
                         stat.S_IMODE(os.stat(os.path.join(self.tree, 'sub', 'f')).st_mode))
        self.assertEqual(stat.S_IMODE(os.stat(self.path('dst', 'tree')).st_mode), stat.S_IMODE(os.stat(self.tree).st_mode))


@unittest.skipIf(common.IS_WIN, 'POSIX permissions')
class Chmod(TempDir):
    def mode(self, path):
        return stat.S_IMODE(os.stat(path).st_mode)

    def test_modes(self):
        d = self.mkdir('d')
        jobs.do_chmod([d], 0o1777, False, '', '', 'en', True)
        self.assertEqual(self.mode(d), 0o1777)
        jobs.do_chmod([d], 0o755, False, '', '', 'en')            # three digits keep the special bits
        self.assertEqual(self.mode(d), 0o1755)
        jobs.do_chmod([d], 0o755, False, '', '', 'en', True)
        self.assertEqual(self.mode(d), 0o755)

    def test_owner_only_keeps_modes(self):
        f = self.path('f')
        write(f)
        os.chmod(f, 0o640)
        res = jobs.do_chmod([self.dir], None, True, str(os.getuid()), '', 'en')
        self.assertEqual((res['errors'], self.mode(f)), ([], 0o640))


    def test_recursive_and_links(self):
        os.makedirs(self.path('d', 'e'))
        write(self.path('d', 'e', 'f'))
        write(self.path('out'))
        os.chmod(self.path('out'), 0o600)
        os.symlink(self.path('out'), self.path('d', 'l'))
        res = jobs.do_chmod([self.path('d'), self.path('d', 'nope')], 0o644, True, '', '', 'en')
        self.assertEqual([self.mode(self.path(*p)) for p in (('d',), ('d', 'e'), ('d', 'e', 'f'), ('out',))],
                         [0o755, 0o755, 0o644, 0o600])
        self.assertEqual(res['count'], 4)
        self.assertIn(self.path('d', 'nope'), res['errors'][0])

    def test_new_owner_does_not_get_setuid(self):
        f = self.path('f')
        write(f)
        os.chmod(f, 0o4755)

        def chown(p, uid, gid, **k):        # what the kernel does
            os.chmod(p, 0o755)
        with mock.patch.object(os, 'chown', chown):
            jobs.do_chmod([f], 0o755, False, str(os.getuid() + 1), '', 'en')
        self.assertEqual(self.mode(f), 0o755)


@unittest.skipUnless(os.path.isdir('/proc/self'), 'needs /proc')
class CommandLine(unittest.TestCase):
    def test_password_is_not_in_the_process_list(self):
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            port = s.getsockname()[1]
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        p = subprocess.Popen([sys.executable, os.path.join(root, 'server.py'), '--password', 'hunter22', '--host', '127.0.0.1',
                              '--port', str(port), '--no-update-check'], stdout=subprocess.PIPE)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        self.assertIn(b'running', p.stdout.readline())
        with open('/proc/%d/cmdline' % p.pid, 'rb') as f:
            self.assertNotIn(b'hunter22', f.read())
        c = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
        self.addCleanup(c.close)
        c.request('GET', '/api/list?path=/')
        self.assertEqual(c.getresponse().status, 401)


class Languages(unittest.TestCase):
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def test_server_texts(self):
        def holes(s):
            return sorted(set(re.findall(r'\{\d\}', s)))
        en = common.MSG['en']
        for lang, msg in common.MSG.items():
            self.assertEqual(set(en) - set(msg) - {'items1'}, set(), lang)
            for k, s in msg.items():
                self.assertEqual(holes(s), holes(en.get(k, s)), (lang, k))

    @unittest.skipUnless(shutil.which('node'), 'needs node')
    def test_ui_texts(self):
        js = r"""const fs = require('fs'), html = fs.readFileSync('static/index.html', 'utf8');
            const files = [...html.matchAll(/src="((?:i18n|lang-\w+)\.js)"/g)].map(m => m[1]);
            const all = new Function(files.map(f => fs.readFileSync('static/' + f, 'utf8')).join('\n') + '; return { I18N, LANGS };')();
            const holes = s => typeof s === 'function' ? 'f' + s.length : [...new Set(s.match(/\{\d\}/g))].sort().join('');
            const bad = [], en = all.I18N.en;
            for (const [l, m] of Object.entries(all.I18N)) {
              for (const k in en) if (!(k in m)) bad.push(l + ' missing: ' + k);
              for (const k in m) if (!(k in en)) bad.push(l + ' unknown: ' + k);
              for (const k in m) if (typeof m[k] === typeof en[k] && holes(m[k]) !== holes(en[k])) bad.push(l + ' placeholders: ' + k);
            }
            console.log(JSON.stringify({ bad, langs: Object.keys(all.LANGS).sort() }));"""
        out = json.loads(subprocess.run(['node', '-e', js], cwd=self.ROOT, stdout=subprocess.PIPE, check=True).stdout)
        self.assertEqual(out, {'bad': [], 'langs': sorted(common.MSG)})


class Http(TempDir):
    def setUp(self):
        super().setUp()
        for p in (mock.patch.dict(common.CONFIG, {'password': '', 'password_hash': '', 'allowed_hosts': ()}),
                  mock.patch.dict(auth.FAILS, clear=True), mock.patch.object(auth, 'save_state'),
                  mock.patch.object(time, 'sleep')):
            p.start()
            self.addCleanup(p.stop)
        self.srv = web.Server(('127.0.0.1', 0), web.Handler)
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        threading.Thread(target=self.srv.serve_forever, args=(0.05,), daemon=True).start()

    def call(self, method, url, body=None, headers=None):
        c = http.client.HTTPConnection('127.0.0.1', self.srv.server_address[1], timeout=20)
        try:
            c.request(method, url, None if body is None else json.dumps(body), dict({'X-GC': '1'}, **(headers or {})))
            r = c.getresponse()
            return r.status, json.loads(r.read().decode('utf-8'))
        finally:
            c.close()

    def raw(self, data):
        """Everything the server answers until it closes the connection."""
        with socket.create_connection(self.srv.server_address, timeout=10) as s:
            s.sendall(data)
            out = b''
            while True:
                b = s.recv(65536)
                if not b:
                    return out
                out += b

    def text(self, path):
        return self.call('GET', '/api/text?path=' + urllib.parse.quote(path))[1]

    def test_save_text(self):
        f = self.path('f.txt')
        write(f, b'old')
        self.assertEqual(self.call('POST', '/api/text', {'path': f, 'text': 'új'})[0], 200)
        self.assertEqual(read(f), 'új'.encode('utf-8'))
        self.assertNoTemp()

    def test_save_on_full_disk_keeps_file(self):
        f = self.path('f.txt')
        write(f, b'original')

        def full(path, mode='r', *a, **k):
            fo = open(path, mode, *a, **k)
            if 'b' in mode and mode != 'rb':
                fo.close()
                raise OSError(errno.ENOSPC, 'No space left on device')
            return fo

        with mock.patch.object(web, 'create_private', lambda p: full(p, 'xb')):
            self.assertEqual(self.call('POST', '/api/text', {'path': f, 'text': 'x'})[0], 400)
        self.assertEqual(read(f), b'original')
        self.assertNoTemp()

    def test_save_refuses_a_file_replaced_by_a_link(self):
        self.need_symlinks()
        f = self.path('f.txt')
        write(f, b'mine')
        write(self.path('other'), b'other')
        real = self.call('GET', '/api/text?path=' + urllib.parse.quote(f))[1]['real']
        self.assertEqual(self.call('POST', '/api/text', {'path': f, 'text': 'new', 'real': real})[0], 200)
        os.unlink(f)
        os.symlink(self.path('other'), f)
        self.assertEqual(self.call('POST', '/api/text', {'path': f, 'text': 'new', 'real': real})[0], 400)
        self.assertEqual(read(self.path('other')), b'other')

    def test_connection_limit(self):
        with mock.patch.object(web.Server, 'max_conns', 2):
            held = [socket.create_connection(self.srv.server_address, 5) for _ in range(2)]
            time_out = time.monotonic() + 5
            while sum(self.srv.conns.values()) < 2 and time.monotonic() < time_out:
                threading.Event().wait(0.01)
            with self.assertRaises((OSError, http.client.HTTPException)):
                self.call('GET', '/api/info')
            for s in held:
                s.close()
            while self.srv.conns and time.monotonic() < time_out:
                threading.Event().wait(0.01)
            self.assertEqual(self.call('GET', '/api/info')[0], 200)

    def test_big_body_without_sign_in(self):
        common.CONFIG['password'] = 'right'
        with mock.patch.object(web.Handler, 'read_json', side_effect=AssertionError):
            self.assertEqual(self.call('POST', '/api/text', {'text': 'x' * 3000000})[0], 401)

    def test_cross_site_get(self):
        self.assertEqual(self.call('GET', '/api/info', headers={'Sec-Fetch-Site': 'cross-site'})[0], 403)
        self.assertEqual(self.call('GET', '/api/info', headers={'Sec-Fetch-Site': 'same-origin'})[0], 200)

    def test_blind_get_from_another_page(self):
        """Over plain http the browser sends no Sec-Fetch-Site."""
        write(self.path('f'), b'data')
        with zipfile.ZipFile(self.path('z.zip'), 'w') as zf:
            zf.writestr('g', 'x')
        d, key = urllib.parse.quote(self.dir), self.call('GET', '/api/info')[1]['key']

        def status(url):
            return int(self.raw(('GET /api/%s HTTP/1.1\r\nConnection: close\r\n\r\n' % url).encode()).split()[1])
        for url in ('dirsize?path=' + d, 'zip?n=f&dir=' + d, 'list?path=%s/z.zip' % d, 'raw?path=%s/z.zip/g' % d):
            self.assertEqual([status(url), status(url + '&key=x'), status(url + '&key=' + key)], [403, 403, 200], url)
        self.assertEqual([status('info'), status('raw?path=%s/f' % d)], [200, 200])
        common.CONFIG['password'] = 'right'
        self.assertEqual(self.call('GET', '/api/info')[0], 401)

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'needs FIFOs')
    def test_special_files_are_not_opened(self):
        os.mkfifo(self.path('p'))
        for api in ('raw', 'text'):
            self.assertEqual(self.call('GET', '/api/%s?path=%s' % (api, urllib.parse.quote(self.path('p'))))[0], 400)

    def test_login_limit_key(self):
        self.assertEqual(auth.fail_key('2001:db8:1:2:3::4'), auth.fail_key('2001:db8:1:2:ffff::1'))
        self.assertNotEqual(auth.fail_key('2001:db8:1:2::1'), auth.fail_key('2001:db8:1:3::1'))
        self.assertEqual((auth.fail_key('10.0.0.1'), auth.fail_key('x')), ('10.0.0.1', 'x'))

    def test_old_encoding_round_trip(self):
        f = self.path('f.txt')
        for data in (b'\xe1rv\xedz \x81', b'\xe1rv\xedzt\xfbr\xf5'):
            write(f, data)
            d = self.text(f)
            self.assertEqual(self.call('POST', '/api/text', {'path': f, 'text': d['text'], 'enc': d['enc']})[0], 200)
            self.assertEqual(read(f), data)
        status, _ = self.call('POST', '/api/text', {'path': f, 'text': '\u2603', 'enc': 'cp1250'})
        self.assertEqual((status, read(f)), (400, data))

    def test_upload(self):
        c = http.client.HTTPConnection('127.0.0.1', self.srv.server_address[1], timeout=20)
        c.request('PUT', '/api/upload?path=' + urllib.parse.quote(self.path('u')), b'data', {'X-GC': '1'})
        self.assertEqual(c.getresponse().status, 200)
        c.close()
        self.assertEqual(read(self.path('u')), b'data')
        self.assertNoTemp()

    @unittest.skipUnless(sys.platform.startswith('linux'), 'needs byte file names')
    def test_non_utf8_file_name(self):
        write(os.path.join(os.fsencode(self.dir), b'k\xe9p.txt'), b'data')
        q = urllib.parse.quote
        names = [e['n'] for e in self.call('GET', '/api/list?path=' + q(self.dir))[1]['entries']]
        self.assertEqual(names, ['k\udce9p.txt'])
        self.assertEqual(self.call('GET', '/api/text?path=' + q(self.dir) + '/k%e9p.txt')[1]['text'], 'data')
        self.assertIn(b'\r\n\r\ndata', self.raw(('GET /api/raw?dl=1&path=%s/k%%e9p.txt HTTP/1.1\r\nConnection: close\r\n\r\n'
                                                % q(self.dir)).encode()))
        out = self.raw(('GET /api/zip?dir=%s&n=k%%e9p.txt HTTP/1.1\r\nX-GC: 1\r\n\r\n' % q(self.dir)).encode())
        with zipfile.ZipFile(io.BytesIO(out.split(b'\r\n\r\n', 1)[1])) as zf:
            self.assertEqual(zf.namelist(), ['k\ufffdp.txt'])
        self.assertEqual(self.call('POST', '/api/rename', {'path': self.path(names[0]), 'name': 'ok.txt'})[0], 200)
        self.assertEqual(os.listdir(self.dir), ['ok.txt'])

    def test_zip_download_reports_unreadable_folder(self):
        os.makedirs(self.path('z', 'secret'))
        orig = os.listdir

        def listdir(p='.'):
            if str(p).endswith('secret'):
                raise PermissionError(errno.EACCES, 'Permission denied', p)
            return orig(p)

        with mock.patch.object(os, 'listdir', listdir):
            out = self.raw(('GET /api/zip?dir=%s&n=z HTTP/1.1\r\nX-GC: 1\r\n\r\n' % urllib.parse.quote(self.dir)).encode())
        with zipfile.ZipFile(io.BytesIO(out.split(b'\r\n\r\n', 1)[1])) as zf:
            self.assertIn('z/secret: Permission denied', zf.read('_errors.txt').decode('utf-8'))

    def test_chmod_rejects_bad_mode(self):
        for m in ('-755', '0o755', '999', '17777'):
            self.assertEqual(self.call('POST', '/api/chmod', {'paths': [self.dir], 'mode': m})[0], 400, m)

    def test_interrupted_upload_keeps_target(self):
        f = self.path('u')
        write(f, b'old')
        with socket.create_connection(self.srv.server_address, timeout=10) as s:
            s.sendall(('PUT /api/upload?path=%s HTTP/1.1\r\nX-GC: 1\r\nContent-Length: 100\r\n\r\nabc'
                       % urllib.parse.quote(f)).encode())
            s.shutdown(socket.SHUT_WR)
            while s.recv(65536):
                pass
        self.assertEqual(read(f), b'old')
        self.assertNoTemp()

    def test_negative_length(self):
        for start in ('POST /api/x', 'PUT /api/upload?path=/tmp/gc-negative'):
            out = self.raw((start + ' HTTP/1.1\r\nX-GC: 1\r\nContent-Length: -1\r\n\r\n').encode())
            self.assertIn(b' 400 ', out.split(b'\r\n')[0])

    def test_get_body_is_not_a_second_request(self):
        inner = b'GET /api/drives HTTP/1.1\r\n\r\n'
        out = self.raw(b'GET /api/info HTTP/1.1\r\nContent-Length: %d\r\n\r\n' % len(inner) + inner)
        self.assertEqual(out.count(b'HTTP/1.1 '), 1)

    def test_host_check(self):
        def status(host):
            return self.call('GET', '/api/info', headers={'Host': host})[0]
        p = mock.patch.object(socket, 'gethostname', return_value='nas')
        p.start()
        self.addCleanup(p.stop)
        for h in ('127.0.0.1:28090', '192.168.1.5', '[::1]:28090', 'localhost', 'NAS:28090', 'nas.local'):
            self.assertEqual(status(h), 200, h)
        for h in ('evil.example', 'evil.local', 'router', 'evil.example.:28090', '127.0.0.1.evil.example', 'local.evil.example'):
            self.assertEqual(status(h), 403, h)
        common.CONFIG['allowed_hosts'] = ('files.example',)
        self.assertEqual(status('files.example:80'), 200)
        common.CONFIG['password'] = 'x'         # with a password: normal sign-in, any name
        self.assertEqual(status('evil.example'), 401)

    def test_parallel_wrong_passwords(self):
        common.CONFIG['password'] = 'right'
        res = []
        ths = [threading.Thread(target=lambda: res.append(self.call('POST', '/api/login', {'password': 'bad'})[0]))
               for _ in range(30)]
        slow = threading.Event()             # never set: every password check takes 0.5 s, so they overlap
        with mock.patch.object(web, 'check_password', lambda pw: slow.wait(0.5)):
            for th in ths:
                th.start()
            for th in ths:
                th.join()
        self.assertEqual((res.count(403), res.count(429)), (auth.FAIL_MAX, 30 - auth.FAIL_MAX))

    def test_session_cookie(self):
        common.CONFIG['password'] = 'right'
        for proto, name in (('http', 'gc_session'), ('https', '__Host-gc_session')):
            c = http.client.HTTPConnection(*self.srv.server_address, timeout=20)
            self.addCleanup(c.close)
            hdr = {'X-GC': '1', 'X-Forwarded-Proto': proto}
            c.request('POST', '/api/login', json.dumps({'password': 'right'}), hdr)
            r = c.getresponse()
            r.read()
            cookie = r.getheader('Set-Cookie')
            self.assertTrue(cookie.startswith(name + '='), cookie)
            self.assertEqual(cookie.endswith('; Secure'), proto == 'https')
            hdr['Cookie'] = cookie.split(';')[0]
            self.assertEqual(self.call('GET', '/api/info', headers=hdr)[0], 200)
            self.assertEqual(self.call('POST', '/api/logout', headers=hdr)[0], 200)
            self.assertEqual(self.call('GET', '/api/info', headers=hdr)[0], 401)

    def test_outdated_conflict_answer_does_not_cancel(self):
        job = jobs.Job('copy', 'x', 'en')
        self.call('POST', '/api/jobs/cancel', {'id': job.id, 'ask': True})
        self.assertFalse(job.cancel)
        job.ask = {'count': 1, 'sample': []}
        self.call('POST', '/api/jobs/cancel', {'id': job.id, 'ask': True})
        self.assertTrue(job.cancel)

    def test_successful_login_clears_failures(self):
        common.CONFIG['password'] = 'right'
        for pw in ['bad'] * (auth.FAIL_MAX - 1) + ['right'] + ['bad'] * (auth.FAIL_MAX - 1):
            self.assertEqual(self.call('POST', '/api/login', {'password': pw})[0], 200 if pw == 'right' else 403)


if __name__ == '__main__':
    unittest.main()
