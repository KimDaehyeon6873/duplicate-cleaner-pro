"""
dcp_core.py — Duplicate Cleaner Pro 코어 dedup 엔진 (v2 modernization)

순수 도메인 로직. Tkinter 의존성 없음 → CLI / PySide6 프론트엔드 재사용 가능.

Public API:
    HashAlgo, HashCache, ProtectedPaths
    ScanConfig, ScanProgress, DuplicateGroup, ScanCanceled
    iter_files, find_duplicates, find_perceptual_image_duplicates
    delete_to_trash_batch, is_root_drive, has_full_disk_access_macos

설계 원칙:
    1. xxh3 우선(비암호 dedup엔 충분), BLAKE3/SHA-256 fallback
    2. SQLite WAL 캐시: (path, size, mtime, ino, dev, algo) 키 → 두 번째 스캔 거의 무료
    3. os.scandir 기반 명시적 스택 walker (rglob/Path.stat 중복 호출 제거)
    4. 헤더 프리픽스(64KB) 단축평가 → 풀 해시 회피
    5. ProcessPoolExecutor 외부 주입(재사용)
    6. 하드링크/심볼릭링크 inode 기반 자동 dedup
    7. ScanCanceled 예외로 즉시 취소 반응
    8. 보호 경로 화이트리스트(macOS TCC, Windows known folders, Linux /proc·/sys·/dev)
    9. 드라이런 + Undo 큐(SQLite 기반)
"""
from __future__ import annotations

import contextlib
import hashlib
import logging
import os
import sqlite3
import stat as _stat
import sys
import threading
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable, Iterable, Iterator, Optional

logger = logging.getLogger(__name__)

# ─────────────────────────────── Hash algorithms ────────────────────────────

class HashAlgo(str, Enum):
    """Dedup용 해시 알고리즘. 기본 xxh3_128 (비암호, ~3-10× faster than BLAKE3)."""
    XXH3_128 = "xxh3_128"
    BLAKE3 = "blake3"
    SHA256 = "sha256"

    @classmethod
    def best_available(cls) -> "HashAlgo":
        try:
            import xxhash  # noqa: F401
            return cls.XXH3_128
        except ImportError:
            try:
                import blake3  # noqa: F401
                return cls.BLAKE3
            except ImportError:
                return cls.SHA256

    @classmethod
    def is_available(cls, algo: "HashAlgo") -> bool:
        try:
            _hasher_factory(algo)()
            return True
        except Exception:
            return False


def _hasher_factory(algo: HashAlgo):
    if algo == HashAlgo.XXH3_128:
        import xxhash
        return xxhash.xxh3_128
    if algo == HashAlgo.BLAKE3:
        from blake3 import blake3 as _b3
        return _b3
    return hashlib.sha256


PREFIX_BYTES = 64 * 1024          # 64 KB 헤더 단축평가
FULL_BUF = 8 * 1024 * 1024        # 8 MB 스트리밍 버퍼


def hash_file_full(path: str | os.PathLike, algo: HashAlgo) -> str:
    h = _hasher_factory(algo)()
    with open(path, "rb", buffering=0) as f:
        while True:
            chunk = f.read(FULL_BUF)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def hash_file_prefix(path: str | os.PathLike, algo: HashAlgo, *, n: int = PREFIX_BYTES) -> str:
    h = _hasher_factory(algo)()
    with open(path, "rb", buffering=0) as f:
        chunk = f.read(n)
        if chunk:
            h.update(chunk)
    return h.hexdigest()


# ProcessPoolExecutor용 모듈 레벨 워커 (picklable 필수)
def _worker_hash_full(args: tuple[str, str]) -> tuple[str, Optional[str], Optional[str]]:
    """Returns (path, hash_hex_or_None, error_str_or_None)."""
    path, algo_name = args
    try:
        return (path, hash_file_full(path, HashAlgo(algo_name)), None)
    except Exception as e:
        return (path, None, f"{type(e).__name__}: {e}")


def _worker_hash_prefix(args: tuple[str, str, int]) -> tuple[str, Optional[str], Optional[str]]:
    path, algo_name, n = args
    try:
        return (path, hash_file_prefix(path, HashAlgo(algo_name), n=n), None)
    except Exception as e:
        return (path, None, f"{type(e).__name__}: {e}")


# ─────────────────────────────── SQLite cache ───────────────────────────────

class HashCache:
    """SQLite WAL 기반 해시 캐시 + 삭제 Undo 큐.

    캐시 키: (path, algo). (size, mtime, ino, dev) 가 일치할 때만 hit으로 간주.
    파일이 수정되면 자동 invalidate.

    Thread-safe via internal RLock; isolation_level=None + WAL로 reader/writer 동시성.
    """
    SCHEMA = """
    CREATE TABLE IF NOT EXISTS file_hashes (
        path TEXT NOT NULL,
        size INTEGER NOT NULL,
        mtime REAL NOT NULL,
        ino INTEGER NOT NULL,
        dev INTEGER NOT NULL,
        algo TEXT NOT NULL,
        prefix_hash TEXT,
        full_hash TEXT,
        ts REAL NOT NULL,
        PRIMARY KEY (path, algo)
    );
    CREATE INDEX IF NOT EXISTS idx_full_hash ON file_hashes(full_hash);
    CREATE INDEX IF NOT EXISTS idx_size_prefix ON file_hashes(size, prefix_hash);

    CREATE TABLE IF NOT EXISTS undo_queue (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        original_path TEXT NOT NULL,
        size INTEGER,
        ts REAL NOT NULL,
        batch_id TEXT NOT NULL,
        restored INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX IF NOT EXISTS idx_undo_batch ON undo_queue(batch_id);
    """

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            str(self.db_path), check_same_thread=False, isolation_level=None
        )
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA synchronous=NORMAL;")
        self._conn.execute("PRAGMA temp_store=MEMORY;")
        self._conn.executescript(self.SCHEMA)

    def close(self):
        with self._lock:
            with contextlib.suppress(Exception):
                self._conn.close()

    # ─── Hash cache ─────────────────────────────────────────
    def get_full(self, path: str, size: int, mtime: float, ino: int, dev: int, algo: HashAlgo) -> Optional[str]:
        with self._lock:
            row = self._conn.execute(
                "SELECT full_hash FROM file_hashes "
                "WHERE path=? AND algo=? AND size=? AND mtime=? AND ino=? AND dev=? "
                "AND full_hash IS NOT NULL",
                (path, algo.value, size, mtime, ino, dev),
            ).fetchone()
            return row[0] if row else None

    def get_prefix(self, path: str, size: int, mtime: float, ino: int, dev: int, algo: HashAlgo) -> Optional[str]:
        with self._lock:
            row = self._conn.execute(
                "SELECT prefix_hash FROM file_hashes "
                "WHERE path=? AND algo=? AND size=? AND mtime=? AND ino=? AND dev=? "
                "AND prefix_hash IS NOT NULL",
                (path, algo.value, size, mtime, ino, dev),
            ).fetchone()
            return row[0] if row else None

    def put_prefix(self, path: str, size: int, mtime: float, ino: int, dev: int, algo: HashAlgo, prefix_hash: str):
        with self._lock:
            self._conn.execute(
                "INSERT INTO file_hashes(path,size,mtime,ino,dev,algo,prefix_hash,ts) "
                "VALUES(?,?,?,?,?,?,?,?) "
                "ON CONFLICT(path,algo) DO UPDATE SET "
                "size=excluded.size,mtime=excluded.mtime,ino=excluded.ino,dev=excluded.dev,"
                "prefix_hash=excluded.prefix_hash,ts=excluded.ts",
                (path, size, mtime, ino, dev, algo.value, prefix_hash, time.time()),
            )

    def put_full(self, path: str, size: int, mtime: float, ino: int, dev: int, algo: HashAlgo,
                 full_hash: str, prefix_hash: Optional[str] = None):
        with self._lock:
            self._conn.execute(
                "INSERT INTO file_hashes(path,size,mtime,ino,dev,algo,prefix_hash,full_hash,ts) "
                "VALUES(?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(path,algo) DO UPDATE SET "
                "size=excluded.size,mtime=excluded.mtime,ino=excluded.ino,dev=excluded.dev,"
                "prefix_hash=COALESCE(excluded.prefix_hash, file_hashes.prefix_hash),"
                "full_hash=excluded.full_hash,ts=excluded.ts",
                (path, size, mtime, ino, dev, algo.value, prefix_hash, full_hash, time.time()),
            )

    def vacuum_stale(self, max_age_days: int = 90):
        with self._lock:
            self._conn.execute(
                "DELETE FROM file_hashes WHERE ts < ?",
                (time.time() - max_age_days * 86400,),
            )

    # ─── Undo queue ─────────────────────────────────────────
    def record_deletions(self, paths: list[Path], batch_id: str):
        ts = time.time()
        rows = []
        for p in paths:
            try:
                size = p.stat().st_size
            except OSError:
                size = None
            rows.append((str(p), size, ts, batch_id))
        with self._lock:
            self._conn.executemany(
                "INSERT INTO undo_queue(original_path,size,ts,batch_id) VALUES (?,?,?,?)",
                rows,
            )

    def list_recent_batches(self, limit: int = 20) -> list[tuple[str, int, float]]:
        with self._lock:
            return list(self._conn.execute(
                "SELECT batch_id, COUNT(*), MAX(ts) FROM undo_queue "
                "WHERE restored=0 GROUP BY batch_id ORDER BY MAX(ts) DESC LIMIT ?",
                (limit,),
            ))

    def get_batch(self, batch_id: str) -> list[str]:
        with self._lock:
            return [r[0] for r in self._conn.execute(
                "SELECT original_path FROM undo_queue WHERE batch_id=? AND restored=0",
                (batch_id,),
            )]

    def mark_batch_restored(self, batch_id: str):
        with self._lock:
            self._conn.execute(
                "UPDATE undo_queue SET restored=1 WHERE batch_id=?",
                (batch_id,),
            )


# ─────────────────────────────── Protected paths ─────────────────────────────

def _normalize(p: str | os.PathLike) -> str:
    """경로 정규화 — realpath로 심볼릭 링크 해결(macOS /var→/private/var) + normcase."""
    s = os.fspath(p)
    try:
        s = os.path.realpath(s)
    except OSError:
        s = os.path.abspath(s)
    return os.path.normcase(s)


def _windows_known_folders() -> set[str]:
    """SHGetKnownFolderPath 또는 환경변수 기반 보호 경로 best-effort."""
    paths: set[str] = set()
    if os.name != "nt":
        return paths
    for var in ("WINDIR", "SYSTEMROOT", "PROGRAMFILES", "PROGRAMFILES(X86)",
                "PROGRAMDATA", "ALLUSERSPROFILE"):
        val = os.environ.get(var)
        if val:
            paths.add(_normalize(val))
    sys_drive = os.environ.get("SYSTEMDRIVE")
    if sys_drive:
        for sub in ("Recovery", "$Recycle.Bin", "System Volume Information",
                    "Config.Msi"):
            paths.add(_normalize(os.path.join(sys_drive + os.sep, sub)))
    return paths


def _default_protected_paths() -> set[str]:
    paths: set[str] = set()
    if sys.platform.startswith("darwin"):
        # macOS: TCC 보호 + 시스템 루트
        paths.update({
            "/System", "/usr", "/bin", "/sbin", "/private",
            "/Library/Apple", "/Library/Application Support/com.apple.TCC",
            "/Library/Keychains",
        })
        home = str(Path.home())
        paths.update({
            f"{home}/Library/Mail",
            f"{home}/Library/Messages",
            f"{home}/Library/Calendars",
            f"{home}/Library/Application Support/AddressBook",
            f"{home}/Library/Application Support/MobileSync",
            f"{home}/Library/Safari",
            f"{home}/Library/HomeKit",
            f"{home}/Library/Suggestions",
            f"{home}/Library/Cookies",
            f"{home}/Library/IdentityServices",
            f"{home}/Library/PersonalizationPortrait",
        })
    elif os.name == "nt":
        paths.update(_windows_known_folders())
    else:
        # Linux & 기타 POSIX
        paths.update({
            "/proc", "/sys", "/dev", "/boot", "/etc", "/usr", "/sbin", "/bin",
            "/lib", "/lib32", "/lib64", "/libx32",
            "/var/lib", "/var/cache", "/var/log", "/var/spool",
            "/run", "/snap", "/lost+found",
        })
    return {_normalize(p) for p in paths if p}


@dataclass
class ProtectedPaths:
    """OS별 보호 경로 화이트리스트. is_protected(path) 는 prefix-match.

    경로 정규화는 모두 realpath 기반 — 심볼릭 링크 일관 처리 (macOS /var ↔ /private/var).

    사용 예:
        prot = ProtectedPaths()
        prot.add('/private/var')
        if prot.is_protected('/System/Library/foo'): ...
    """
    paths: set[str] = field(default_factory=_default_protected_paths)

    def is_protected(self, p: str | os.PathLike) -> bool:
        ap = _normalize(p)
        for prot in self.paths:
            if ap == prot or ap.startswith(prot + os.sep):
                return True
        return False

    def add(self, p: str):
        self.paths.add(_normalize(p))


# ─────────────────────────────── Walker ──────────────────────────────────────

@dataclass(slots=True)
class FileEntry:
    path: str
    size: int
    mtime: float
    ino: int
    dev: int


class ScanCanceled(Exception):
    """stop_evt 가 set 되었을 때 walker/find_duplicates 가 즉시 raise."""


def _check_cancel(stop_evt: Optional[threading.Event]):
    if stop_evt is not None and stop_evt.is_set():
        raise ScanCanceled()


def _norm_exts(exts: Iterable[str]) -> set[str]:
    out: set[str] = set()
    for e in exts:
        if not e:
            continue
        e = e.strip().lower()
        if not e:
            continue
        out.add(e if e.startswith(".") else f".{e}")
    return out


def iter_files(
    roots: Iterable[str | os.PathLike],
    *,
    skip_dirs: Iterable[str] = (),
    min_size: int = 0,
    max_size: int = 0,
    include_exts: Iterable[str] = (),
    exclude_exts: Iterable[str] = (),
    follow_symlinks: bool = False,
    protected: Optional[ProtectedPaths] = None,
    on_error: Optional[Callable[[str, BaseException], None]] = None,
    stop_evt: Optional[threading.Event] = None,
    cancel_check_interval: int = 200,
) -> Iterator[FileEntry]:
    """scandir 기반 명시적 스택 walker. 파일당 stat() 1회.

    - skip_dirs: 디렉터리 basename 매칭 (set)
    - protected: 절대경로 prefix 매칭 (디렉터리째 가지치기)
    - stop_evt: 주기적 체크 → ScanCanceled
    """
    skip_set = {s for s in skip_dirs if s}
    inc = _norm_exts(include_exts)
    exc = _norm_exts(exclude_exts)

    counter = 0
    stack: list[str] = []
    sym_seen: set[tuple[int, int]] = set()  # 심볼릭 루프 가드

    for r in roots:
        rp = os.path.abspath(os.fspath(r))
        if protected and protected.is_protected(rp):
            logger.info("skipping protected root: %s", rp)
            continue
        stack.append(rp)

    while stack:
        counter += 1
        if counter % cancel_check_interval == 0:
            _check_cancel(stop_evt)

        d = stack.pop()
        try:
            it = os.scandir(d)
        except OSError as e:
            if on_error:
                on_error(d, e)
            continue

        with it:
            for entry in it:
                try:
                    name = entry.name
                    if name in skip_set:
                        continue
                    full = entry.path
                    if protected and protected.is_protected(full):
                        continue

                    is_sym = entry.is_symlink()
                    if is_sym and not follow_symlinks:
                        continue

                    try:
                        st = entry.stat(follow_symlinks=follow_symlinks)
                    except OSError as e:
                        if on_error:
                            on_error(full, e)
                        continue

                    mode = st.st_mode
                    if _stat.S_ISDIR(mode):
                        if follow_symlinks and is_sym:
                            key = (st.st_dev, st.st_ino)
                            if key in sym_seen:
                                continue
                            sym_seen.add(key)
                        stack.append(full)
                        continue

                    if not _stat.S_ISREG(mode):
                        continue

                    size = st.st_size
                    if min_size and size < min_size:
                        continue
                    if max_size and size > max_size:
                        continue

                    if inc or exc:
                        ext = os.path.splitext(name)[1].lower()
                        if inc and ext not in inc:
                            continue
                        if exc and ext in exc:
                            continue

                    yield FileEntry(full, size, st.st_mtime, st.st_ino, st.st_dev)

                except ScanCanceled:
                    raise
                except OSError as e:
                    if on_error:
                        on_error(entry.path, e)


# ─────────────────────────────── Find duplicates ────────────────────────────

@dataclass(slots=True)
class ScanProgress:
    phase: str = "init"           # walk | prehash | hash | phash | done | canceled
    files_walked: int = 0
    files_to_hash: int = 0
    files_hashed: int = 0
    bytes_to_hash: int = 0
    bytes_hashed: int = 0
    groups_found: int = 0
    bytes_reclaimable: int = 0


@dataclass
class ScanConfig:
    skip_dirs: set[str] = field(default_factory=set)
    min_size: int = 0
    max_size: int = 0
    include_exts: set[str] = field(default_factory=set)
    exclude_exts: set[str] = field(default_factory=set)
    algo: HashAlgo = field(default_factory=HashAlgo.best_available)
    workers: int = max(1, (os.cpu_count() or 4) - 1)
    use_prefix: bool = True
    follow_symlinks: bool = False
    protected: Optional[ProtectedPaths] = None
    cache: Optional[HashCache] = None


@dataclass
class DuplicateGroup:
    key: str           # full hash 또는 'phash:...'
    paths: list[str]
    size: int          # 대표 파일 크기 (그룹 내 모든 파일 동일 — exact dedup 기준)

    @property
    def reclaimable(self) -> int:
        return self.size * max(0, len(self.paths) - 1)


def find_duplicates(
    roots: Iterable[str | os.PathLike],
    cfg: ScanConfig,
    *,
    pool: Optional[ProcessPoolExecutor] = None,
    progress_cb: Optional[Callable[[ScanProgress], None]] = None,
    stop_evt: Optional[threading.Event] = None,
) -> list[DuplicateGroup]:
    """3-phase exact dedup 파이프라인.

    Phase 1: walk + size pre-bucket (+ inode dedup → 하드링크 자동 제외)
    Phase 2 (optional): prefix(64KB) 해시로 단축평가 → 큰 후보 그룹 가지치기
    Phase 3: full hash. 캐시 hit 시 재계산 스킵.

    Pool: 외부에서 주입하면 재사용(생성/해체 비용 절감).
    Cancellation: phase 경계 + 해시 결과 수신 루프에서 stop_evt 검사 → ScanCanceled.
    """
    progress = ScanProgress(phase="walk")

    def emit():
        if progress_cb:
            progress_cb(progress)

    # ── Phase 1: walk ─────────────────────────────────────
    by_size: dict[int, list[FileEntry]] = defaultdict(list)
    seen_inodes: set[tuple[int, int]] = set()

    try:
        for fe in iter_files(
            roots,
            skip_dirs=cfg.skip_dirs,
            min_size=cfg.min_size,
            max_size=cfg.max_size,
            include_exts=cfg.include_exts,
            exclude_exts=cfg.exclude_exts,
            follow_symlinks=cfg.follow_symlinks,
            protected=cfg.protected,
            stop_evt=stop_evt,
        ):
            # 하드링크/동일 inode → 첫 등장만 유지
            if fe.dev != 0 or fe.ino != 0:
                key = (fe.dev, fe.ino)
                if key in seen_inodes:
                    continue
                seen_inodes.add(key)
            by_size[fe.size].append(fe)
            progress.files_walked += 1
            if progress.files_walked % 500 == 0:
                emit()
    except ScanCanceled:
        progress.phase = "canceled"
        emit()
        raise

    _check_cancel(stop_evt)
    candidates = {sz: lst for sz, lst in by_size.items() if len(lst) > 1 and sz > 0}
    progress.files_to_hash = sum(len(v) for v in candidates.values())
    progress.bytes_to_hash = sum(sz * len(v) for sz, v in candidates.items())
    progress.phase = "prehash" if cfg.use_prefix else "hash"
    emit()

    own_pool = pool is None
    if own_pool:
        pool = ProcessPoolExecutor(max_workers=cfg.workers)

    final_groups: dict[str, list[FileEntry]] = defaultdict(list)

    def _resolve_full(entries: list[FileEntry]) -> dict[str, list[FileEntry]]:
        groups: dict[str, list[FileEntry]] = defaultdict(list)
        pending: list[FileEntry] = []
        if cfg.cache:
            for fe in entries:
                h = cfg.cache.get_full(fe.path, fe.size, fe.mtime, fe.ino, fe.dev, cfg.algo)
                if h is not None:
                    groups[h].append(fe)
                    progress.files_hashed += 1
                    progress.bytes_hashed += fe.size
                else:
                    pending.append(fe)
        else:
            pending = list(entries)

        if pending:
            futures = {
                pool.submit(_worker_hash_full, (fe.path, cfg.algo.value)): fe
                for fe in pending
            }
            try:
                from concurrent.futures import as_completed
                for fut in as_completed(futures):
                    fe = futures[fut]
                    _check_cancel(stop_evt)
                    try:
                        _, h, err = fut.result()
                    except Exception as e:
                        h, err = None, str(e)
                    progress.files_hashed += 1
                    if err or h is None:
                        logger.warning("full-hash 실패 %s: %s", fe.path, err)
                        continue
                    groups[h].append(fe)
                    progress.bytes_hashed += fe.size
                    if cfg.cache:
                        cfg.cache.put_full(fe.path, fe.size, fe.mtime, fe.ino, fe.dev, cfg.algo, h)
                    if progress.files_hashed % 50 == 0:
                        emit()
            except ScanCanceled:
                # 미완 future 취소 시도
                for fut in futures:
                    fut.cancel()
                raise
        return groups

    try:
        if cfg.use_prefix:
            for sz, entries in candidates.items():
                _check_cancel(stop_evt)
                # 작은 파일·소수 후보는 프리픽스 단계 생략
                if len(entries) <= 2 or sz <= PREFIX_BYTES * 2:
                    g = _resolve_full(entries)
                    for h, lst in g.items():
                        final_groups[h].extend(lst)
                    continue

                pre_buckets: dict[str, list[FileEntry]] = defaultdict(list)
                pending: list[FileEntry] = []
                pre_hits: dict[str, str] = {}  # path → prefix_hash

                if cfg.cache:
                    for fe in entries:
                        ph = cfg.cache.get_prefix(fe.path, fe.size, fe.mtime, fe.ino, fe.dev, cfg.algo)
                        if ph is not None:
                            pre_hits[fe.path] = ph
                        else:
                            pending.append(fe)
                else:
                    pending = list(entries)

                if pending:
                    futures = {
                        pool.submit(_worker_hash_prefix, (fe.path, cfg.algo.value, PREFIX_BYTES)): fe
                        for fe in pending
                    }
                    from concurrent.futures import as_completed
                    for fut in as_completed(futures):
                        fe = futures[fut]
                        _check_cancel(stop_evt)
                        try:
                            _, ph, err = fut.result()
                        except Exception as e:
                            ph, err = None, str(e)
                        if err or ph is None:
                            logger.warning("prefix-hash 실패 %s: %s", fe.path, err)
                            continue
                        pre_hits[fe.path] = ph
                        if cfg.cache:
                            cfg.cache.put_prefix(fe.path, fe.size, fe.mtime, fe.ino, fe.dev, cfg.algo, ph)

                for fe in entries:
                    ph = pre_hits.get(fe.path)
                    if ph is not None:
                        pre_buckets[ph].append(fe)

                # 동일 prefix 후보군만 풀 해시
                progress.phase = "hash"
                for ph, bucket in pre_buckets.items():
                    if len(bucket) <= 1:
                        # 단축평가 ✓ 풀 해시 회피
                        progress.files_hashed += len(bucket)
                        progress.bytes_hashed += sum(fe.size for fe in bucket)
                        continue
                    _check_cancel(stop_evt)
                    g = _resolve_full(bucket)
                    for h, lst in g.items():
                        final_groups[h].extend(lst)
                emit()
        else:
            for entries in candidates.values():
                _check_cancel(stop_evt)
                g = _resolve_full(entries)
                for h, lst in g.items():
                    final_groups[h].extend(lst)

    except ScanCanceled:
        progress.phase = "canceled"
        emit()
        if own_pool:
            pool.shutdown(wait=False, cancel_futures=True)
        raise
    finally:
        if own_pool:
            pool.shutdown(wait=False, cancel_futures=True)

    # ── 결과 빌드 ─────────────────────────────────────────
    out: list[DuplicateGroup] = []
    for h, lst in final_groups.items():
        if len(lst) > 1:
            out.append(DuplicateGroup(key=h, paths=[fe.path for fe in lst], size=lst[0].size))
    progress.groups_found = len(out)
    progress.bytes_reclaimable = sum(g.reclaimable for g in out)
    progress.phase = "done"
    emit()
    return out


# ─────────────────────────────── Perceptual hash ────────────────────────────

_IMAGE_EXTS = {
    ".jpg", ".jpeg", ".png", ".gif", ".bmp",
    ".tif", ".tiff", ".webp", ".heic", ".heif",
}


def find_perceptual_image_duplicates(
    roots: Iterable[str | os.PathLike],
    cfg: ScanConfig,
    *,
    threshold: int = 5,
    progress_cb: Optional[Callable[[ScanProgress], None]] = None,
    stop_evt: Optional[threading.Event] = None,
) -> list[DuplicateGroup]:
    """이미지 PHash 기반 시각적 유사 dedup.

    "재압축/리사이즈/EXIF만 다른 사진"을 잡음.
    threshold: 64-bit phash 해밍 거리 ≤ 이면 동일군.
    """
    try:
        import imagehash
        from PIL import Image
    except ImportError as e:
        raise RuntimeError(
            "PHash 스캔은 imagehash + Pillow 필요: pip install imagehash Pillow"
        ) from e

    progress = ScanProgress(phase="walk")

    def emit():
        if progress_cb:
            progress_cb(progress)

    image_entries: list[FileEntry] = []
    for fe in iter_files(
        roots,
        skip_dirs=cfg.skip_dirs,
        min_size=cfg.min_size,
        max_size=cfg.max_size,
        include_exts=_IMAGE_EXTS,
        exclude_exts=cfg.exclude_exts,
        follow_symlinks=cfg.follow_symlinks,
        protected=cfg.protected,
        stop_evt=stop_evt,
    ):
        image_entries.append(fe)
        progress.files_walked += 1
        if progress.files_walked % 200 == 0:
            emit()

    progress.phase = "phash"
    progress.files_to_hash = len(image_entries)
    emit()

    def _phash_one(p: str):
        try:
            with Image.open(p) as im:
                return imagehash.phash(im)
        except Exception as e:
            logger.warning("PHash 실패 %s: %s", p, e)
            return None

    hashes: list[tuple[FileEntry, object]] = []
    with ThreadPoolExecutor(max_workers=cfg.workers) as ex:
        for fe, h in zip(
            image_entries,
            ex.map(_phash_one, [fe.path for fe in image_entries]),
        ):
            _check_cancel(stop_evt)
            if h is not None:
                hashes.append((fe, h))
            progress.files_hashed += 1
            if progress.files_hashed % 50 == 0:
                emit()

    # Union-Find 클러스터링 (n^2; 수천 장까지 OK, 그 이상은 BK-tree 권장)
    n = len(hashes)
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    for i in range(n):
        if i % 100 == 0:
            _check_cancel(stop_evt)
        hi = hashes[i][1]
        for j in range(i + 1, n):
            if hi - hashes[j][1] <= threshold:
                union(i, j)

    cluster: dict[int, list[FileEntry]] = defaultdict(list)
    for i in range(n):
        cluster[find(i)].append(hashes[i][0])

    out: list[DuplicateGroup] = []
    for k, lst in cluster.items():
        if len(lst) > 1:
            out.append(DuplicateGroup(
                key=f"phash:{str(hashes[k][1])}",
                paths=[fe.path for fe in lst],
                size=max(fe.size for fe in lst),
            ))
    progress.groups_found = len(out)
    progress.bytes_reclaimable = sum(g.reclaimable for g in out)
    progress.phase = "done"
    emit()
    return out


# ─────────────────────────────── Trash batch ────────────────────────────────

def delete_to_trash_batch(
    paths: Iterable[str | os.PathLike],
    *,
    dry_run: bool = False,
    progress_cb: Optional[Callable[[int, int, Optional[str]], None]] = None,
    stop_evt: Optional[threading.Event] = None,
    cache: Optional[HashCache] = None,
    batch_id: Optional[str] = None,
) -> tuple[list[str], list[tuple[str, str]]]:
    """파일을 OS 휴지통으로 일괄 이동. (succeeded, failed) 반환.

    - dry_run: 실제 이동하지 않고 로깅만.
    - cache: 제공 시 undo_queue 에 batch 기록.
    - progress_cb(idx, total, current_path) 주기 콜백.
    """
    paths_list = [str(p) for p in paths]
    total = len(paths_list)
    succeeded: list[str] = []
    failed: list[tuple[str, str]] = []

    if cache and not dry_run and paths_list:
        bid = batch_id or f"batch-{int(time.time() * 1000)}"
        cache.record_deletions([Path(p) for p in paths_list], bid)

    send2trash_fn = None
    if not dry_run:
        try:
            from send2trash import send2trash as send2trash_fn  # type: ignore
        except ImportError as e:
            raise RuntimeError("send2trash 미설치") from e

    for idx, p in enumerate(paths_list, 1):
        if stop_evt and stop_evt.is_set():
            break
        if progress_cb:
            progress_cb(idx, total, p)
        try:
            if dry_run:
                logger.info("[DRY-RUN] would trash: %s", p)
            else:
                send2trash_fn(p)
            succeeded.append(p)
        except Exception as e:
            failed.append((p, f"{type(e).__name__}: {e}"))

    if progress_cb:
        progress_cb(total, total, None)
    return succeeded, failed


# ─────────────────────────────── Mount safety ───────────────────────────────

def is_root_drive(path: str | os.PathLike) -> bool:
    """루트 드라이브(C:\\, /) 여부."""
    p = Path(os.fspath(path)).resolve()
    if os.name == "nt":
        drv = p.drive  # 'C:'
        return str(p).rstrip("\\") == drv
    return str(p) == "/"


def has_full_disk_access_macos() -> Optional[bool]:
    """macOS Full Disk Access 보유 여부 best-effort.

    True/False on macOS, None elsewhere or undeterminable.
    """
    if not sys.platform.startswith("darwin"):
        return None
    probe = Path.home() / "Library" / "Mail"
    if not probe.exists():
        return None
    try:
        next(iter(os.scandir(probe)), None)
        return True
    except PermissionError:
        return False
    except OSError:
        return None


# ─────────────────────────────── Convenience ────────────────────────────────

def app_data_dir() -> Path:
    """OS별 사용자 앱 데이터 디렉터리. 없으면 생성."""
    p = Path.home() / ".DuplicateCleanerPro"
    p.mkdir(parents=True, exist_ok=True)
    return p


def default_cache_path() -> Path:
    return app_data_dir() / "hash_cache.sqlite3"
