"""Regression tests for the scan/walker pipeline (iter_files + find_duplicates)."""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from dcp_core import (
    DuplicateGroup,
    HashAlgo,
    ScanConfig,
    _worker_init,
    find_duplicates,
    iter_files,
)


def _ping() -> str:
    return "ok"


def _algo_for_tests() -> HashAlgo:
    """Pick whichever hash backend is installed in the test environment."""
    return HashAlgo.best_available()


def test_find_duplicates_groups_identical_files(tmp_dup_tree):
    root, expected = tmp_dup_tree
    cfg = ScanConfig(algo=_algo_for_tests(), workers=1)

    groups: list[DuplicateGroup] = find_duplicates([root], cfg)

    # Exactly one duplicate group, containing the three identical 8KB files.
    assert len(groups) == 1
    assert sorted(groups[0].paths) == sorted(str(p) for p in expected["A"])
    assert groups[0].size == 8192
    # Reclaimable = (n-1) * size for the largest copy retained
    assert groups[0].reclaimable == 8192 * 2


def test_find_duplicates_reuses_injected_pool(tmp_dup_tree):
    root, expected = tmp_dup_tree
    cfg = ScanConfig(algo=_algo_for_tests(), workers=2)

    with ProcessPoolExecutor(max_workers=2, initializer=_worker_init) as pool:
        groups: list[DuplicateGroup] = find_duplicates([root], cfg, pool=pool)
        assert pool.submit(_ping).result() == "ok"

    assert len(groups) == 1
    assert sorted(groups[0].paths) == sorted(str(p) for p in expected["A"])


def test_iter_files_respects_size_filter(tmp_dup_tree):
    root, _ = tmp_dup_tree

    # min_size strips the zero-byte empty.bin and the small uniq*.txt files
    files_min = [fe.path for fe in iter_files([root], min_size=1024)]
    assert all(Path(p).stat().st_size >= 1024 for p in files_min)
    # The 8KB duplicates still come through
    assert len(files_min) == 3

    # max_size keeps only the small text files (uniq*.txt + empty.bin)
    files_max = [fe.path for fe in iter_files([root], max_size=64)]
    assert all(Path(p).stat().st_size <= 64 for p in files_max)
    # uniq1 (5 bytes) + uniq2 (24 bytes) + empty (0) = 3 files
    assert len(files_max) == 3


def test_iter_files_respects_extension_filter(tmp_dup_tree):
    root, _ = tmp_dup_tree

    bins = [fe.path for fe in iter_files([root], include_exts=[".bin"])]
    assert all(p.endswith(".bin") for p in bins)

    txts = [fe.path for fe in iter_files([root], exclude_exts=[".bin"])]
    assert all(not p.endswith(".bin") for p in txts)
    # Both filters disjoint and complementary
    assert set(bins).isdisjoint(set(txts))
