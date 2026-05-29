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
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Optional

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


def _bounded_worker_results(
    pool: ProcessPoolExecutor,
    worker: Callable[[Any], tuple[str, Optional[str], Optional[str]]],
    jobs: Iterable[tuple[FileEntry, Any]],
    *,
    max_inflight: int,
    stop_evt: Optional[threading.Event] = None,
) -> Iterator[tuple[FileEntry, tuple[str, Optional[str], Optional[str]]]]:
    """Yield process-pool results while bounding queued Future objects.

    The old scanner submitted every candidate at once, which can allocate
    hundreds of thousands of Future objects for large same-size buckets. This
    sliding window keeps memory proportional to worker count while preserving
    per-file progress and cancellation checks.
    """
    job_iter = iter(jobs)
    in_flight: dict[Any, FileEntry] = {}

    def top_up() -> None:
        while len(in_flight) < max_inflight:
            try:
                fe, args = next(job_iter)
            except StopIteration:
                return
            in_flight[pool.submit(worker, args)] = fe

    top_up()
    try:
        while in_flight:
            _check_cancel(stop_evt)
            done, _ = wait(in_flight, timeout=0.25, return_when=FIRST_COMPLETED)
            if not done:
                continue
            for fut in done:
                fe = in_flight.pop(fut)
                try:
                    result = fut.result()
                except Exception as e:
                    result = (fe.path, None, f"{type(e).__name__}: {e}")
                yield fe, result
                top_up()
    except ScanCanceled:
        for fut in in_flight:
            fut.cancel()
        raise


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


# Windows file attribute constants — Python stat 모듈은 일부만 노출.
# Cloud placeholder 비트는 직접 정의 필요.
_FA_HIDDEN                  = 0x00000002
_FA_SYSTEM                  = 0x00000004
_FA_REPARSE_POINT           = 0x00000400
_FA_OFFLINE                 = 0x00001000
_FA_RECALL_ON_OPEN          = 0x00040000
_FA_RECALL_ON_DATA_ACCESS   = 0x00400000


def expose_cloud_placeholders() -> bool:
    """Windows 전용: OneDrive/Cloud Files placeholder를 disguise → expose 모드 전환.

    호출 안 하면 RECALL_ON_*/OFFLINE/REPARSE_POINT 비트가 마스킹되어 (CPython bpo-39312)
    placeholder가 일반 파일로 보이고 hashing 시 강제 hydrate(다운로드) 발생.
    프로세스 시작 시 1회 호출. 자식 프로세스는 ProcessPoolExecutor initializer로 전파.

    Returns: Windows에서 성공 시 True, 그 외 OS는 False (no-op).
    """
    if os.name != "nt":
        return False
    try:
        import ctypes
        ntdll = ctypes.WinDLL("ntdll")
        ntdll.RtlSetProcessPlaceholderCompatibilityMode.restype = ctypes.c_char
        ntdll.RtlSetProcessPlaceholderCompatibilityMode(2)
        return True
    except Exception as e:
        logger.warning("expose_cloud_placeholders 실패: %s", e)
        return False


def _worker_init():
    """ProcessPoolExecutor initializer — 자식 프로세스에서 placeholder 모드 설정."""
    expose_cloud_placeholders()


# 시스템/정크 basename — OS 무관 deny list (소문자 비교)
JUNK_BASENAMES: frozenset[str] = frozenset({
    # Windows 시스템/메타데이터
    "thumbs.db", "ehthumbs.db", "desktop.ini", "ntuser.dat", "ntuser.dat.log",
    "pagefile.sys", "hiberfil.sys", "swapfile.sys", "dumpstack.log.tmp",
    # macOS 메타데이터
    ".ds_store", ".localized", ".com.apple.timemachine.donotpresent",
    # Linux/cross
    ".directory", ".trash-info",
})


# Windows KNOWNFOLDERID GUID — 시스템 측 폴더만 (사용자 데이터 폴더는 보호 안 함)
_KNOWN_FOLDER_GUIDS: dict[str, str] = {
    "Windows":            "F38BF404-1D43-42F2-9305-67DE0B28FC23",
    "System":             "1AC14E77-02E7-4E5D-B744-2EB1AE5198B7",
    "SystemX86":          "D65231B0-B2F1-4857-A4CE-A8E7C6EA7D27",
    "Fonts":              "FD228CB7-AE11-4AE3-864C-16F3910AB8FE",
    "ProgramFiles":       "905E63B6-C1BF-494E-B29C-65B732D3D21A",
    "ProgramFilesX64":    "6D809377-6AF0-444B-8957-A3773F02200E",
    "ProgramFilesX86":    "7C5A40EF-A0FB-4BFC-874A-C0F2E0B9FA8E",
    "ProgramFilesCommon": "F7F1ED05-9F6D-47A2-AAAE-29D317C6F066",
    "ProgramData":        "62AB5D82-FDC1-4DC3-A9DD-070D1D495D97",
}


def _windows_known_folder_ids() -> tuple[set[str], set[str]]:
    """SHGetKnownFolderPath 로 시스템 폴더 정식 해석.

    Returns: (resolved_paths, missing_guid_names). missing은 env var fallback 결정용.
    """
    resolved: set[str] = set()
    missing: set[str] = set()
    if os.name != "nt":
        return resolved, missing
    try:
        import ctypes
        from ctypes import wintypes
        from uuid import UUID

        SHGetKnownFolderPath = ctypes.windll.shell32.SHGetKnownFolderPath
        SHGetKnownFolderPath.argtypes = [
            ctypes.c_char * 16, wintypes.DWORD,
            wintypes.HANDLE, ctypes.POINTER(wintypes.LPWSTR),
        ]
        CoTaskMemFree = ctypes.windll.ole32.CoTaskMemFree

        for name, guid_str in _KNOWN_FOLDER_GUIDS.items():
            g = UUID(guid_str).bytes_le
            ptr = wintypes.LPWSTR()
            if SHGetKnownFolderPath(g, 0, None, ctypes.byref(ptr)) == 0:
                try:
                    if ptr.value:
                        resolved.add(_normalize(ptr.value))
                    else:
                        missing.add(name)
                finally:
                    CoTaskMemFree(ptr)
            else:
                missing.add(name)
    except Exception as e:
        logger.warning("KNOWNFOLDERID 해석 실패: %s", e)
        missing.update(_KNOWN_FOLDER_GUIDS.keys())
    return resolved, missing


_GUID_TO_ENV_FALLBACK: dict[str, tuple[str, ...]] = {
    "Windows":            ("WINDIR", "SYSTEMROOT"),
    "System":             (),
    "SystemX86":          (),
    "Fonts":              (),
    "ProgramFiles":       ("PROGRAMFILES",),
    "ProgramFilesX64":    ("PROGRAMW6432",),
    "ProgramFilesX86":    ("PROGRAMFILES(X86)",),
    "ProgramFilesCommon": ("COMMONPROGRAMFILES",),
    "ProgramData":        ("PROGRAMDATA", "ALLUSERSPROFILE"),
}


def _windows_known_folders() -> set[str]:
    """Windows 시스템 영역 보호 경로.

    1차: KNOWNFOLDERID 정식 해석 (SHGetKnownFolderPath, 환경변수 변조 방어)
    2차: KNOWNFOLDERID 미해결 항목만 환경변수 fallback
    3차: 시스템 드라이브 루트 정크/업그레이드 백업 폴더 (path-based만 가능)
    """
    paths: set[str] = set()
    if os.name != "nt":
        return paths

    resolved, missing = _windows_known_folder_ids()
    paths |= resolved

    for guid_name in missing:
        for env in _GUID_TO_ENV_FALLBACK.get(guid_name, ()):
            val = os.environ.get(env)
            if val:
                paths.add(_normalize(val))
                break

    sys_drive = os.environ.get("SYSTEMDRIVE", "C:")
    for sub in ("Recovery", "$Recycle.Bin", "$RECYCLE.BIN",
                "System Volume Information", "Config.Msi",
                "Windows.old", "$WINDOWS.~BT", "$WINDOWS.~WS", "$Windows.~Q",
                "MSOCache", "PerfLogs"):
        paths.add(_normalize(os.path.join(sys_drive + os.sep, sub)))

    return paths


# ─── Reparse tag (junction/cloud 정밀 감지) ─────────────────────────────────
IO_REPARSE_TAG_MOUNT_POINT  = 0xA0000003
IO_REPARSE_TAG_SYMLINK      = 0xA000000C
IO_REPARSE_TAG_APPEXECLINK  = 0x8000001B
IO_REPARSE_TAG_STORAGE_SYNC = 0x8000001E
IO_REPARSE_TAG_CLOUD        = 0x9000001A
IO_REPARSE_TAG_ONEDRIVE     = 0x9000002B
IO_REPARSE_TAG_PROJFS       = 0x9000001C


def _is_name_surrogate(tag: int) -> bool:
    """tag가 name surrogate(다른 path 처럼 동작 → loop 위험)인지.

    IsReparseTagNameSurrogate(tag) = (tag & 0x20000000)
    junction(MOUNT_POINT), symlink 둘 다 surrogate. cloud placeholder는 non-surrogate.
    """
    return bool(tag & 0x20000000)


def _is_cloud_reparse_tag(tag: int) -> bool:
    if tag == IO_REPARSE_TAG_STORAGE_SYNC or tag == IO_REPARSE_TAG_ONEDRIVE:
        return True
    if (tag & 0xFFFF0FFF) == (IO_REPARSE_TAG_CLOUD & 0xFFFF0FFF):
        return True
    return False


def get_reparse_tag(path: str | os.PathLike) -> Optional[int]:
    """Windows 전용: 파일/디렉터리의 reparse tag 조회.

    REPARSE_POINT가 아니면 None. 비용: open + GetFileInformationByHandleEx 1회.
    junction vs symlink vs cloud-placeholder 정밀 구분이 필요할 때만 호출.
    """
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
        FILE_FLAG_BACKUP_SEMANTICS   = 0x02000000
        OPEN_EXISTING                = 3
        FileAttributeTagInfo         = 9

        class _FATInfo(ctypes.Structure):
            _fields_ = [("FileAttributes", wintypes.DWORD),
                        ("ReparseTag",     wintypes.DWORD)]

        h = kernel32.CreateFileW(
            os.fspath(path), 0, 7, None, OPEN_EXISTING,
            FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS, None,
        )
        if h == ctypes.c_void_p(-1).value or h == -1:
            return None
        try:
            info = _FATInfo()
            ok = kernel32.GetFileInformationByHandleEx(
                h, FileAttributeTagInfo, ctypes.byref(info), ctypes.sizeof(info))
            if not ok:
                return None
            if not (info.FileAttributes & _FA_REPARSE_POINT):
                return None
            return int(info.ReparseTag)
        finally:
            kernel32.CloseHandle(h)
    except Exception as e:
        logger.debug("get_reparse_tag failed for %s: %s", path, e)
        return None


# ─── Drive type (네트워크/CDROM 정책) ────────────────────────────────────────
class DriveType(Enum):
    UNKNOWN     = 0
    NO_ROOT_DIR = 1
    REMOVABLE   = 2
    FIXED       = 3
    REMOTE      = 4
    CDROM       = 5
    RAMDISK     = 6


def get_drive_type(path: str | os.PathLike) -> DriveType:
    """Windows: GetDriveTypeW. 그 외 OS: FIXED 로 간주."""
    if os.name != "nt":
        return DriveType.FIXED
    try:
        import ctypes
        p = os.fspath(path)
        if len(p) < 2 or p[1] != ":":
            root = os.path.splitdrive(os.path.abspath(p))[0] + os.sep
        else:
            root = p[:2] + os.sep
        return DriveType(ctypes.windll.kernel32.GetDriveTypeW(root))
    except Exception as e:
        logger.debug("get_drive_type failed: %s", e)
        return DriveType.UNKNOWN


def is_safe_drive(path: str | os.PathLike, *,
                  skip_remote: bool = True,
                  skip_removable: bool = False,
                  skip_cdrom_ramdisk: bool = True) -> bool:
    """주어진 경로의 드라이브가 dedup 정책상 안전한지."""
    dt = get_drive_type(path)
    if dt == DriveType.REMOTE and skip_remote:
        return False
    if dt in (DriveType.CDROM, DriveType.RAMDISK) and skip_cdrom_ramdisk:
        return False
    if dt == DriveType.REMOVABLE and skip_removable:
        return False
    return True


# ─── Owner SID (strict mode 보조 검사) ──────────────────────────────────────
_SYSTEM_OWNER_SIDS = frozenset({
    "S-1-5-18",       # NT AUTHORITY\SYSTEM
    "S-1-5-19",       # LocalService
    "S-1-5-20",       # NetworkService
    "S-1-5-32-544",   # BUILTIN\Administrators
})


def is_system_owned(path: str | os.PathLike) -> bool:
    """Windows: 파일/폴더 owner가 시스템 SID(SYSTEM/TrustedInstaller/Admins)인지.

    pywin32 우선, ctypes fallback. 실패 시 False (안전쪽).
    비용: ~50µs/파일. 대량 walk에 그대로 쓰면 비싸므로 strict_system 플래그 뒤에서만.
    """
    if os.name != "nt":
        return False
    sid_str = _owner_sid_pywin32(path) or _owner_sid_ctypes(path)
    if not sid_str:
        return False
    if sid_str in _SYSTEM_OWNER_SIDS:
        return True
    if sid_str.startswith("S-1-5-80-"):
        return True
    return False


def _owner_sid_pywin32(path: str | os.PathLike) -> Optional[str]:
    try:
        import win32security
    except ImportError:
        return None
    try:
        sd = win32security.GetFileSecurity(
            os.fspath(path), win32security.OWNER_SECURITY_INFORMATION)
        sid = sd.GetSecurityDescriptorOwner()
        return win32security.ConvertSidToStringSid(sid)
    except Exception:
        return None


def _owner_sid_ctypes(path: str | os.PathLike) -> Optional[str]:
    try:
        import ctypes
        from ctypes import wintypes

        advapi = ctypes.windll.advapi32
        SE_FILE_OBJECT = 1
        OWNER_SECURITY_INFORMATION = 0x00000001

        owner_sid = ctypes.c_void_p()
        sd = ctypes.c_void_p()
        rc = advapi.GetNamedSecurityInfoW(
            os.fspath(path), SE_FILE_OBJECT, OWNER_SECURITY_INFORMATION,
            ctypes.byref(owner_sid), None, None, None, ctypes.byref(sd),
        )
        if rc != 0 or not owner_sid:
            return None
        try:
            sid_str_ptr = wintypes.LPWSTR()
            if not advapi.ConvertSidToStringSidW(owner_sid, ctypes.byref(sid_str_ptr)):
                return None
            try:
                return sid_str_ptr.value
            finally:
                ctypes.windll.kernel32.LocalFree(sid_str_ptr)
        finally:
            ctypes.windll.kernel32.LocalFree(sd)
    except Exception:
        return None


def _cloud_user_folders() -> set[str]:
    """OneDrive / iCloudDrive / Dropbox / Google Drive 사용자 루트 — placeholder 위험 영역.

    이 폴더들 자체는 사용자 데이터지만, placeholder 파일이 섞여 있으면 hashing이
    hydrate를 트리거. iter_files에서 attribute 비트로 placeholder만 skip하는 게 우선이고
    이 set은 보조적 가지치기용.
    """
    paths: set[str] = set()
    for var in ("ONEDRIVE", "ONEDRIVECONSUMER", "ONEDRIVECOMMERCIAL",
                "ONEDRIVE_USERFOLDER"):
        val = os.environ.get(var)
        if val:
            paths.add(_normalize(val))
    home = Path.home()
    for d in ("OneDrive", "OneDrive - Personal", "iCloudDrive",
              "iCloud Drive (Archive)", "Dropbox", "Google Drive",
              "GoogleDrive"):
        candidate = home / d
        if candidate.exists():
            paths.add(_normalize(str(candidate)))
    return paths


def _is_cloud_placeholder(st) -> bool:
    """Windows: cloud placeholder 비트 검사. read 시 hydrate 트리거 → 무조건 skip.

    expose_cloud_placeholders()를 호출했어야 비트가 정상 노출됨.
    """
    if os.name != "nt":
        return False
    a = getattr(st, "st_file_attributes", 0) or 0
    if a & _FA_RECALL_ON_DATA_ACCESS:
        return True
    if a & _FA_RECALL_ON_OPEN:
        return True
    if (a & _FA_OFFLINE) and (a & _FA_REPARSE_POINT):
        return True
    return False


def _is_system_metadata_file(st, name: str) -> bool:
    """basename + (Windows에서) SYSTEM+HIDDEN 동시 비트로 시스템/정크 파일 감지."""
    if name.lower() in JUNK_BASENAMES:
        return True
    if os.name == "nt":
        a = getattr(st, "st_file_attributes", 0) or 0
        if (a & _FA_SYSTEM) and (a & _FA_HIDDEN):
            return True
    return False


def _default_protected_paths() -> set[str]:
    paths: set[str] = set()
    if sys.platform.startswith("darwin"):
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
    skip_cloud_placeholders: bool = True,
    skip_system_files: bool = True,
    skip_remote_drives: bool = True,
    skip_removable_drives: bool = False,
    skip_cdrom_ramdisk: bool = True,
    strict_system: bool = False,
) -> Iterator[FileEntry]:
    """scandir 기반 명시적 스택 walker. 파일당 stat() 1회.

    - skip_dirs: 디렉터리 basename 매칭
    - protected: 절대경로 prefix 매칭 (디렉터리째 가지치기)
    - stop_evt: 주기적 체크 → ScanCanceled
    - skip_cloud_placeholders: OneDrive/Dropbox/iCloud placeholder 자동 skip
      (read → hydrate 트리거 방지). expose_cloud_placeholders() 호출 전제.
    - skip_system_files: thumbs.db/.DS_Store + Windows SYSTEM+HIDDEN 자동 skip
    - skip_remote_drives / skip_removable_drives / skip_cdrom_ramdisk: 드라이브 타입 정책
    - strict_system: Windows에서 owner SID가 SYSTEM/TrustedInstaller/Admins면 skip.
      비용 ~50µs/파일이라 보호경로 외부에서만 사용. 옵션 (기본 False).
    - REPARSE_POINT 비트 검사: junction/symlink을 follow_symlinks=False면 무조건 skip
      (Python is_symlink()가 NTFS junction을 놓치는 버전 대비)
    """
    skip_set = {s for s in skip_dirs if s}
    inc = _norm_exts(include_exts)
    exc = _norm_exts(exclude_exts)

    counter = 0
    stack: list[str] = []
    sym_seen: set[tuple[int, int]] = set()

    for r in roots:
        rp = os.path.abspath(os.fspath(r))
        if protected and protected.is_protected(rp):
            logger.info("skipping protected root: %s", rp)
            continue
        if not is_safe_drive(rp,
                             skip_remote=skip_remote_drives,
                             skip_removable=skip_removable_drives,
                             skip_cdrom_ramdisk=skip_cdrom_ramdisk):
            logger.info("skipping unsafe drive type for root: %s (%s)",
                        rp, get_drive_type(rp).name)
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
                    attrs = getattr(st, "st_file_attributes", 0) or 0
                    if _stat.S_ISDIR(mode):
                        if skip_cloud_placeholders and _is_cloud_placeholder(st):
                            logger.debug("skip cloud-placeholder dir: %s", full)
                            continue
                        if (attrs & _FA_REPARSE_POINT) and not follow_symlinks:
                            logger.debug("skip reparse-point dir: %s", full)
                            continue
                        if follow_symlinks and (is_sym or (attrs & _FA_REPARSE_POINT)):
                            key = (st.st_dev, st.st_ino)
                            if key in sym_seen:
                                continue
                            sym_seen.add(key)
                        stack.append(full)
                        continue

                    if not _stat.S_ISREG(mode):
                        continue

                    if skip_cloud_placeholders and _is_cloud_placeholder(st):
                        logger.debug("skip cloud placeholder: %s", full)
                        continue
                    if skip_system_files and _is_system_metadata_file(st, name):
                        continue
                    if strict_system and is_system_owned(full):
                        logger.debug("skip system-owned: %s", full)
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
    skip_cloud_placeholders: bool = True
    skip_system_files: bool = True
    skip_remote_drives: bool = True
    skip_removable_drives: bool = False
    skip_cdrom_ramdisk: bool = True
    strict_system: bool = False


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
    expose_cloud_placeholders()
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
            skip_cloud_placeholders=cfg.skip_cloud_placeholders,
            skip_system_files=cfg.skip_system_files,
            skip_remote_drives=cfg.skip_remote_drives,
            skip_removable_drives=cfg.skip_removable_drives,
            skip_cdrom_ramdisk=cfg.skip_cdrom_ramdisk,
            strict_system=cfg.strict_system,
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
        pool = ProcessPoolExecutor(max_workers=cfg.workers, initializer=_worker_init)
    assert pool is not None
    max_inflight = max(1, cfg.workers * 4)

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
            try:
                jobs = ((fe, (fe.path, cfg.algo.value)) for fe in pending)
                for fe, (_, h, err) in _bounded_worker_results(
                    pool, _worker_hash_full, jobs,
                    max_inflight=max_inflight, stop_evt=stop_evt,
                ):
                    _check_cancel(stop_evt)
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
                    jobs = ((fe, (fe.path, cfg.algo.value, PREFIX_BYTES)) for fe in pending)
                    for fe, (_, ph, err) in _bounded_worker_results(
                        pool, _worker_hash_prefix, jobs,
                        max_inflight=max_inflight, stop_evt=stop_evt,
                    ):
                        _check_cancel(stop_evt)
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
                for _ph, bucket in pre_buckets.items():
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


class _BKTree:
    """Tiny BK-tree for Hamming-distance range queries over integer hashes."""

    def __init__(self):
        self._root: Optional[tuple[tuple[int, int], dict[int, Any]]] = None

    @staticmethod
    def _distance(a: tuple[int, int], b: tuple[int, int]) -> int:
        return (a[0] ^ b[0]).bit_count()

    def add(self, item: tuple[int, int]) -> None:
        if self._root is None:
            self._root = (item, {})
            return
        node = self._root
        while True:
            current, children = node
            dist = self._distance(item, current)
            child = children.get(dist)
            if child is None:
                children[dist] = (item, {})
                return
            node = child

    def query(self, item: tuple[int, int], threshold: int) -> Iterator[tuple[int, int]]:
        if self._root is None:
            return
        stack = [self._root]
        while stack:
            current, children = stack.pop()
            dist = self._distance(item, current)
            if dist <= threshold:
                yield current
            lo = dist - threshold
            hi = dist + threshold
            stack.extend(child for edge, child in children.items() if lo <= edge <= hi)


def _cluster_similar_hashes(
    hash_values: list[int],
    threshold: int,
    stop_evt: Optional[threading.Event] = None,
) -> dict[int, list[int]]:
    """Cluster perceptual hashes using BK-tree range search + union-find."""
    parent = list(range(len(hash_values)))
    size = [1] * len(hash_values)

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra == rb:
            return
        if size[ra] < size[rb]:
            ra, rb = rb, ra
        parent[rb] = ra
        size[ra] += size[rb]

    tree = _BKTree()
    for idx, hash_int in enumerate(hash_values):
        if idx % 100 == 0:
            _check_cancel(stop_evt)
        item = (hash_int, idx)
        for _, other_idx in tree.query(item, threshold):
            union(idx, other_idx)
        tree.add(item)

    clusters: dict[int, list[int]] = defaultdict(list)
    for idx in range(len(hash_values)):
        clusters[find(idx)].append(idx)
    return clusters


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

    expose_cloud_placeholders()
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
        skip_cloud_placeholders=cfg.skip_cloud_placeholders,
        skip_system_files=cfg.skip_system_files,
        skip_remote_drives=cfg.skip_remote_drives,
        skip_removable_drives=cfg.skip_removable_drives,
        skip_cdrom_ramdisk=cfg.skip_cdrom_ramdisk,
        strict_system=cfg.strict_system,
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

    hashes: list[tuple[FileEntry, object, int]] = []
    with ThreadPoolExecutor(max_workers=cfg.workers) as ex:
        for fe, h in zip(
            image_entries,
            ex.map(_phash_one, [fe.path for fe in image_entries]),
            strict=False,
        ):
            _check_cancel(stop_evt)
            if h is not None:
                hashes.append((fe, h, int(str(h), 16)))
            progress.files_hashed += 1
            if progress.files_hashed % 50 == 0:
                emit()

    # BK-tree range search avoids the previous O(n²) all-pairs cliff.
    hash_ints = [h for _, _, h in hashes]
    cluster_indices = _cluster_similar_hashes(hash_ints, threshold, stop_evt)

    out: list[DuplicateGroup] = []
    for indices in cluster_indices.values():
        if len(indices) > 1:
            representative = indices[0]
            lst = [hashes[i][0] for i in indices]
            out.append(DuplicateGroup(
                key=f"phash:{hashes[representative][1]!s}",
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
    bid = batch_id or f"batch-{int(time.time() * 1000)}"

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
                assert send2trash_fn is not None
                send2trash_fn(p)
            succeeded.append(p)
        except Exception as e:
            failed.append((p, f"{type(e).__name__}: {e}"))

    # Record only files actually trashed — undoing a never-trashed file would fail.
    if cache and not dry_run and succeeded:
        cache.record_deletions([Path(p) for p in succeeded], bid)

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
