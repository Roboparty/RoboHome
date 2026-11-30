"""Process-shared sha256 cache keyed by file identity (outcome-preserving).

Many pipeline stages re-hash the same large, read-only inputs (asset files on NAS,
prepared pools, prepared products) in fresh processes. When ``RHG_DIGEST_CACHE``
names a directory, a digest computed once is reused while the file's identity
``(st_dev, st_ino, st_size, st_mtime_ns, st_ctime_ns)`` and resolved path are
unchanged. Metadata changes force a re-hash. Very recent ctimes are not cached:
same-size writes with restored mtimes can otherwise collide within a coarse
filesystem clock tick. This is a bounded safeguard for read-only inputs, not a
consistency guarantee for concurrent writes or arbitrarily coarse timestamps.
Without the variable every function is a no-op lookup and callers hash as before.

On Linux only known local filesystems without symlinked cache components are
eligible. Unknown/network mounts bypass this optional cache, retaining full
source hashing. Non-Linux hosts keep the existing behavior; this module does
not establish filesystem locality there. Cache directories are trusted process
configuration, not a security boundary against concurrent path replacement.
"""
from __future__ import annotations

import os
import re
import sqlite3
import stat
import sys
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from time import time_ns

ENV = 'RHG_DIGEST_CACHE'
# Exceeds two of the reported 1-4 ms ticks, with margin. Future timestamps
# (e.g. clock skew on NAS) also bypass the optional cache.
CTIME_CACHE_GUARD_NS = 20_000_000

# Conservative allowlist: stacked/unknown filesystems (including overlay and
# FUSE) are not proof of local backing. Bypassing affects performance only.
_LOCAL_FILESYSTEMS = frozenset({
    'ext2', 'ext3', 'ext4', 'xfs', 'btrfs', 'f2fs', 'jfs', 'reiserfs',
    'nilfs2', 'zfs', 'tmpfs', 'ramfs',
})
_SQLITE_FILES = ('digests.sqlite3', 'digests.sqlite3-wal',
                 'digests.sqlite3-shm', 'digests.sqlite3-journal')


@lru_cache(maxsize=1)
def _parse_mountinfo(text):
    """Pure parsing cache; callers still read the current mount table each time."""
    mounts = {}
    try:
        # mountinfo separates records/fields with ASCII LF/space. Unicode
        # whitespace is a legal literal filename character, not a separator.
        for line in text.split('\n'):
            if not line:
                continue
            before, after = line.split(' - ', 1)
            fields, filesystem = before.split(' '), after.split(' ')
            if len(fields) < 6 or len(filesystem) < 3:
                return None
            point = re.sub(r'\\([0-7]{3})', lambda match: chr(int(match[1], 8)), fields[4])
            if not point.startswith('/') or '..' in Path(point).parts:
                return None
            kind = filesystem[0]
            # Ambiguous stacked mounts cannot establish local backing.
            if point in mounts and mounts[point] != kind:
                kind = None
            mounts[point] = kind
    except (ValueError, IndexError):
        return None
    if '/' not in mounts:
        return None
    return tuple(sorted(mounts.items(), key=lambda item: len(item[0]), reverse=True))


def _linux_cache_is_local(directory):
    """Classify before any candidate-path I/O; never follow cache symlinks."""
    if directory.anchor != '/' or '..' in directory.parts:
        return False
    try:
        # /proc is local kernel metadata. No resolve/stat of the candidate
        # cache may precede this read. Re-read to observe mount changes.
        with open('/proc/self/mountinfo', encoding='utf-8', errors='surrogateescape') as stream:
            mounts = _parse_mountinfo(stream.read())
        if mounts is None:
            return False

        def local(path):
            path = str(path)
            for point, kind in mounts:
                if path == point or path.startswith(point.rstrip('/') + '/'):
                    return kind in _LOCAL_FILESYSTEMS
            return False

        directories = [*reversed(directory.parents), directory]
        leaves = [directory / name for name in _SQLITE_FILES]
        # This also rejects a network ancestor below a nested local mount,
        # and a database/WAL/SHM file that is itself a network bind mount.
        if not all(local(path) for path in directories + leaves):
            return False
        for path in directories + leaves:
            try:
                mode = os.lstat(path).st_mode
            except FileNotFoundError:
                continue  # creation is deferred until the whole check passes
            if stat.S_ISLNK(mode):
                return False
            if path in directories and not stat.S_ISDIR(mode):
                return False
            if path in leaves and not stat.S_ISREG(mode):
                return False
        return True
    except (OSError, ValueError):
        return False


def identity(path, stat=None):
    """Stable metadata tuple, or None when disabled, too recent, or unavailable."""
    try:
        if not os.environ.get(ENV):
            return None
        path = Path(path).resolve()
        if stat is None:
            stat = path.stat()
        if time_ns() - stat.st_ctime_ns <= CTIME_CACHE_GUARD_NS:
            # Decide before hashing: callers must retain None even if a slow
            # hash finishes after the guard window, so no unsafe row is stored.
            return None
        return (str(path), stat.st_dev, stat.st_ino, stat.st_size,
                stat.st_mtime_ns, stat.st_ctime_ns)
    except Exception:
        return None


@contextmanager
def _database(directory):
    directory = Path(directory)
    if sys.platform.startswith('linux') and not _linux_cache_is_local(directory):
        raise OSError('Optional digest cache is not on a verified local filesystem')
    directory.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(directory / 'digests.sqlite3'), timeout=30.0)
    try:
        db.execute('PRAGMA busy_timeout=30000')
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('''CREATE TABLE IF NOT EXISTS digests (
            path TEXT NOT NULL, dev INTEGER NOT NULL, ino INTEGER NOT NULL,
            size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL, ctime_ns INTEGER NOT NULL,
            digest TEXT NOT NULL,
            PRIMARY KEY (path, dev, ino, size, mtime_ns, ctime_ns)
        )''')
        yield db
    finally:
        db.close()


def lookup(ident):
    """Cached hex digest for ``ident``, or None (no cache configured, missing, or any error)."""
    try:
        directory = os.environ.get(ENV)
        if not directory or ident is None:
            return None
        with _database(directory) as db:
            row = db.execute('''SELECT digest FROM digests
                WHERE path=? AND dev=? AND ino=? AND size=? AND mtime_ns=? AND ctime_ns=?''',
                ident).fetchone()
            return row[0] if row else None
    except Exception:
        return None


def record(ident, digest):
    """Store ``digest`` for ``ident``; silently ignore all errors. Safe under concurrent
    writers from many processes (use a single SQLite file ``digests.sqlite3`` in the cache
    directory with WAL mode and a busy timeout, ``INSERT OR REPLACE``)."""
    try:
        directory = os.environ.get(ENV)
        if not directory or ident is None:
            return
        with _database(directory) as db:
            db.execute('''INSERT OR REPLACE INTO digests
                (path, dev, ino, size, mtime_ns, ctime_ns, digest) VALUES (?, ?, ?, ?, ?, ?, ?)''',
                (*ident, digest))
            db.commit()
    except Exception:
        pass
