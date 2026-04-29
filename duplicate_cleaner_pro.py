from __future__ import annotations
#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Duplicate Cleaner Pro v2 - 고성능 중복 파일 클리너 (Tkinter GUI)

v2 modernization (Phase 1+2+3):
  - xxh3 / BLAKE3 / SHA-256 (기본 xxh3, dedup용 비암호 해싱이라 ~3-10× 빠름)
  - SQLite WAL 캐시: 두 번째 스캔 거의 무료 (path,size,mtime,ino,dev,algo)
  - os.scandir 기반 walker (Path.rglob 대비 ~2× + stat 1회화)
  - 헤더 프리픽스(64KB) 단축평가로 풀 해시 회피
  - ProcessPoolExecutor 재사용
  - 하드링크/심볼릭링크 inode 정책 (자동 dedup)
  - PHash 이미지 시각적 dedup (선택)
  - 즉시 취소 반응 (ScanCanceled 예외)
  - 보호 경로 화이트리스트 + 드라이런 모드
  - Undo 큐 (SQLite)

도메인 로직은 dcp_core.py 에 분리됨 → CLI / PySide6 재사용 가능.
"""
import json
import logging
import multiprocessing
import os
import subprocess
import sys
import threading
import time
import queue
import uuid
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from dcp_core import (
    HashAlgo, HashCache, ProtectedPaths,
    ScanCanceled, ScanConfig, ScanProgress, DuplicateGroup,
    find_duplicates, find_perceptual_image_duplicates,
    delete_to_trash_batch,
    is_root_drive, has_full_disk_access_macos,
    app_data_dir, default_cache_path,
    expose_cloud_placeholders, _worker_init,
    DriveType, get_drive_type, is_safe_drive,
)

expose_cloud_placeholders()

CPU_WORKERS = max(1, (os.cpu_count() or 4) - 1)
BATCH_SIZE = 200

DEFAULT_ALGO = HashAlgo.best_available()
_AVAIL_ALGOS = {a for a in HashAlgo if HashAlgo.is_available(a)}


def get_file_logger(log_file_path: Path, level=logging.INFO):
    logger = logging.getLogger(__name__)
    if not logger.handlers:
        logger.setLevel(level)
        log_file_path.parent.mkdir(parents=True, exist_ok=True)
        fh = logging.FileHandler(log_file_path, encoding='utf-8')
        fh.setLevel(level)
        formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
        fh.setFormatter(formatter)
        logger.addHandler(fh)
    return logger


def bytes_to_human(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.2f} {unit}"
        n /= 1024
    return f"{n:.2f} PB"


def _ext_string_to_set(s: str) -> set[str]:
    if not s:
        return set()
    return {e.strip() for e in s.split(',') if e.strip()}


# ────────────────────────────── 애플리케이션 클래스 ────────────────────────────
class DuplicateCleaner(tk.Tk):
    """v2 메인 GUI. 도메인 로직은 dcp_core 에 위임하고 본 클래스는 UI 오케스트레이션만 담당."""

    def __init__(self):
        super().__init__()
        self.title("Duplicate Cleaner Pro v2")

        # ── 상태 변수
        self.target_dirs: list[str] = []
        self.status = tk.StringVar(value="폴더를 선택하세요.")
        self.progress = tk.DoubleVar(value=0.0)

        self.duplicates: dict[str, list[Path]] = {}
        self.reclaim_bytes = 0

        self.sort_column = None
        self.sort_reverse = False
        self.all_expanded = False
        self.select_toggle_state = False
        self.scanning = False

        self._performing_bulk_select = False
        self.last_scan_duration = None
        self.protocol("WM_DELETE_WINDOW", self.on_close)

        # ── 백그라운드 스캔
        self.out_q: queue.Queue | None = None
        self.stop_evt: threading.Event | None = None
        self.scan_thread: threading.Thread | None = None
        self.last_progress: ScanProgress | None = None
        self.last_full_drive_scan: bool = False

        # ── 설정 변수
        self.auto_scan = tk.BooleanVar(value=False)
        self.hash_algo = tk.StringVar(value=DEFAULT_ALGO.value)
        self.core_count = tk.IntVar(value=CPU_WORKERS)
        self.batch_size = tk.IntVar(value=BATCH_SIZE)
        self.use_prefix_hash = tk.BooleanVar(value=True)
        self.dry_run = tk.BooleanVar(value=False)
        self.perceptual_images = tk.BooleanVar(value=False)
        self.perceptual_threshold = tk.IntVar(value=5)
        self.skip_remote_drives = tk.BooleanVar(value=True)
        self.skip_removable_drives = tk.BooleanVar(value=False)
        self.strict_system = tk.BooleanVar(value=False)

        default_skip = ("$RECYCLE.BIN;System Volume Information"
                        if os.name == 'nt'
                        else ".Trashes;.Spotlight-V100;.fseventsd;System;.DS_Store")
        self.skip_dirs = tk.StringVar(value=default_skip)

        self.min_file_size_mb = tk.IntVar(value=0)
        self.max_file_size_mb = tk.IntVar(value=0)
        self.include_extensions = tk.StringVar(value="")
        self.exclude_extensions = tk.StringVar(value="")

        self.auto_sort_after_scan = tk.BooleanVar(value=False)
        self.auto_sort_column = tk.StringVar(value="name")
        self.auto_sort_direction = tk.BooleanVar(value=False)

        self.max_files_per_group_display = tk.IntVar(value=0)

        self.enable_logging = tk.BooleanVar(value=False)
        self.log_level = tk.StringVar(value="INFO")

        self.theme = tk.StringVar(value="system")

        # ── v2 런타임
        self.cache: HashCache | None = None
        self.pool: ProcessPoolExecutor | None = None
        self.protected: ProtectedPaths = ProtectedPaths()

        self._load_settings_from_file()
        self._build_widgets()
        self._apply_theme()
        self._check_first_run_and_show_guide()
        self._set_min_size()
        self.center_window()
        self.after(0, self._resize_dir_listbox_and_window)

    def _apply_theme(self):
        """sv-ttk 테마 적용. system 모드면 OS 다크모드 자동 감지.

        sv-ttk 알려진 버그: 런타임 전환 시 Treeview 있는 창이 가로로 늘어남.
        우회: 현재 geometry 저장 → 테마 적용 → 복원.
        """
        mode = self.theme.get()
        try:
            import sv_ttk
        except ImportError:
            logging.getLogger(__name__).info("sv-ttk 미설치 — 기본 ttk 테마 사용")
            return
        try:
            if mode == "system":
                try:
                    import darkdetect
                    sv_ttk.set_theme("dark" if darkdetect.isDark() else "light")
                except ImportError:
                    sv_ttk.set_theme("light")
            elif mode in ("light", "dark"):
                sv_ttk.set_theme(mode)
            else:
                sv_ttk.set_theme("light")
        except Exception as e:
            logging.getLogger(__name__).warning("sv-ttk 적용 실패: %s", e)
            return

        # 알려진 가로-stretch 버그 우회: 현재 크기 명시 재설정
        try:
            self.update_idletasks()
            w, h = self.winfo_width(), self.winfo_height()
            if w > 100 and h > 100:
                self.geometry(f"{w}x{h}")
        except Exception:
            pass

    # ── v2 런타임 관리
    def _ensure_runtime(self):
        """캐시 + 프로세스 풀 lazy 초기화."""
        if self.cache is None:
            try:
                self.cache = HashCache(default_cache_path())
            except Exception as e:
                logging.getLogger(__name__).warning("캐시 초기화 실패, 캐시 없이 진행: %s", e)
                self.cache = None
        if self.pool is None:
            try:
                self.pool = ProcessPoolExecutor(
                    max_workers=max(1, self.core_count.get()),
                    initializer=_worker_init,
                )
            except Exception:
                self.pool = ProcessPoolExecutor(
                    max_workers=CPU_WORKERS, initializer=_worker_init,
                )

    def _restart_pool(self):
        """워커 수 변경 시 풀 재생성."""
        if self.pool is not None:
            try:
                self.pool.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass
            self.pool = None

    def _shutdown_runtime(self):
        if self.pool is not None:
            try:
                self.pool.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass
            self.pool = None
        if self.cache is not None:
            self.cache.close()
            self.cache = None

    # ── UI 레이아웃
    def _build_widgets(self):
        ## 상단 컨트롤
        top = ttk.Frame(self); top.pack(fill='x', padx=10, pady=10)
        ttk.Label(top, text="대상 폴더:").pack(side='left')
        self.dir_listbox = tk.Listbox(top, height=2, width=55, selectmode='extended')
        self.dir_listbox.pack(side='left', padx=5)
        ttk.Button(top, text="폴더 추가", command=self.add_folder).pack(side='left', padx=(0, 5))
        ttk.Button(top, text="선택 삭제", command=self.remove_selected_folder).pack(side='left')
        self._resize_dir_listbox_and_window()
        self.btn_scan = ttk.Button(top, text="스캔", command=self.start_scan)
        self.btn_drive = ttk.Button(top, text="전체 드라이브 스캔", command=self.confirm_full_scan)
        self.btn_scan.pack(side='left', padx=5)
        self.btn_drive.pack(side='left', padx=(0, 5))
        self.btn_cancel = ttk.Button(top, text="취소", command=self.cancel_scan)
        self.btn_cancel.pack(side='left', padx=(0, 16))

        ## 상태 + 진행률
        ttk.Label(self, textvariable=self.status).pack(anchor='w', padx=12, pady=(0, 4))
        ttk.Progressbar(self, variable=self.progress, maximum=1.0,
                        mode="determinate").pack(fill='x', padx=(10, 27), pady=(0, 8))

        ## 메뉴바
        menubar = tk.Menu(self); self.config(menu=menubar)
        menubar.add_command(label=" 고급 설정", command=self.open_settings)
        menubar.add_command(label=" 최근 삭제", command=self._show_undo_dialog)

        ## 트리뷰
        cols = ("path", "size")
        self.tree = ttk.Treeview(self, columns=cols, show='tree headings', selectmode='extended')
        self.tree.heading("#0", text="대표 파일명 (정렬 가능)",
                          command=lambda: self._on_header("#0"))
        self.tree.heading("path", text="File Path")
        self.tree.heading("size", text="Size (MB) (정렬 가능)",
                          command=lambda: self._on_header("size"))
        self.tree.column("#0", width=300); self.tree.column("path", width=200)
        self.tree.column("size", width=100, anchor='e')
        self.tree.bind("<Double-1>", self._open_file)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_selection_changed)

        ysb = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=ysb.set)
        ysb.pack(side='right', fill='y'); self.tree.pack(expand=True, fill='both', padx=10)

        ## 하단 버튼
        bottom = ttk.Frame(self); bottom.pack(fill='x', pady=10)
        self.select_toggle_btn = ttk.Button(
            bottom, text="첫 파일 제외 선택", command=self.toggle_select)
        self.select_toggle_btn.pack(side='left', padx=10)
        self.toggle_btn = ttk.Button(bottom, text="모두 펼치기",
                                     command=self.toggle_expand_all)
        self.toggle_btn.pack(side='left', padx=(0, 10))
        ttk.Button(bottom, text="초기화",
                   command=self.reset_application_state).pack(side='left', padx=(0, 10))
        self.btn_delete_selected = ttk.Button(bottom, text="선택 파일 휴지통 이동",
                                              command=self.delete_selected)
        self.btn_delete_selected.pack(side='right', padx=10)
        ttk.Button(bottom, text="폴더에서 보기",
                   command=self._open_selected_in_folder).pack(side='right')

    # ── 버튼 잠금/해제
    def _disable_scan_buttons(self):
        self.btn_scan.configure(state="disabled")
        self.btn_drive.configure(state="disabled")
        self.btn_cancel.configure(state="normal")
        self.select_toggle_btn.configure(state="disabled")
        self.btn_delete_selected.configure(state="disabled")

    def _enable_scan_buttons(self):
        self.btn_scan.configure(state="normal")
        self.btn_drive.configure(state="normal")
        self.btn_cancel.configure(state="disabled")
        self.select_toggle_btn.configure(state="normal")
        self.btn_delete_selected.configure(state="normal")

    def _resize_dir_listbox_and_window(self):
        min_lines = 1
        max_lines = 5
        count = max(min_lines, min(max_lines, len(self.target_dirs)))
        self.dir_listbox.config(height=count)
        self.update_idletasks()
        listbox_y = self.dir_listbox.winfo_rooty() - self.winfo_rooty()
        listbox_h = self.dir_listbox.winfo_height()
        win_width = self.winfo_width()
        win_height = self.winfo_height()
        extra_height = 390
        desired_bottom = listbox_y + listbox_h + extra_height
        min_h = 480
        max_h = 1000
        new_height = max(min_h, min(desired_bottom, max_h))
        self.geometry(f"{win_width}x{int(new_height)}")

    def _set_min_size(self):
        self.update_idletasks()
        w = self.winfo_reqwidth()
        h = self.winfo_reqheight()
        self.minsize(w, h)
        self.geometry(f"{w}x{h}")

    def center_window(self):
        self.update_idletasks()
        width = self.winfo_width()
        height = self.winfo_height()
        x_offset = (self.winfo_screenwidth() // 2) - (width // 2)
        y_offset = (self.winfo_screenheight() // 2) - (height // 2)
        self.geometry(f'{width}x{height}+{x_offset}+{y_offset}')

    # ── 폴더 추가
    def add_folder(self):
        d = filedialog.askdirectory(mustexist=True)
        if d and d not in self.target_dirs:
            self.target_dirs.append(d)
            self.dir_listbox.insert('end', d)
            self._resize_dir_listbox_and_window()

    def remove_selected_folder(self):
        selection = list(self.dir_listbox.curselection())
        selection.reverse()
        for idx in selection:
            del self.target_dirs[idx]
            self.dir_listbox.delete(idx)
        self._resize_dir_listbox_and_window()

    # ── 일반 스캔
    def start_scan(self):
        if self.scanning:
            messagebox.showinfo("알림", "이미 스캔이 진행 중입니다.")
            return
        if not self.target_dirs:
            self.add_folder()
            if not self.target_dirs:
                return
        folders = [Path(p) for p in self.target_dirs if Path(p).is_dir()]
        if not folders:
            messagebox.showerror("오류", "유효한 폴더를 선택하세요.")
            return
        for folder in folders:
            if is_root_drive(folder):
                messagebox.showwarning(
                    "경고",
                    f"루트 드라이브({folder}) 전체를 스캔하려면 우측 '전체 드라이브 스캔' 버튼을 사용하세요.\n"
                    "일반 스캔에서는 차단됩니다."
                )
                return
        self._kickoff_scan(folders, full_drive=False)

    # ── 전체 드라이브 스캔 (Phase 3 부활)
    def confirm_full_scan(self):
        if self.scanning:
            messagebox.showinfo("알림", "현재 스캔이 진행 중입니다.")
            return
        root = Path("C:\\") if os.name == 'nt' else Path("/")
        proceed, force_dry_run = self._show_full_drive_safety_dialog(root)
        if not proceed:
            return
        if force_dry_run:
            self.dry_run.set(True)
        self._kickoff_scan([root], full_drive=True)

    def _show_full_drive_safety_dialog(self, root: Path) -> tuple[bool, bool]:
        """반환: (진행 여부, 드라이런 강제 여부)."""
        win = tk.Toplevel(self); win.title("⚠ 전체 드라이브 스캔 안전 확인")
        win.transient(self); win.grab_set()

        result = {"proceed": False, "force_dry_run": False}

        # macOS Full Disk Access 사전 검사
        fda_msg = ""
        if sys.platform.startswith("darwin"):
            fda = has_full_disk_access_macos()
            if fda is False:
                fda_msg = ("\n\n⚠ macOS Full Disk Access 권한이 없습니다.\n"
                           "시스템 설정 > 개인정보 및 보안 > 전체 디스크 접근 권한에서\n"
                           "Python 또는 본 앱을 추가해 주세요. 권한이 없으면 일부 폴더가 스킵됩니다.")
            elif fda is True:
                fda_msg = "\n\n✓ macOS Full Disk Access 권한 확인됨."

        protected_preview = sorted(self.protected.paths)[:10]
        protected_text = "\n".join(f"  • {p}" for p in protected_preview)
        more = len(self.protected.paths) - len(protected_preview)
        if more > 0:
            protected_text += f"\n  • ...외 {more}개"

        msg = (
            f"전체 드라이브 ({root}) 스캔을 시작합니다.\n\n"
            "다음 시스템·민감 폴더는 자동으로 스킵됩니다 (보호 경로):\n"
            f"{protected_text}\n\n"
            "권장 안전 모드:\n"
            "  ☑ 드라이런(시뮬레이션): 첫 실행은 실제 삭제 없이 결과만 확인\n"
            "  ☑ 휴지통으로만 이동 (영구 삭제 금지)\n"
            f"{fda_msg}\n\n"
            "진행하시겠습니까?"
        )
        ttk.Label(win, text=msg, justify='left', wraplength=560).pack(padx=20, pady=15, anchor='w')

        force_dry_run_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(win, text="첫 스캔은 드라이런(시뮬레이션) 모드로 실행 (권장)",
                        variable=force_dry_run_var).pack(anchor='w', padx=20, pady=(0, 5))

        understood_var = tk.BooleanVar(value=False)
        cb = ttk.Checkbutton(win, text="내용을 읽었으며 위험을 이해합니다.", variable=understood_var)
        cb.pack(anchor='w', padx=20, pady=(0, 10))

        btns = ttk.Frame(win); btns.pack(side='bottom', fill='x', padx=20, pady=(0, 15))

        def on_ok():
            if not understood_var.get():
                messagebox.showwarning("확인 필요", "체크박스를 확인해 주세요.", parent=win)
                return
            result["proceed"] = True
            result["force_dry_run"] = force_dry_run_var.get()
            win.destroy()

        def on_cancel():
            win.destroy()

        ttk.Button(btns, text="취소", command=on_cancel).pack(side='right', padx=5)
        ttk.Button(btns, text="진행", command=on_ok).pack(side='right')

        win.update_idletasks()
        w, h = win.winfo_width(), win.winfo_height()
        x = (win.winfo_screenwidth() // 2) - (w // 2)
        y = (win.winfo_screenheight() // 2) - (h // 2)
        win.geometry(f"{w}x{h}+{x}+{y}")
        win.wait_window()
        return result["proceed"], result["force_dry_run"]

    # ── 스캔 킥오프 (단일 진입점)
    def _kickoff_scan(self, roots: list[Path], *, full_drive: bool):
        self._ensure_runtime()
        self.scan_start = time.perf_counter()
        self._reset_state()
        self._disable_scan_buttons()
        self.scanning = True
        self.last_full_drive_scan = full_drive
        self.stop_evt = threading.Event()
        self.out_q = queue.Queue()

        cfg = self._build_scan_config(full_drive=full_drive)

        thread = threading.Thread(
            target=self._scan_worker,
            args=(roots, cfg),
            daemon=True,
            name="dcp-scan",
        )
        self.scan_thread = thread
        thread.start()
        self.after(120, self._poll_out)

    def _build_scan_config(self, *, full_drive: bool) -> ScanConfig:
        skip = {s for s in self.skip_dirs.get().split(';') if s} if self.skip_dirs.get() else set()
        min_b = self.min_file_size_mb.get() * 1024 * 1024
        max_b = self.max_file_size_mb.get() * 1024 * 1024 if self.max_file_size_mb.get() > 0 else 0
        try:
            algo = HashAlgo(self.hash_algo.get())
            if algo not in _AVAIL_ALGOS:
                algo = DEFAULT_ALGO
        except ValueError:
            algo = DEFAULT_ALGO
        return ScanConfig(
            skip_dirs=skip,
            min_size=min_b,
            max_size=max_b,
            include_exts=_ext_string_to_set(self.include_extensions.get()),
            exclude_exts=_ext_string_to_set(self.exclude_extensions.get()),
            algo=algo,
            workers=max(1, self.core_count.get()),
            use_prefix=self.use_prefix_hash.get(),
            follow_symlinks=False,
            protected=self.protected if full_drive else None,
            cache=self.cache,
            skip_remote_drives=self.skip_remote_drives.get(),
            skip_removable_drives=self.skip_removable_drives.get(),
            strict_system=self.strict_system.get(),
        )

    def _scan_worker(self, roots: list[Path], cfg: ScanConfig):
        """백그라운드 스레드. find_duplicates 실행 + 진행률 큐 송출."""
        out_q = self.out_q
        stop_evt = self.stop_evt
        try:
            def progress_cb(p: ScanProgress):
                if out_q is not None:
                    out_q.put(("prog", p))

            groups = find_duplicates(
                roots, cfg,
                pool=self.pool,
                progress_cb=progress_cb,
                stop_evt=stop_evt,
            )

            if self.perceptual_images.get():
                if out_q is not None:
                    out_q.put(("status", "PHash 이미지 시각적 dedup 진행 중..."))
                try:
                    phash_groups = find_perceptual_image_duplicates(
                        roots, cfg,
                        threshold=self.perceptual_threshold.get(),
                        progress_cb=progress_cb,
                        stop_evt=stop_evt,
                    )
                    groups = groups + phash_groups
                except RuntimeError as e:
                    if out_q is not None:
                        out_q.put(("warn", str(e)))
                except ScanCanceled:
                    raise

            if out_q is not None:
                out_q.put(("done", groups))
        except ScanCanceled:
            if out_q is not None:
                out_q.put(("canceled", None))
        except Exception as e:
            logging.getLogger(__name__).exception("scan worker error")
            if out_q is not None:
                out_q.put(("error", e))

    # ── 취소
    def cancel_scan(self):
        if self.stop_evt and not self.stop_evt.is_set():
            self.stop_evt.set()
            self.status.set("스캔 취소 중...")
            self.btn_cancel.configure(state="disabled")

    # ── 큐 폴링
    def _poll_out(self):
        if self.out_q is None:
            return
        try:
            while True:
                msg, payload = self.out_q.get_nowait()
                if msg == "prog":
                    self._handle_progress(payload)
                elif msg == "status":
                    self.status.set(payload)
                elif msg == "warn":
                    logging.getLogger(__name__).warning(payload)
                    self.status.set(f"경고: {payload}")
                elif msg == "done":
                    self._handle_done(payload)
                    return
                elif msg == "canceled":
                    self._handle_canceled()
                    return
                elif msg == "error":
                    self._handle_error(payload)
                    return
        except queue.Empty:
            pass
        if self.scanning:
            self.after(120, self._poll_out)

    def _handle_progress(self, p: ScanProgress):
        self.last_progress = p
        if p.phase == "walk":
            self.status.set(f"파일 탐색 중... {p.files_walked:,}개 발견")
            self.progress.set(0.05)
        elif p.phase == "prehash":
            self.status.set(f"프리픽스 해시 중... ({p.files_hashed:,}/{p.files_to_hash:,})")
            denom = max(p.files_to_hash, 1)
            self.progress.set(0.1 + 0.4 * (p.files_hashed / denom))
        elif p.phase == "hash":
            denom = max(p.files_to_hash, 1)
            self.status.set(
                f"풀 해시 중... ({p.files_hashed:,}/{p.files_to_hash:,}) "
                f"· {bytes_to_human(p.bytes_hashed)} / {bytes_to_human(p.bytes_to_hash)}"
            )
            self.progress.set(0.1 + 0.85 * (p.files_hashed / denom))
        elif p.phase == "phash":
            denom = max(p.files_to_hash, 1)
            self.status.set(f"이미지 PHash... ({p.files_hashed:,}/{p.files_to_hash:,})")
            self.progress.set(0.95 + 0.04 * (p.files_hashed / denom))
        elif p.phase == "canceled":
            self.status.set("스캔 취소됨")

    def _handle_done(self, groups: list[DuplicateGroup]):
        elapsed = time.perf_counter() - self.scan_start
        self.last_scan_duration = elapsed
        self.duplicates = {g.key: [Path(p) for p in g.paths] for g in groups}
        self.reclaim_bytes = sum(g.reclaimable for g in groups)

        self._populate_tree_full()

        if self.auto_sort_after_scan.get() and self.duplicates:
            sort_key_map = {"대표 파일명": "name", "크기": "size", "name": "name", "size": "size"}
            sort_key = sort_key_map.get(self.auto_sort_column.get(), "name")
            sort_rev = self.auto_sort_direction.get()
            self._sort_groups(sort_key, sort_rev)
            self._update_heads()

        gb = self.reclaim_bytes / (1024**3)
        dup_cnt = len(self.duplicates)
        algo_label = self.hash_algo.get()
        cache_note = " (캐시 활용)" if self.cache else ""
        dry_note = " · 드라이런 모드 ON (실제 삭제 안 함)" if self.dry_run.get() else ""
        self.status.set(
            f"스캔 완료({elapsed:,.1f}s, {algo_label}{cache_note}) · "
            f"중복 세트 {dup_cnt}개 · 확보 가능 ≈ {gb:,.2f} GB{dry_note}"
        )
        self.progress.set(1.0)
        self.scanning = False
        self._enable_scan_buttons()
        self._on_tree_selection_changed()

        logger = logging.getLogger(__name__)
        if self.enable_logging.get():
            logger.info(
                "Scan completed. Found %d sets. Reclaimable: %.2f GB. Duration: %.1fs. Algo: %s",
                dup_cnt, gb, elapsed, algo_label,
            )

    def _handle_canceled(self):
        self.scanning = False
        self.status.set("스캔이 취소되었습니다.")
        self.progress.set(0.0)
        self._enable_scan_buttons()

    def _handle_error(self, e: Exception):
        self.scanning = False
        self.status.set(f"스캔 오류: {e}")
        self.progress.set(0.0)
        self._enable_scan_buttons()
        messagebox.showerror("스캔 오류", f"{type(e).__name__}: {e}")

    # ── 결과 트리뷰 채우기 (단일 호출, flicker 없음)
    def _populate_tree_full(self):
        self.tree.delete(*self.tree.get_children())
        display_limit = self.max_files_per_group_display.get()
        for h, flist in self.duplicates.items():
            if not flist:
                continue
            head = flist[0]
            try:
                size_b = head.stat().st_size
            except OSError:
                size_b = 0
            sz_mb = size_b / (1024 * 1024)
            label = head.name
            if h.startswith("phash:"):
                label = f"[유사 이미지] {label}"
            gid = self.tree.insert('', 'end', text=label, open=self.all_expanded)
            files_to_show = flist if display_limit <= 0 else flist[:display_limit]
            for fp in files_to_show:
                self.tree.insert(gid, 'end', values=(str(fp), f"{sz_mb:,.2f}"))
            if display_limit > 0 and len(flist) > display_limit:
                self.tree.insert(
                    gid, 'end',
                    values=(f"... 외 {len(flist) - display_limit}개 (설정에서 표시 한도 조정)", ""),
                )

    # ── 토글 선택
    def toggle_select(self):
        if not self.select_toggle_state:
            self._performing_bulk_select = True
            try:
                to_select = []
                for g in self.tree.get_children(''):
                    children = self.tree.get_children(g)
                    actual = [c for c in children if self.tree.set(c, "path")]
                    if len(actual) > 1:
                        to_select.extend(actual[1:])
                if to_select:
                    self.tree.selection_set(to_select)
                else:
                    self.tree.selection_remove(self.tree.selection())
            finally:
                self._performing_bulk_select = False
            self.select_toggle_state = True
            self.select_toggle_btn.config(text="전체 선택 해제")
            count = len(self.tree.selection())
            self._on_tree_selection_changed(calculate_size_override=False)
            messagebox.showinfo("선택 완료", f"{count}개 파일이 선택되었습니다.")
        else:
            self.tree.selection_remove(self.tree.selection())
            self.select_toggle_state = False
            self.select_toggle_btn.config(text="첫 파일 제외 선택")
            messagebox.showinfo("선택 해제", "모든 선택이 해제되었습니다.")
            self._on_tree_selection_changed(calculate_size_override=True)

    # ── 상태 초기화
    def _reset_state(self):
        self.tree.delete(*self.tree.get_children())
        self.duplicates.clear(); self.reclaim_bytes = 0
        self.status.set("스캔 중… 잠시만 기다려 주세요."); self.progress.set(0)
        self.last_scan_duration = None
        self.last_progress = None
        self.select_toggle_state = False
        self.select_toggle_btn.config(text="첫 파일 제외 선택")
        self._enable_scan_buttons()

    def reset_application_state(self):
        if self.scanning:
            if messagebox.askyesno("초기화 확인", "스캔이 진행 중입니다. 취소하고 모든 상태를 초기화하시겠습니까?"):
                self.cancel_scan()
            else:
                return
        self.tree.delete(*self.tree.get_children())
        self.duplicates.clear()
        self.reclaim_bytes = 0
        self.last_scan_duration = None
        self.target_dirs.clear()
        self.dir_listbox.delete(0, 'end')
        self._resize_dir_listbox_and_window()
        self.status.set("폴더를 선택하세요.")
        self.progress.set(0.0)
        self._reset_sorting_state()
        self._reset_expansion_state()
        self._reset_selection_toggle_state()
        self._enable_scan_buttons()

    # ── 설정 창
    def open_settings(self):
        win = tk.Toplevel(self); win.title("고급 설정")

        notebook = ttk.Notebook(win)
        notebook.pack(expand=True, fill='both', padx=10, pady=10)

        # ── 일반 탭
        tab_general = ttk.Frame(notebook); notebook.add(tab_general, text="일반")
        tab_general.columnconfigure(1, weight=1)

        ttk.Checkbutton(tab_general, text="폴더 선택 후 자동 스캔",
                        variable=self.auto_scan).grid(
            row=0, column=0, columnspan=2, sticky='w', pady=5, padx=5)

        # 해시 알고리즘
        lf_hash = ttk.LabelFrame(tab_general, text="해시 알고리즘 (dedup용 — 비암호로 충분)")
        lf_hash.grid(row=1, column=0, columnspan=2, pady=5, padx=5, sticky='ew')
        for algo, label, hint in [
            (HashAlgo.XXH3_128, "xxh3 (권장, 가장 빠름)",
             "M-series Mac에서 ~20× 빠름. dedup엔 비암호 해시로 충분."),
            (HashAlgo.BLAKE3,   "BLAKE3 (cryptographic, 빠름)", ""),
            (HashAlgo.SHA256,   "SHA-256 (cryptographic, 표준)", ""),
        ]:
            rb = ttk.Radiobutton(lf_hash, text=label, variable=self.hash_algo, value=algo.value)
            rb.pack(anchor='w', padx=5, pady=2)
            if algo not in _AVAIL_ALGOS:
                rb.configure(state='disabled')
                ttk.Label(lf_hash, text=f"  └ 미설치 (pip install {algo.value.split('_')[0]})",
                          foreground="gray", font=("Segoe UI", 8)).pack(anchor='w', padx=25, pady=(0, 2))
            elif hint:
                ttk.Label(lf_hash, text=f"  └ {hint}",
                          foreground="gray", font=("Segoe UI", 8)).pack(anchor='w', padx=25, pady=(0, 2))

        ttk.Checkbutton(tab_general, text="헤더 프리픽스(64KB) 단축평가 (큰 파일 많을 때 빠름)",
                        variable=self.use_prefix_hash).grid(
            row=2, column=0, columnspan=2, sticky='w', pady=5, padx=5)

        ttk.Label(tab_general, text="멀티프로세스 코어 수:").grid(
            row=3, column=0, sticky='w', pady=5, padx=5)
        ttk.Spinbox(tab_general, from_=1, to=os.cpu_count() or 1,
                    textvariable=self.core_count, width=7).grid(
            row=3, column=1, sticky='e', pady=5, padx=5)

        ttk.Label(tab_general, text="스캔 중 트리뷰 배치 크기:").grid(
            row=4, column=0, sticky='w', pady=5, padx=5)
        ttk.Combobox(tab_general, values=(50, 100, 200, 500, 1000),
                     textvariable=self.batch_size, state='readonly', width=7).grid(
            row=4, column=1, sticky='e', pady=5, padx=5)

        # 자동 정렬
        lf_autosort = ttk.LabelFrame(tab_general, text="스캔 후 자동 정렬")
        lf_autosort.grid(row=5, column=0, columnspan=2, pady=5, padx=5, sticky='ew')
        ttk.Checkbutton(lf_autosort, text="활성화", variable=self.auto_sort_after_scan).grid(
            row=0, column=0, columnspan=2, sticky='w', padx=5, pady=2)
        f1 = ttk.Frame(lf_autosort); f1.grid(row=1, column=0, columnspan=2, sticky='ew', padx=5)
        ttk.Label(f1, text="기준:").pack(side='left', pady=2)
        ttk.Combobox(f1, values=("대표 파일명", "크기"),
                     textvariable=self.auto_sort_column, state='readonly', width=12).pack(side='left', padx=5, pady=2)
        f2 = ttk.Frame(lf_autosort); f2.grid(row=2, column=0, columnspan=2, sticky='ew', padx=5)
        ttk.Label(f2, text="방향:").pack(side='left', pady=2)
        ttk.Radiobutton(f2, text="오름차순", variable=self.auto_sort_direction, value=False).pack(side='left', padx=(5, 0), pady=2)
        ttk.Radiobutton(f2, text="내림차순", variable=self.auto_sort_direction, value=True).pack(side='left', padx=5, pady=2)

        lf_theme = ttk.LabelFrame(tab_general, text="테마")
        lf_theme.grid(row=6, column=0, columnspan=2, pady=5, padx=5, sticky='ew')
        f_theme = ttk.Frame(lf_theme); f_theme.pack(fill='x', padx=5, pady=4)
        ttk.Label(f_theme, text="모드:").pack(side='left')
        ttk.Combobox(f_theme, values=("system", "light", "dark"),
                     textvariable=self.theme, state='readonly', width=10).pack(side='left', padx=5)
        try:
            import sv_ttk  # noqa: F401
            avail = "✓ sv-ttk 사용 가능"
        except ImportError:
            avail = "✗ sv-ttk 미설치 (pip install sv-ttk)"
        ttk.Label(lf_theme, text=avail + " · '적용' 클릭 후 반영",
                  foreground="gray").pack(anchor='w', padx=5, pady=(0, 4))

        # ── 필터링 탭
        tab_filter = ttk.Frame(notebook); notebook.add(tab_filter, text="필터링")
        ttk.Label(tab_filter, text="최소 파일 크기 (MB, 0=제한없음):").grid(row=0, column=0, sticky='w', pady=5, padx=5)
        ttk.Spinbox(tab_filter, from_=0, to=1024 * 10, increment=1, textvariable=self.min_file_size_mb, width=10).grid(row=0, column=1, sticky='e', pady=5, padx=5)
        ttk.Label(tab_filter, text="최대 파일 크기 (MB, 0=제한없음):").grid(row=1, column=0, sticky='w', pady=5, padx=5)
        ttk.Spinbox(tab_filter, from_=0, to=1024 * 100, increment=10, textvariable=self.max_file_size_mb, width=10).grid(row=1, column=1, sticky='e', pady=5, padx=5)
        ttk.Label(tab_filter, text="포함할 확장자 (예: jpg,png):").grid(row=2, column=0, sticky='w', pady=5, padx=5)
        ttk.Entry(tab_filter, textvariable=self.include_extensions, width=25).grid(row=2, column=1, sticky='ew', pady=5, padx=5)
        ttk.Label(tab_filter, text="제외할 확장자 (예: log,tmp):").grid(row=3, column=0, sticky='w', pady=5, padx=5)
        ttk.Entry(tab_filter, textvariable=self.exclude_extensions, width=25).grid(row=3, column=1, sticky='ew', pady=5, padx=5)
        ttk.Label(tab_filter, text="제외 폴더 목록 (; 구분):").grid(row=4, column=0, columnspan=2, sticky='w', pady=(10, 2), padx=5)
        self.txt_skip_dirs = tk.Text(tab_filter, width=38, height=4)
        self.txt_skip_dirs.insert('1.0', self.skip_dirs.get())
        self.txt_skip_dirs.grid(row=5, column=0, columnspan=2, pady=2, padx=5, sticky='ew')
        tab_filter.columnconfigure(1, weight=1)

        # ── 안전 탭 (Phase 3)
        tab_safety = ttk.Frame(notebook); notebook.add(tab_safety, text="안전")
        ttk.Checkbutton(
            tab_safety,
            text="드라이런 모드 (시뮬레이션 — 실제로 휴지통 이동하지 않음)",
            variable=self.dry_run,
        ).grid(row=0, column=0, columnspan=2, sticky='w', padx=5, pady=8)
        ttk.Label(
            tab_safety,
            text="보호 경로(자동 스킵):",
            foreground="gray",
        ).grid(row=1, column=0, columnspan=2, sticky='w', padx=5, pady=(10, 2))
        prot_text = tk.Text(tab_safety, width=60, height=10, wrap='word')
        prot_text.insert('1.0', "\n".join(sorted(self.protected.paths)))
        prot_text.configure(state='disabled')
        prot_text.grid(row=2, column=0, columnspan=2, padx=5, pady=2, sticky='ew')
        ttk.Label(
            tab_safety,
            text=("전체 드라이브 스캔 시 자동 적용됩니다.\n"
                  "macOS Mail/Messages, /System, Windows %WINDIR%, Linux /proc·/sys 등."),
            foreground="gray",
        ).grid(row=3, column=0, columnspan=2, sticky='w', padx=5, pady=(2, 8))

        ttk.Separator(tab_safety, orient='horizontal').grid(
            row=4, column=0, columnspan=2, sticky='ew', padx=5, pady=8)
        lf_drive = ttk.LabelFrame(tab_safety, text="드라이브 타입 정책 (Windows)")
        lf_drive.grid(row=5, column=0, columnspan=2, sticky='ew', padx=5, pady=4)
        ttk.Checkbutton(lf_drive, text="네트워크 드라이브(SMB/UNC) 자동 스킵 (권장)",
                        variable=self.skip_remote_drives).pack(anchor='w', padx=5, pady=2)
        ttk.Checkbutton(lf_drive, text="이동식 드라이브(USB/SD) 자동 스킵",
                        variable=self.skip_removable_drives).pack(anchor='w', padx=5, pady=2)
        ttk.Label(lf_drive,
                  text="CD-ROM·RAM 디스크는 항상 자동 스킵됩니다.",
                  foreground="gray").pack(anchor='w', padx=5, pady=(0, 4))

        lf_strict = ttk.LabelFrame(tab_safety, text="엄격 모드 (옵션, Windows에서만 의미)")
        lf_strict.grid(row=6, column=0, columnspan=2, sticky='ew', padx=5, pady=4)
        ttk.Checkbutton(
            lf_strict,
            text="시스템 owner SID(SYSTEM/TrustedInstaller/Admins) 파일 자동 스킵",
            variable=self.strict_system,
        ).pack(anchor='w', padx=5, pady=2)
        ttk.Label(
            lf_strict,
            text=("보호 경로 외부에 있는 시스템 소유 파일까지 잡습니다.\n"
                  "비용: 파일당 ~50µs (대량 스캔 시 수십 초 추가)."),
            foreground="gray",
        ).pack(anchor='w', padx=5, pady=(0, 4))

        tab_safety.columnconfigure(1, weight=1)

        # ── 시각적 dedup 탭
        tab_perceptual = ttk.Frame(notebook); notebook.add(tab_perceptual, text="시각적 dedup")
        ttk.Checkbutton(
            tab_perceptual,
            text="이미지 PHash 시각적 dedup 활성화 (재압축/리사이즈된 사진 검출)",
            variable=self.perceptual_images,
        ).grid(row=0, column=0, columnspan=2, sticky='w', padx=5, pady=8)
        ttk.Label(tab_perceptual, text="유사도 임계값 (해밍 거리, 작을수록 엄격):").grid(
            row=1, column=0, sticky='w', padx=5, pady=5)
        ttk.Spinbox(tab_perceptual, from_=0, to=20, textvariable=self.perceptual_threshold, width=7).grid(
            row=1, column=1, sticky='e', padx=5, pady=5)
        ttk.Label(
            tab_perceptual,
            text="요구: pip install imagehash Pillow\n현재 상태: " +
                 ("✓ 사용 가능" if _imagehash_available() else "✗ 미설치"),
            foreground="gray",
        ).grid(row=2, column=0, columnspan=2, sticky='w', padx=5, pady=(10, 5))

        # ── 고급 탭
        tab_advanced = ttk.Frame(notebook); notebook.add(tab_advanced, text="고급")
        ttk.Label(tab_advanced, text="그룹당 최대 표시 파일 수 (0=모두):").grid(
            row=0, column=0, sticky='w', pady=5, padx=5)
        ttk.Spinbox(tab_advanced, from_=0, to=1000, increment=10,
                    textvariable=self.max_files_per_group_display, width=10).grid(
            row=0, column=1, sticky='e', pady=5, padx=5)

        lf_logging = ttk.LabelFrame(tab_advanced, text="로깅")
        lf_logging.grid(row=3, column=0, columnspan=2, pady=(10, 5), padx=5, sticky='ew')
        ttk.Checkbutton(lf_logging, text="로그 파일 사용", variable=self.enable_logging).grid(
            row=0, column=0, columnspan=2, sticky='w', padx=5, pady=2)
        f3 = ttk.Frame(lf_logging); f3.grid(row=1, column=0, columnspan=2, sticky='ew', padx=5)
        ttk.Label(f3, text="로그 레벨:").pack(side='left', pady=2)
        ttk.Combobox(f3, values=("DEBUG", "INFO", "WARNING", "ERROR"),
                     textvariable=self.log_level, state='readonly', width=12).pack(side='left', padx=5, pady=2)

        ttk.Button(tab_advanced, text="해시 캐시 비우기 (90일 이상 항목)",
                   command=self._vacuum_cache).grid(row=4, column=0, columnspan=2, sticky='w', padx=5, pady=10)

        # ── 버튼
        btn_frame = ttk.Frame(win)
        btn_frame.pack(side='bottom', fill='x', padx=10, pady=(0, 10), anchor='e')

        def _internal_apply_settings():
            self.skip_dirs.set(self.txt_skip_dirs.get('1.0', 'end-1c').strip())
            if self.enable_logging.get():
                log_file = Path.home() / ".DuplicateCleanerPro" / "app.log"
                level_map = {"DEBUG": logging.DEBUG, "INFO": logging.INFO,
                             "WARNING": logging.WARNING, "ERROR": logging.ERROR}
                logger = get_file_logger(log_file, level_map.get(self.log_level.get(), logging.INFO))
                logger.info("Settings applied.")
            else:
                logger = logging.getLogger(__name__)
                for handler in logger.handlers[:]:
                    if isinstance(handler, logging.FileHandler):
                        logger.removeHandler(handler)
                        handler.close()
                logger.info("Logging disabled by user setting.")

            global CPU_WORKERS
            new_workers = max(1, self.core_count.get())
            if new_workers != CPU_WORKERS:
                CPU_WORKERS = new_workers
                self._restart_pool()

            self._apply_theme()
            self._save_settings_to_file()

        def apply_action_with_confirmation():
            _internal_apply_settings()
            messagebox.showinfo("설정 저장됨", "설정이 적용 및 저장되었습니다.", parent=win)

        ttk.Button(btn_frame, text="적용", command=apply_action_with_confirmation).pack(side='right', padx=2)
        ttk.Button(btn_frame, text="모든 설정 초기화",
                   command=lambda: self.reset_all_settings_to_default(win)).pack(side='left', padx=(0, 10))

        win.transient(self)
        win.update_idletasks()
        w, h = win.winfo_width(), win.winfo_height()
        x = (win.winfo_screenwidth() // 2) - (w // 2)
        y = (win.winfo_screenheight() // 2) - (h // 2)
        win.geometry(f'{w}x{h}+{x}+{y}')
        win.grab_set()
        win.protocol("WM_DELETE_WINDOW", win.destroy)

    def _vacuum_cache(self):
        if self.cache is None:
            try:
                self.cache = HashCache(default_cache_path())
            except Exception as e:
                messagebox.showerror("오류", f"캐시 열기 실패: {e}")
                return
        try:
            self.cache.vacuum_stale(max_age_days=90)
            messagebox.showinfo("캐시 정리", "90일 이상 된 캐시 항목을 삭제했습니다.")
        except Exception as e:
            messagebox.showerror("오류", f"캐시 정리 실패: {e}")

    def _check_first_run_and_show_guide(self):
        try:
            d = app_data_dir()
            marker = d / ".first_run_complete.marker"
            if not marker.exists():
                msg = (
                    "🎉 Duplicate Cleaner Pro v2 시작 가이드\n\n"
                    "1. [폴더 추가]로 스캔할 폴더를 추가하세요.\n"
                    "2. [스캔]을 누르거나, 위험을 이해하고 [전체 드라이브 스캔]을 선택할 수 있습니다.\n"
                    "3. v2 신기능:\n"
                    "   • xxh3 기본 해시 (이전 BLAKE3 대비 ~3-10× 빠름)\n"
                    "   • SQLite 캐시 (두 번째 스캔 거의 무료)\n"
                    "   • 이미지 PHash 시각적 dedup (설정 > 시각적 dedup)\n"
                    "   • 드라이런 모드 (설정 > 안전)\n"
                    "   • 즉시 취소 반응\n"
                    "4. 결과에서 '첫 파일 제외 선택' 후 [선택 파일 휴지통 이동].\n"
                )
                messagebox.showinfo("환영합니다!", msg, parent=self)
                marker.touch()
        except OSError as e:
            logging.getLogger(__name__).warning("first-run marker error: %s", e)

    # ── 트리뷰 동작
    def toggle_expand_all(self):
        new_open = not self.all_expanded
        for g in self.tree.get_children(''):
            self.tree.item(g, open=new_open)
        self.all_expanded = new_open
        self.toggle_btn.config(text="모두 접기" if new_open else "모두 펼치기")

    def _open_file(self, event):
        sel = self.tree.selection()
        if not sel or not self.tree.parent(sel[0]):
            return
        path_str = self.tree.set(sel[0], "path")
        if not path_str:
            return
        try:
            if sys.platform.startswith('darwin'):
                subprocess.run(['open', path_str], check=False)
            elif os.name == 'nt':
                os.startfile(path_str)
            elif os.name == 'posix':
                subprocess.run(['xdg-open', path_str], check=False)
        except Exception as e:
            messagebox.showerror("오류", f"파일 열기 실패:\n{e}")

    def _open_selected_in_folder(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("알림", "파일 또는 그룹을 선택하세요.")
            return
        item_id = sel[0]
        path_to_open = None
        if self.tree.parent(item_id):
            path_str = self.tree.set(item_id, "path")
            if path_str:
                path_to_open = Path(path_str).parent
        else:
            children = self.tree.get_children(item_id)
            if children:
                first = self.tree.set(children[0], "path")
                if first:
                    path_to_open = Path(first).parent
        if path_to_open and path_to_open.is_dir():
            try:
                if sys.platform.startswith('darwin'):
                    subprocess.run(['open', str(path_to_open)], check=False)
                elif os.name == 'nt':
                    os.startfile(str(path_to_open))
                elif os.name == 'posix':
                    subprocess.run(['xdg-open', str(path_to_open)], check=False)
            except Exception as e:
                messagebox.showerror("오류", f"폴더 열기 실패:\n{e}")
        elif path_to_open:
            messagebox.showerror("오류", f"폴더를 찾을 수 없습니다: {path_to_open}")
        else:
            messagebox.showinfo("알림", "유효한 파일 경로를 가진 항목을 선택하세요.")

    # ── 삭제 (Phase 2-10: async batch + Phase 2-11: Undo)
    def delete_selected(self):
        selected = self.tree.selection()
        if not selected:
            messagebox.showinfo("알림", "삭제할 파일을 선택하세요.")
            return
        paths_to_delete: list[Path] = []
        for item_id in selected:
            if self.tree.parent(item_id):
                ps = self.tree.set(item_id, "path")
                if ps:
                    paths_to_delete.append(Path(ps))
        if not paths_to_delete:
            messagebox.showinfo("알림", "삭제할 실제 파일을 선택하세요 (그룹 헤더 제외).")
            return

        total_b = sum(p.stat().st_size for p in paths_to_delete if p.exists())
        action = "시뮬레이션(드라이런)" if self.dry_run.get() else "휴지통 이동"
        if not messagebox.askyesno(
                "삭제 확인",
                f"{len(paths_to_delete)}개 파일({bytes_to_human(total_b)})을 {action} 하시겠습니까?"):
            return

        self.btn_delete_selected.configure(state="disabled")
        self.status.set(f"{action} 중...")
        self.progress.set(0)

        delete_q: queue.Queue = queue.Queue()
        batch_id = f"batch-{int(time.time() * 1000)}-{uuid.uuid4().hex[:8]}"

        def progress_cb(idx, total, current):
            delete_q.put(("prog", (idx, total, current)))

        def worker():
            try:
                self._ensure_runtime()
                ok, fail = delete_to_trash_batch(
                    [str(p) for p in paths_to_delete],
                    dry_run=self.dry_run.get(),
                    progress_cb=progress_cb,
                    cache=self.cache if not self.dry_run.get() else None,
                    batch_id=batch_id,
                )
                delete_q.put(("done", (ok, fail)))
            except Exception as e:
                delete_q.put(("error", e))

        threading.Thread(target=worker, daemon=True, name="dcp-delete").start()
        self.after(80, lambda: self._poll_delete(delete_q, paths_to_delete, batch_id))

    def _poll_delete(self, q_: queue.Queue, intended: list[Path], batch_id: str):
        try:
            while True:
                msg, payload = q_.get_nowait()
                if msg == "prog":
                    idx, total, current = payload
                    if total:
                        self.progress.set(idx / total)
                    label = Path(current).name if current else ""
                    self.status.set(f"삭제 중 {idx}/{total} · {label}")
                elif msg == "done":
                    ok, fail = payload
                    self._delete_finished(ok, fail, intended, batch_id)
                    return
                elif msg == "error":
                    self.btn_delete_selected.configure(state="normal")
                    self.status.set(f"삭제 오류: {payload}")
                    messagebox.showerror("오류", f"{type(payload).__name__}: {payload}")
                    return
        except queue.Empty:
            pass
        self.after(80, lambda: self._poll_delete(q_, intended, batch_id))

    def _delete_finished(self, succeeded: list[str], failed: list, intended: list[Path], batch_id: str):
        self.btn_delete_selected.configure(state="normal")
        self.progress.set(1.0)
        succeeded_set = {Path(p) for p in succeeded}

        if self.dry_run.get():
            messagebox.showinfo(
                "드라이런 완료",
                f"{len(succeeded)}개 파일이 휴지통으로 이동될 예정입니다.\n"
                "(실제로는 이동되지 않았습니다 — 안전 탭에서 드라이런 해제)"
            )
            self.status.set(f"드라이런: {len(succeeded)}개 파일 시뮬레이션 완료")
            return

        if failed:
            errs = "\n".join(f"- {Path(p).name}: {e}" for p, e in failed[:10])
            more = f"\n(외 {len(failed) - 10}개)" if len(failed) > 10 else ""
            messagebox.showerror("삭제 일부 실패", f"다음 파일 삭제 실패:\n{errs}{more}")

        if not succeeded_set:
            self.status.set("실제로 삭제된 파일 없음")
            return

        # ── 내부 데이터 + 트리뷰 갱신
        new_dups: dict[str, list[Path]] = {}
        for h, lst in self.duplicates.items():
            kept = [p for p in lst if p not in succeeded_set]
            if len(kept) >= 2:
                new_dups[h] = kept
        self.duplicates = new_dups
        self.reclaim_bytes = 0
        for lst in self.duplicates.values():
            try:
                file_size = lst[0].stat().st_size
                self.reclaim_bytes += file_size * (len(lst) - 1)
            except OSError:
                pass

        self._populate_tree_full()

        msg = f"{len(succeeded_set)}개 파일이 휴지통으로 이동되었습니다."
        if not failed:
            messagebox.showinfo("삭제 완료",
                                f"{msg}\n\nUndo 기록 ID: {batch_id}\n"
                                "(메뉴 > 최근 삭제 에서 확인 가능)")
        self.status.set(f"삭제 완료 · {msg}")
        self._on_tree_selection_changed(calculate_size_override=True)

        logger = logging.getLogger(__name__)
        if self.enable_logging.get():
            logger.info("Trashed %d files, batch=%s, failed=%d",
                        len(succeeded_set), batch_id, len(failed))

    # ── Undo 다이얼로그
    def _show_undo_dialog(self):
        try:
            self._ensure_runtime()
            assert self.cache is not None
            batches = self.cache.list_recent_batches(limit=30)
        except Exception as e:
            messagebox.showerror("오류", f"Undo 기록 로드 실패: {e}")
            return

        win = tk.Toplevel(self); win.title("최근 삭제 기록"); win.transient(self)
        ttk.Label(win, text="최근 삭제 작업 (휴지통에서 직접 복원하세요)",
                  font=("Segoe UI", 10)).pack(padx=12, pady=10, anchor='w')

        cols = ("count", "ts", "batch_id")
        tv = ttk.Treeview(win, columns=cols, show='headings', height=12)
        tv.heading("count", text="파일 수")
        tv.heading("ts", text="시각")
        tv.heading("batch_id", text="배치 ID")
        tv.column("count", width=80, anchor='e')
        tv.column("ts", width=170)
        tv.column("batch_id", width=300)
        tv.pack(fill='both', expand=True, padx=12, pady=(0, 10))

        for batch_id, count, ts in batches:
            ts_str = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))
            tv.insert('', 'end', values=(count, ts_str, batch_id))

        def view_batch():
            sel = tv.selection()
            if not sel:
                return
            batch_id = tv.set(sel[0], "batch_id")
            paths = self.cache.get_batch(batch_id)
            txt = tk.Toplevel(win); txt.title(f"Batch {batch_id}")
            text = tk.Text(txt, width=100, height=25)
            text.pack(fill='both', expand=True)
            text.insert('1.0', "\n".join(paths))
            text.configure(state='disabled')

        btns = ttk.Frame(win); btns.pack(fill='x', padx=12, pady=(0, 12))
        ttk.Button(btns, text="경로 보기", command=view_batch).pack(side='left')
        ttk.Button(btns, text="닫기", command=win.destroy).pack(side='right')

        win.update_idletasks()
        w, h = win.winfo_width(), win.winfo_height()
        x = (win.winfo_screenwidth() // 2) - (w // 2)
        y = (win.winfo_screenheight() // 2) - (h // 2)
        win.geometry(f"{w}x{h}+{x}+{y}")

    # ── 트리뷰 헤더 정렬
    def _on_header(self, cid: str):
        self.sort_reverse = (self.sort_column == cid) and not self.sort_reverse
        self.sort_column = cid
        key = 'name' if cid == "#0" else 'size'
        self._sort_groups(key, self.sort_reverse)
        self._update_heads()

    def _sort_groups(self, key: str, rev: bool):
        groups = self.tree.get_children('')
        if key == 'name':
            kf = lambda g: self.tree.item(g, 'text').lower()
        else:
            def sz(g):
                children = self.tree.get_children(g)
                if not children:
                    return 0.0
                first = children[0]
                v = self.tree.set(first, 'size').replace(',', '')
                try:
                    return float(v)
                except ValueError:
                    return 0.0
            kf = sz
        for idx, gid in enumerate(sorted(groups, key=kf, reverse=rev)):
            self.tree.move(gid, '', idx)

    def _update_heads(self):
        base = {"#0": "대표 파일명", "size": "Size (MB)"}
        for cid, label in base.items():
            if cid == self.sort_column:
                arrow = " ▼" if self.sort_reverse else " ▲"
                self.tree.heading(cid, text=label + arrow)
            else:
                self.tree.heading(cid, text=label + " (정렬 가능)")

    def _reset_sorting_state(self):
        self.sort_column = None
        self.sort_reverse = False
        self._update_heads()

    def _reset_expansion_state(self):
        self.all_expanded = False
        self.toggle_btn.config(text="모두 펼치기")

    def _reset_selection_toggle_state(self):
        self.select_toggle_state = False
        self.select_toggle_btn.config(text="첫 파일 제외 선택")

    def _on_tree_selection_changed(self, event=None, calculate_size_override=None):
        if self.scanning:
            return
        selected = self.tree.selection()
        num = 0
        b = 0
        if selected:
            for item_id in selected:
                if self.tree.parent(item_id):
                    num += 1
                    if self._should_calculate_size_for_selection(calculate_size_override):
                        try:
                            ps = self.tree.set(item_id, "path")
                            if ps:
                                b += Path(ps).stat().st_size
                        except OSError:
                            pass
        if num > 0:
            if self._should_calculate_size_for_selection(calculate_size_override):
                self.status.set(f"{num}개 파일 선택됨 ({bytes_to_human(b)} 확보 가능)")
            else:
                self.status.set(f"{num}개 파일 선택됨")
        elif self.duplicates:
            gb = self.reclaim_bytes / (1024**3)
            dup_cnt = len(self.duplicates)
            duration = f"({self.last_scan_duration:.1f}s)" if self.last_scan_duration is not None else ""
            self.status.set(
                f"스캔 완료{duration} · 중복 세트 {dup_cnt}개 · 확보 가능 ≈ {gb:,.2f} GB"
            )
        elif hasattr(self, 'scan_start'):
            duration = f"({self.last_scan_duration:.1f}s)" if self.last_scan_duration is not None else ""
            self.status.set(f"스캔 완료{duration} · 중복 파일 없음")

    def _should_calculate_size_for_selection(self, calculate_size_override=None) -> bool:
        if calculate_size_override is not None:
            return calculate_size_override
        if hasattr(self, '_performing_bulk_select') and self._performing_bulk_select:
            return False
        return True

    def on_close(self):
        if self.scanning:
            if not messagebox.askyesno("작업 중지 확인",
                                       "스캔이 진행 중입니다.\n정말로 종료하시겠습니까?"):
                return
        if self.stop_evt:
            self.stop_evt.set()
        self._shutdown_runtime()
        self.destroy()

    # ── 설정 저장/불러오기
    def _get_settings_file_path(self) -> Path:
        return app_data_dir() / "settings.json"

    def _save_settings_to_file(self):
        path = self._get_settings_file_path()
        data = {
            "auto_scan": self.auto_scan.get(),
            "hash_algo": self.hash_algo.get(),
            "core_count": self.core_count.get(),
            "batch_size": self.batch_size.get(),
            "use_prefix_hash": self.use_prefix_hash.get(),
            "dry_run": self.dry_run.get(),
            "perceptual_images": self.perceptual_images.get(),
            "perceptual_threshold": self.perceptual_threshold.get(),
            "skip_remote_drives": self.skip_remote_drives.get(),
            "skip_removable_drives": self.skip_removable_drives.get(),
            "strict_system": self.strict_system.get(),
            "theme": self.theme.get(),
            "skip_dirs": self.skip_dirs.get(),
            "min_file_size_mb": self.min_file_size_mb.get(),
            "max_file_size_mb": self.max_file_size_mb.get(),
            "include_extensions": self.include_extensions.get(),
            "exclude_extensions": self.exclude_extensions.get(),
            "auto_sort_after_scan": self.auto_sort_after_scan.get(),
            "auto_sort_column": self.auto_sort_column.get(),
            "auto_sort_direction": self.auto_sort_direction.get(),
            "max_files_per_group_display": self.max_files_per_group_display.get(),
            "enable_logging": self.enable_logging.get(),
            "log_level": self.log_level.get(),
        }
        try:
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=4)
        except OSError as e:
            logging.getLogger(__name__).warning("설정 저장 실패: %s", e)

    def _load_settings_from_file(self):
        path = self._get_settings_file_path()
        if not path.exists():
            return
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            self.auto_scan.set(data.get("auto_scan", False))
            algo_val = data.get("hash_algo", DEFAULT_ALGO.value)
            try:
                a = HashAlgo(algo_val)
                if a not in _AVAIL_ALGOS:
                    a = DEFAULT_ALGO
                self.hash_algo.set(a.value)
            except ValueError:
                self.hash_algo.set(DEFAULT_ALGO.value)
            self.core_count.set(data.get("core_count", CPU_WORKERS))
            self.batch_size.set(data.get("batch_size", BATCH_SIZE))
            self.use_prefix_hash.set(data.get("use_prefix_hash", True))
            self.dry_run.set(data.get("dry_run", False))
            self.perceptual_images.set(data.get("perceptual_images", False))
            self.perceptual_threshold.set(data.get("perceptual_threshold", 5))
            self.skip_remote_drives.set(data.get("skip_remote_drives", True))
            self.skip_removable_drives.set(data.get("skip_removable_drives", False))
            self.strict_system.set(data.get("strict_system", False))
            self.theme.set(data.get("theme", "system"))
            self.skip_dirs.set(data.get("skip_dirs", self._get_default_skip_dirs()))
            self.min_file_size_mb.set(data.get("min_file_size_mb", 0))
            self.max_file_size_mb.set(data.get("max_file_size_mb", 0))
            self.include_extensions.set(data.get("include_extensions", ""))
            self.exclude_extensions.set(data.get("exclude_extensions", ""))
            self.auto_sort_after_scan.set(data.get("auto_sort_after_scan", False))
            self.auto_sort_column.set(data.get("auto_sort_column", "name"))
            self.auto_sort_direction.set(data.get("auto_sort_direction", False))
            self.max_files_per_group_display.set(data.get("max_files_per_group_display", 0))
            self.enable_logging.set(data.get("enable_logging", False))
            self.log_level.set(data.get("log_level", "INFO"))
        except (OSError, json.JSONDecodeError) as e:
            logging.getLogger(__name__).warning("설정 불러오기 실패: %s", e)

    def _get_default_skip_dirs(self) -> str:
        return ("$RECYCLE.BIN;System Volume Information"
                if os.name == 'nt'
                else ".Trashes;.Spotlight-V100;.fseventsd;System;.DS_Store")

    def reset_all_settings_to_default(self, settings_window: tk.Toplevel | None = None):
        if not messagebox.askyesno("모든 설정 초기화",
                                   "정말로 모든 설정을 기본값으로 되돌리시겠습니까?\n"
                                   "이 작업은 되돌릴 수 없습니다.", parent=settings_window):
            return
        path = self._get_settings_file_path()
        try:
            if path.exists():
                path.unlink()
        except OSError as e:
            messagebox.showerror("오류", f"설정 파일 삭제 실패: {e}", parent=settings_window)

        self.auto_scan.set(False)
        self.hash_algo.set(DEFAULT_ALGO.value)
        self.core_count.set(CPU_WORKERS)
        self.batch_size.set(BATCH_SIZE)
        self.use_prefix_hash.set(True)
        self.dry_run.set(False)
        self.perceptual_images.set(False)
        self.perceptual_threshold.set(5)
        self.skip_remote_drives.set(True)
        self.skip_removable_drives.set(False)
        self.strict_system.set(False)
        self.theme.set("system")
        self.skip_dirs.set(self._get_default_skip_dirs())
        self.min_file_size_mb.set(0)
        self.max_file_size_mb.set(0)
        self.include_extensions.set("")
        self.exclude_extensions.set("")
        self.auto_sort_after_scan.set(False)
        self.auto_sort_column.set("name")
        self.auto_sort_direction.set(False)
        self.max_files_per_group_display.set(0)
        self.enable_logging.set(False)
        self.log_level.set("INFO")

        messagebox.showinfo("초기화 완료", "모든 설정이 기본값으로 초기화되었습니다.",
                            parent=settings_window)
        if settings_window:
            settings_window.destroy()


def _imagehash_available() -> bool:
    try:
        import imagehash  # noqa: F401
        from PIL import Image  # noqa: F401
        return True
    except ImportError:
        return False


def main():
    multiprocessing.freeze_support()
    DuplicateCleaner().mainloop()


if __name__ == "__main__":
    main()
