import os
import tempfile

from functools import partial

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import (
    FileSystemStorage, default_storage as storage)
from django.utils.encoding import force_str

import pytest

from olympia.amo.storage_utils import (
    copy_stored_file, move_stored_file, rm_stored_dir, walk_storage)
from olympia.amo.tests import TestCase
from olympia.amo.utils import rm_local_tmp_dir


pytestmark = pytest.mark.django_db


def test_storage_walk():
    tmp = force_str(tempfile.mkdtemp(dir=settings.TMP_PATH))
    jn = partial(os.path.join, tmp)
    fixture_storage = FileSystemStorage(location=tmp)
    try:
        fixture_storage.save(u'file1.txt', ContentFile(''))
        fixture_storage.save(u'one/file1.txt', ContentFile(''))
        fixture_storage.save(u'one/file2.txt', ContentFile(''))
        fixture_storage.save(u'one/two/file1.txt', ContentFile(''))
        fixture_storage.save(u'one/three/file1.txt', ContentFile(''))
        fixture_storage.save(u'four/five/file1.txt', ContentFile(''))
        fixture_storage.save(u'four/kristi\u2603/kristi\u2603.txt',
                             ContentFile(''))

        results = [(dir, set(subdirs), set(files))
                   for dir, subdirs, files in sorted(walk_storage(tmp))]

        assert results.pop(0) == (
            tmp, set([u'four', u'one']), set([u'file1.txt']))
        assert results.pop(0) == (
            jn(u'four'), set([u'five', u'kristi\u2603']), set([]))
        assert results.pop(0) == (
            jn(u'four/five'), set([]), set([u'file1.txt']))
        assert results.pop(0) == (
            jn(u'four/kristi\u2603'), set([]),
            set([u'kristi\u2603.txt']))
        assert results.pop(0) == (
            jn(u'one'), set([u'three', u'two']),
            set([u'file1.txt', u'file2.txt']))
        assert results.pop(0) == (
            jn(u'one/three'), set([]), set([u'file1.txt']))
        assert results.pop(0) == (
            jn(u'one/two'), set([]), set([u'file1.txt']))
        assert len(results) == 0
    finally:
        rm_local_tmp_dir(tmp)


def test_rm_stored_dir():
    tmp = tempfile.mkdtemp(dir=settings.TMP_PATH)
    jn = partial(os.path.join, tmp)
    fixture_storage = FileSystemStorage(location=tmp)
    try:
        fixture_storage.save('file1.txt', ContentFile('<stuff>'))
        fixture_storage.save('one/file1.txt', ContentFile(''))
        fixture_storage.save('one/two/file1.txt', ContentFile('moar stuff'))
        fixture_storage.save(u'one/kristi\u0107/kristi\u0107.txt',
                             ContentFile(''))

        rm_stored_dir(jn('one'))

        assert not storage.exists(jn('one'))
        assert not storage.exists(jn('one/file1.txt'))
        assert not storage.exists(jn('one/two'))
        assert not storage.exists(jn('one/two/file1.txt'))
        assert not storage.exists(jn(u'one/kristi\u0107/kristi\u0107.txt'))
        assert storage.exists(jn('file1.txt'))
    finally:
        rm_local_tmp_dir(tmp)


class TestFileOps(TestCase):

    def setUp(self):
        super(TestFileOps, self).setUp()
        self.tmp = tempfile.mkdtemp(dir=settings.TMP_PATH)

    def tearDown(self):
        rm_local_tmp_dir(self.tmp)
        super(TestFileOps, self).tearDown()

    def path(self, path):
        return os.path.join(self.tmp, path)

    def contents(self, path):
        with storage.open(path, 'rb') as fp:
            return fp.read()

    def newfile(self, name, contents):
        FileSystemStorage(location=self.tmp).save(name, ContentFile(contents))
        return self.path(name)

    def test_copy(self):
        src = self.newfile('src.txt', u'<contents>')
        dest = self.path('somedir/dest.txt')
        copy_stored_file(src, dest)
        assert self.contents(dest) == b'<contents>'

    def test_self_copy(self):
        src = self.newfile('src.txt', u'<contents>')
        dest = self.path('src.txt')
        copy_stored_file(src, dest)
        assert self.contents(dest) == b'<contents>'

    def test_move(self):
        src = self.newfile('src.txt', u'<contents>')
        dest = self.path('somedir/dest.txt')
        move_stored_file(src, dest)
        assert self.contents(dest) == b'<contents>'
        assert not storage.exists(src)

    def test_non_ascii(self):
        src = self.newfile(u'kristi\u0107.txt',
                           u'ivan kristi\u0107'.encode('utf8'))
        dest = self.path(u'somedir/kristi\u0107.txt')
        copy_stored_file(src, dest)
        assert self.contents(dest) == b'ivan kristi\xc4\x87'

    def test_copy_chunking(self):
        src = self.newfile('src.txt', u'<contents>')
        dest = self.path('somedir/dest.txt')
        copy_stored_file(src, dest, chunk_size=1)
        assert self.contents(dest) == b'<contents>'

    def test_move_chunking(self):
        src = self.newfile('src.txt', u'<contents>')
        dest = self.path('somedir/dest.txt')
        move_stored_file(src, dest, chunk_size=1)
        assert self.contents(dest) == b'<contents>'
        assert not storage.exists(src)
