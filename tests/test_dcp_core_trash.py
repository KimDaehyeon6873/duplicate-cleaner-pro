"""Regression tests for delete_to_trash_batch — the trash-tool's safety surface."""
from __future__ import annotations

from pathlib import Path

import pytest

from dcp_core import delete_to_trash_batch


def test_dry_run_does_not_delete(tmp_path: Path):
    # Three real files on disk
    paths = [tmp_path / f"f{i}.txt" for i in range(3)]
    for p in paths:
        p.write_text("payload")

    succeeded, failed = delete_to_trash_batch(paths, dry_run=True)

    assert sorted(succeeded) == sorted(str(p) for p in paths)
    assert failed == []
    # Files still exist after dry run
    assert all(p.exists() for p in paths)


def test_partial_failure_keeps_undo_consistent(tmp_path: Path, cache, monkeypatch):
    """If send2trash raises mid-batch, the undo queue must reflect only files
    that were actually trashed — not the originally-requested list.

    This guards against a regression where the undo log lies about what was
    deleted, which would surface as ``restore`` failures (file-not-found) for
    the user.
    """
    paths = [tmp_path / f"f{i}.txt" for i in range(3)]
    for p in paths:
        p.write_text("payload")

    # Patch send2trash so the second call raises. dcp_core does
    # ``from send2trash import send2trash as send2trash_fn`` *inside* the
    # function, so we have to swap the module attribute.
    import send2trash as _s2t

    call_count = {"n": 0}

    def fake_send2trash(p):
        call_count["n"] += 1
        if call_count["n"] == 2:
            raise OSError("simulated trash failure")
        Path(p).unlink()

    monkeypatch.setattr(_s2t, "send2trash", fake_send2trash)

    batch_id = "test-batch-1"
    succeeded, failed = delete_to_trash_batch(
        paths, dry_run=False, cache=cache, batch_id=batch_id,
    )

    # Sanity on the public return value: 2 succeeded, 1 failed.
    assert len(succeeded) == 2
    assert len(failed) == 1
    assert failed[0][0] == str(paths[1])

    # The undo queue must list ONLY the files that actually made it to trash.
    # NOTE: At time of writing, dcp_core records all paths upfront before the
    # trash loop runs, so this assertion intentionally surfaces that bug.
    # When this test goes red, the fix is to record per-success rather than
    # bulk-record before the loop.
    recorded = set(cache.get_batch(batch_id))
    actually_trashed = set(succeeded)
    assert recorded == actually_trashed, (
        f"Undo queue is inconsistent with reality.\n"
        f"  Recorded for restore: {sorted(recorded)}\n"
        f"  Actually trashed   : {sorted(actually_trashed)}\n"
        f"  Difference         : {sorted(recorded ^ actually_trashed)}"
    )


def test_send2trash_missing_raises_runtime_error(tmp_path: Path, monkeypatch):
    """If send2trash is not importable, dry_run=False must surface a clear error."""
    # Force the lazy import inside dcp_core to fail.
    import sys
    monkeypatch.setitem(sys.modules, "send2trash", None)

    p = tmp_path / "x.txt"
    p.write_text("hi")

    with pytest.raises(RuntimeError, match="send2trash"):
        delete_to_trash_batch([p], dry_run=False)
