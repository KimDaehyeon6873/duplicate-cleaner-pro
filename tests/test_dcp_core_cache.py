"""Regression tests for HashCache — memoization correctness across mtime changes."""
from __future__ import annotations

import os
from pathlib import Path

from dcp_core import HashAlgo


def _stat_tuple(p: Path) -> tuple[int, float, int, int]:
    s = p.stat()
    return s.st_size, s.st_mtime, s.st_ino, s.st_dev


def test_cache_hit_when_file_unchanged(cache, tmp_path: Path):
    p = tmp_path / "f.bin"
    p.write_bytes(b"hello")
    size, mtime, ino, dev = _stat_tuple(p)
    algo = HashAlgo.SHA256

    # Miss before any put
    assert cache.get_full(str(p), size, mtime, ino, dev, algo) is None

    # Store a synthetic full hash (correctness of the hash itself isn't the point)
    cache.put_full(str(p), size, mtime, ino, dev, algo, full_hash="cafebabe")

    # Same key → hit
    assert cache.get_full(str(p), size, mtime, ino, dev, algo) == "cafebabe"


def test_cache_miss_when_mtime_changes(cache, tmp_path: Path):
    p = tmp_path / "f.bin"
    p.write_bytes(b"hello")
    size, mtime_old, ino, dev = _stat_tuple(p)
    algo = HashAlgo.SHA256

    cache.put_full(str(p), size, mtime_old, ino, dev, algo, full_hash="OLD")

    # Bump mtime to simulate user-visible modification.
    new_mtime = mtime_old + 10
    os.utime(p, (new_mtime, new_mtime))
    size_new, mtime_new, ino_new, dev_new = _stat_tuple(p)
    assert mtime_new != mtime_old

    # Lookup with the *new* mtime: must NOT return the stale hash.
    assert cache.get_full(str(p), size_new, mtime_new, ino_new, dev_new, algo) is None
