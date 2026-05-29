from __future__ import annotations

from pathlib import Path

import pytest

from dcp_core import HashCache


@pytest.fixture
def tmp_dup_tree(tmp_path: Path) -> tuple[Path, dict[str, list[Path]]]:
    """Build a small filesystem with one duplicate group and singletons.

    Layout (under tmp_path/root):
      a/dup1.bin   ─┐ identical 8KB content "AAA..."  (group 'A', 3 files)
      a/dup2.bin    │
      b/dup3.bin   ─┘
      a/uniq1.txt   ─ unique content
      b/uniq2.txt   ─ unique content
      empty.bin     ─ zero bytes (filtered by min_size=1 in tests)

    Returns (root, expected_groups) where expected_groups maps a label
    to the list of duplicate paths.
    """
    root = tmp_path / "root"
    (root / "a").mkdir(parents=True)
    (root / "b").mkdir()

    payload_a = b"A" * 8192
    dup1 = root / "a" / "dup1.bin"
    dup2 = root / "a" / "dup2.bin"
    dup3 = root / "b" / "dup3.bin"
    for p in (dup1, dup2, dup3):
        p.write_bytes(payload_a)

    (root / "a" / "uniq1.txt").write_text("alpha")
    (root / "b" / "uniq2.txt").write_text("beta-and-some-more-bytes")
    (root / "empty.bin").write_bytes(b"")

    return root, {"A": [dup1, dup2, dup3]}


@pytest.fixture
def cache(tmp_path: Path):
    """A fresh HashCache pointing at a tmp SQLite db."""
    db = tmp_path / "cache.sqlite"
    c = HashCache(db)
    try:
        yield c
    finally:
        c.close()
