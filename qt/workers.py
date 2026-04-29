"""Qt 백그라운드 스캔/삭제 워커.

`queue.Queue` + `self.after()` 폴링 패턴(Tk)을 `QObject` + Signal/Slot으로 대체.
워커는 `QThread`에서 동작하고 진행률은 큐드 시그널로 메인 스레드에 전달됨.

ScanController가 외부 facade — Worker/Thread 수명을 캡슐화.
"""
from __future__ import annotations

import threading
from concurrent.futures import ProcessPoolExecutor
from typing import Optional

from PySide6.QtCore import QObject, QThread, Signal, Slot

from dcp_core import (
    HashAlgo, ScanCanceled, ScanConfig, ScanProgress,
    DuplicateGroup, find_duplicates, find_perceptual_image_duplicates,
    delete_to_trash_batch, _worker_init,
)


class ScanWorker(QObject):
    progress = Signal(str, int, int, int, int)
    done = Signal(list)
    error = Signal(str)
    canceled = Signal()

    def __init__(self):
        super().__init__()
        self._stop_evt = threading.Event()
        self._pool: Optional[ProcessPoolExecutor] = None

    @Slot(list, object, bool, int)
    def run(self, roots, cfg: ScanConfig, perceptual: bool = False, threshold: int = 5):
        self._stop_evt.clear()
        try:
            if self._pool is None:
                self._pool = ProcessPoolExecutor(
                    max_workers=cfg.workers, initializer=_worker_init,
                )

            def _on_progress(p: ScanProgress):
                self.progress.emit(
                    p.phase, p.files_walked, p.files_hashed,
                    p.files_to_hash, p.groups_found,
                )

            groups = find_duplicates(
                roots, cfg, pool=self._pool,
                progress_cb=_on_progress, stop_evt=self._stop_evt,
            )
            if perceptual:
                try:
                    pgroups = find_perceptual_image_duplicates(
                        roots, cfg, threshold=threshold,
                        progress_cb=_on_progress, stop_evt=self._stop_evt,
                    )
                    groups = groups + pgroups
                except RuntimeError as e:
                    self.error.emit(f"PHash 비활성: {e}")
            self.done.emit(groups)
        except ScanCanceled:
            self.canceled.emit()
        except Exception as e:
            self.error.emit(f"{type(e).__name__}: {e}")

    def cancel(self):
        self._stop_evt.set()

    def shutdown_pool(self):
        if self._pool is not None:
            try:
                self._pool.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass
            self._pool = None


class ScanController(QObject):
    """High-level facade. Owns worker thread lifecycle.

    사용 패턴:
        ctrl = ScanController(parent)
        ctrl.progress.connect(...); ctrl.scan_done.connect(...)
        ctrl.start(roots, cfg)
        ctrl.cancel()  # 즉시 stop_evt set
        ctrl.shutdown()  # 앱 종료 시
    """
    progress = Signal(str, int, int, int, int)
    scan_done = Signal(list)
    scan_error = Signal(str)
    scan_canceled = Signal()

    _start_request = Signal(list, object, bool, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._thread = QThread()
        self._worker = ScanWorker()
        self._worker.moveToThread(self._thread)

        self._worker.progress.connect(self.progress)
        self._worker.done.connect(self.scan_done)
        self._worker.error.connect(self.scan_error)
        self._worker.canceled.connect(self.scan_canceled)

        self._start_request.connect(self._worker.run)
        self._thread.start()

    def start(self, roots: list[str], cfg: Optional[ScanConfig] = None,
              *, perceptual: bool = False, threshold: int = 5):
        if cfg is None:
            cfg = ScanConfig(algo=HashAlgo.best_available())
        self._start_request.emit(list(roots), cfg, perceptual, threshold)

    def cancel(self):
        self._worker.cancel()

    def shutdown(self):
        self._worker.cancel()
        self._worker.shutdown_pool()
        self._thread.quit()
        self._thread.wait(2000)


class TrashWorker(QObject):
    progress = Signal(int, int, str)
    done = Signal(list, list)
    error = Signal(str)

    def __init__(self):
        super().__init__()
        self._stop_evt = threading.Event()

    @Slot(list, bool, object, str)
    def run(self, paths, dry_run, cache, batch_id):
        self._stop_evt.clear()
        try:
            def cb(idx, total, current):
                self.progress.emit(idx, total, current or "")
            ok, fail = delete_to_trash_batch(
                paths, dry_run=dry_run, progress_cb=cb,
                stop_evt=self._stop_evt, cache=cache, batch_id=batch_id,
            )
            self.done.emit(ok, fail)
        except Exception as e:
            self.error.emit(f"{type(e).__name__}: {e}")

    def cancel(self):
        self._stop_evt.set()


class TrashController(QObject):
    progress = Signal(int, int, str)
    trash_done = Signal(list, list)
    trash_error = Signal(str)

    _start_request = Signal(list, bool, object, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._thread = QThread()
        self._worker = TrashWorker()
        self._worker.moveToThread(self._thread)
        self._worker.progress.connect(self.progress)
        self._worker.done.connect(self.trash_done)
        self._worker.error.connect(self.trash_error)
        self._start_request.connect(self._worker.run)
        self._thread.start()

    def start(self, paths: list[str], *, dry_run: bool, cache,
              batch_id: Optional[str] = None):
        import time, uuid
        bid = batch_id or f"batch-{int(time.time()*1000)}-{uuid.uuid4().hex[:8]}"
        self._start_request.emit(list(paths), dry_run, cache, bid)
        return bid

    def cancel(self):
        self._worker.cancel()

    def shutdown(self):
        self._worker.cancel()
        self._thread.quit()
        self._thread.wait(2000)
