"""중앙 설정 facade — QSettings 위에 ScanConfig/ProtectedPaths 빌더 + 시그널 알림.

모든 다이얼로그/워커/뷰는 단일 AppState 인스턴스를 공유. settings_changed 시그널로
변경 알림 → 영향 받는 컴포넌트만 갱신.

키 네임스페이스:
  scan/*   — find_duplicates 입력
  safety/* — protected paths, dry-run, drive type, strict_system
  ui/*     — 윈도우 geometry, 컬럼 폭, 등
  log/*    — 로그 활성화 + 레벨
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QObject, QSettings, Signal

from dcp_core import (
    HashAlgo, ScanConfig, ProtectedPaths,
    HashCache, default_cache_path, app_data_dir,
)


ORG = "DuplicateCleanerPro"
APP = "DuplicateCleanerProQt"


def _avail_algos() -> set[HashAlgo]:
    return {a for a in HashAlgo if HashAlgo.is_available(a)}


def _qbool(v, default: bool = False) -> bool:
    if isinstance(v, bool):
        return v
    if v is None:
        return default
    s = str(v).lower()
    return s in ("1", "true", "yes", "on")


def _qint(v, default: int = 0) -> int:
    try:
        return int(v) if v is not None else default
    except (TypeError, ValueError):
        return default


class AppState(QObject):
    settings_changed = Signal()

    def __init__(self):
        super().__init__()
        self.qs = QSettings(ORG, APP)
        self._cache: Optional[HashCache] = None

    def cache(self) -> HashCache:
        if self._cache is None:
            self._cache = HashCache(default_cache_path())
        return self._cache

    def close_cache(self):
        if self._cache is not None:
            self._cache.close()
            self._cache = None

    def get(self, key: str, default=None):
        return self.qs.value(key, default)

    def set(self, key: str, value):
        self.qs.setValue(key, value)

    def commit(self):
        self.qs.sync()
        self.settings_changed.emit()

    def hash_algo(self) -> HashAlgo:
        v = str(self.qs.value("scan/algo", HashAlgo.best_available().value))
        try:
            a = HashAlgo(v)
        except ValueError:
            a = HashAlgo.best_available()
        if a not in _avail_algos():
            a = HashAlgo.best_available()
        return a

    def workers(self) -> int:
        import os
        default = max(1, (os.cpu_count() or 4) - 1)
        return max(1, _qint(self.qs.value("scan/workers", default), default))

    def use_prefix(self) -> bool:
        return _qbool(self.qs.value("scan/use_prefix", True), True)

    def perceptual(self) -> bool:
        return _qbool(self.qs.value("scan/perceptual", False), False)

    def perceptual_threshold(self) -> int:
        return _qint(self.qs.value("scan/perceptual_threshold", 5), 5)

    def min_size_mb(self) -> int:
        return _qint(self.qs.value("scan/min_size_mb", 0), 0)

    def max_size_mb(self) -> int:
        return _qint(self.qs.value("scan/max_size_mb", 0), 0)

    def include_exts(self) -> str:
        return str(self.qs.value("scan/include_exts", "") or "")

    def exclude_exts(self) -> str:
        return str(self.qs.value("scan/exclude_exts", "") or "")

    def skip_dirs(self) -> str:
        return str(self.qs.value("scan/skip_dirs", _default_skip()) or _default_skip())

    def dry_run(self) -> bool:
        return _qbool(self.qs.value("safety/dry_run", False), False)

    def skip_remote_drives(self) -> bool:
        return _qbool(self.qs.value("safety/skip_remote", True), True)

    def skip_removable_drives(self) -> bool:
        return _qbool(self.qs.value("safety/skip_removable", False), False)

    def strict_system(self) -> bool:
        return _qbool(self.qs.value("safety/strict_system", False), False)

    def enable_logging(self) -> bool:
        return _qbool(self.qs.value("log/enable", False), False)

    def log_level(self) -> str:
        return str(self.qs.value("log/level", "INFO") or "INFO")

    def build_protected_paths(self) -> ProtectedPaths:
        return ProtectedPaths()

    def build_scan_config(self, *, full_drive: bool) -> ScanConfig:
        skip_str = self.skip_dirs()
        skip_set = {s for s in skip_str.split(';') if s.strip()}
        min_b = self.min_size_mb() * 1024 * 1024
        max_b = self.max_size_mb() * 1024 * 1024 if self.max_size_mb() > 0 else 0
        inc = {e.strip() for e in self.include_exts().split(',') if e.strip()}
        exc = {e.strip() for e in self.exclude_exts().split(',') if e.strip()}
        return ScanConfig(
            skip_dirs=skip_set,
            min_size=min_b, max_size=max_b,
            include_exts=inc, exclude_exts=exc,
            algo=self.hash_algo(),
            workers=self.workers(),
            use_prefix=self.use_prefix(),
            follow_symlinks=False,
            protected=self.build_protected_paths() if full_drive else None,
            cache=self.cache(),
            skip_remote_drives=self.skip_remote_drives(),
            skip_removable_drives=self.skip_removable_drives(),
            strict_system=self.strict_system(),
        )


def _default_skip() -> str:
    import os
    return ("$RECYCLE.BIN;System Volume Information"
            if os.name == 'nt'
            else ".Trashes;.Spotlight-V100;.fseventsd;System;.DS_Store")


def app_data() -> str:
    return str(app_data_dir())
