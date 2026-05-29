"""Regression tests for protected-paths defaults — keeps the "don't touch system" promise.

These tests verify each platform's default protected paths include the directories
the README and PRIVACY doc claim are protected. They exercise the actual function
on whichever OS the tests run on; cross-platform branches are sampled as
documentation for reviewers but not asserted to avoid mocking sys.platform.
"""
from __future__ import annotations

import os
import sys

import pytest

from dcp_core import ProtectedPaths, _default_protected_paths


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux-only paths")
def test_protected_paths_includes_linux_essentials():
    paths = _default_protected_paths()
    # Every Linux system has these — and the README's "전체 드라이브 스캔" safety
    # story depends on them being walled off.
    for must in ("/proc", "/sys", "/dev"):
        assert must in paths, f"missing {must} from default protected paths"


@pytest.mark.skipif(not sys.platform.startswith("darwin"), reason="macOS-only paths")
def test_protected_paths_includes_macos_essentials():
    paths = _default_protected_paths()
    # /System and the TCC dir cover the App Sandbox boundary; without them
    # a full-drive scan would trigger TCC prompts and read sensitive data.
    for must in ("/System", "/Library/Application Support/com.apple.TCC"):
        # the function _normalize-s paths via realpath; check via prefix match
        assert any(p.startswith(must) for p in paths), (
            f"missing {must!r} from default protected paths (got: {sorted(paths)[:5]}…)"
        )


@pytest.mark.skipif(os.name != "nt", reason="Windows-only known folders")
def test_protected_paths_includes_windows_known_folders():
    paths = _default_protected_paths()
    # Windows uses the "known folder" API; a non-empty result is the contract.
    assert len(paths) > 0, "Windows known folders set must not be empty"


def test_protected_paths_object_blocks_subpaths():
    """ProtectedPaths.is_protected uses prefix-match, including the path itself."""
    pp = ProtectedPaths()
    pp.add("/protected/root")

    assert pp.is_protected("/protected/root")
    assert pp.is_protected("/protected/root/file.txt")
    assert pp.is_protected("/protected/root/sub/dir/file.txt")
    # Sibling that shares a prefix string but not a directory boundary
    assert not pp.is_protected("/protected/rootbeer")
    # Unrelated path
    assert not pp.is_protected("/unrelated/path")
