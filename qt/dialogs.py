"""세 다이얼로그: SettingsDialog, FullDriveSafetyDialog, UndoDialog.

모두 AppState 를 통해 QSettings 와 동기. 결과는 시그널 또는 exec() 반환값으로 전달.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGroupBox,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPlainTextEdit,
    QPushButton, QRadioButton, QSpinBox, QTabWidget, QTableView, QTextEdit,
    QVBoxLayout, QWidget,
)

from PySide6.QtCore import QAbstractTableModel, QModelIndex

from dcp_core import HashAlgo, has_full_disk_access_macos
from .state import AppState


_AVAIL = {a for a in HashAlgo if HashAlgo.is_available(a)}


class SettingsDialog(QDialog):
    def __init__(self, state: AppState, parent=None):
        super().__init__(parent)
        self.state = state
        self.setWindowTitle("고급 설정")
        self.resize(640, 540)

        tabs = QTabWidget(self)
        tabs.addTab(self._build_general(), "일반")
        tabs.addTab(self._build_filter(), "필터링")
        tabs.addTab(self._build_safety(), "안전")
        tabs.addTab(self._build_perceptual(), "시각적 dedup")
        tabs.addTab(self._build_advanced(), "고급")

        buttons = QDialogButtonBox(
            QDialogButtonBox.Apply | QDialogButtonBox.Reset | QDialogButtonBox.Close,
            parent=self,
        )
        buttons.button(QDialogButtonBox.Apply).clicked.connect(self._on_apply)
        buttons.button(QDialogButtonBox.Reset).clicked.connect(self._on_reset)
        buttons.button(QDialogButtonBox.Close).clicked.connect(self.accept)

        layout = QVBoxLayout(self)
        layout.addWidget(tabs)
        layout.addWidget(buttons)

        self._load_from_state()

    def _build_general(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)

        self.cmb_algo = QComboBox()
        for a in HashAlgo:
            label = {
                HashAlgo.XXH3_128: "xxh3 (권장, 가장 빠름)",
                HashAlgo.BLAKE3:   "BLAKE3 (cryptographic)",
                HashAlgo.SHA256:   "SHA-256 (cryptographic)",
            }[a]
            if a not in _AVAIL:
                label += "  · 미설치"
            self.cmb_algo.addItem(label, userData=a.value)
            if a not in _AVAIL:
                idx = self.cmb_algo.count() - 1
                self.cmb_algo.model().item(idx).setEnabled(False)
        form.addRow("해시 알고리즘:", self.cmb_algo)

        self.chk_prefix = QCheckBox("헤더 프리픽스(64KB) 단축평가")
        form.addRow("", self.chk_prefix)

        import os
        self.spn_workers = QSpinBox()
        self.spn_workers.setRange(1, max(1, os.cpu_count() or 1))
        form.addRow("멀티프로세스 코어 수:", self.spn_workers)

        return w

    def _build_filter(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        self.spn_min = QSpinBox(); self.spn_min.setRange(0, 102400); self.spn_min.setSuffix(" MB")
        self.spn_max = QSpinBox(); self.spn_max.setRange(0, 1024000); self.spn_max.setSuffix(" MB")
        self.edt_inc = QLineEdit(); self.edt_inc.setPlaceholderText("예: jpg,png")
        self.edt_exc = QLineEdit(); self.edt_exc.setPlaceholderText("예: log,tmp")
        self.txt_skip = QPlainTextEdit(); self.txt_skip.setMaximumHeight(80)
        form.addRow("최소 크기 (0=제한없음):", self.spn_min)
        form.addRow("최대 크기 (0=제한없음):", self.spn_max)
        form.addRow("포함 확장자:", self.edt_inc)
        form.addRow("제외 확장자:", self.edt_exc)
        form.addRow("제외 폴더 (; 구분):", self.txt_skip)
        return w

    def _build_safety(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)

        self.chk_dryrun = QCheckBox("드라이런 모드 (시뮬레이션 — 실제 휴지통 이동 안 함)")
        layout.addWidget(self.chk_dryrun)

        gb_drive = QGroupBox("드라이브 타입 정책 (Windows)")
        gd = QVBoxLayout(gb_drive)
        self.chk_remote = QCheckBox("네트워크 드라이브(SMB/UNC) 자동 스킵 (권장)")
        self.chk_removable = QCheckBox("이동식 드라이브(USB/SD) 자동 스킵")
        gd.addWidget(self.chk_remote)
        gd.addWidget(self.chk_removable)
        gd.addWidget(QLabel("CD-ROM·RAM 디스크는 항상 자동 스킵"))
        layout.addWidget(gb_drive)

        gb_strict = QGroupBox("엄격 모드 (옵션, Windows)")
        gs = QVBoxLayout(gb_strict)
        self.chk_strict = QCheckBox("시스템 owner SID 파일 자동 스킵 (~50µs/파일)")
        gs.addWidget(self.chk_strict)
        gs.addWidget(QLabel("보호 경로 외부의 system-owned 파일까지 잡습니다."))
        layout.addWidget(gb_strict)

        layout.addStretch(1)
        return w

    def _build_perceptual(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        self.chk_perceptual = QCheckBox("이미지 PHash 시각적 dedup 활성화")
        self.spn_threshold = QSpinBox(); self.spn_threshold.setRange(0, 20)
        form.addRow("", self.chk_perceptual)
        form.addRow("유사도 임계값 (해밍 거리):", self.spn_threshold)
        try:
            import imagehash  # noqa: F401
            from PIL import Image  # noqa: F401
            avail = "✓ imagehash + Pillow 사용 가능"
        except ImportError:
            avail = "✗ pip install imagehash Pillow 필요"
        form.addRow("상태:", QLabel(avail))
        return w

    def _build_advanced(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        gb_log = QGroupBox("로깅")
        gl = QFormLayout(gb_log)
        self.chk_log = QCheckBox("로그 파일 사용")
        self.cmb_log_level = QComboBox()
        self.cmb_log_level.addItems(["DEBUG", "INFO", "WARNING", "ERROR"])
        gl.addRow("", self.chk_log)
        gl.addRow("레벨:", self.cmb_log_level)
        layout.addWidget(gb_log)
        btn_vacuum = QPushButton("해시 캐시 비우기 (90일 이상)")
        btn_vacuum.clicked.connect(self._on_vacuum_cache)
        layout.addWidget(btn_vacuum)
        layout.addStretch(1)
        return w

    def _load_from_state(self):
        s = self.state
        idx = self.cmb_algo.findData(s.hash_algo().value)
        if idx >= 0:
            self.cmb_algo.setCurrentIndex(idx)
        self.chk_prefix.setChecked(s.use_prefix())
        self.spn_workers.setValue(s.workers())
        self.spn_min.setValue(s.min_size_mb())
        self.spn_max.setValue(s.max_size_mb())
        self.edt_inc.setText(s.include_exts())
        self.edt_exc.setText(s.exclude_exts())
        self.txt_skip.setPlainText(s.skip_dirs())
        self.chk_dryrun.setChecked(s.dry_run())
        self.chk_remote.setChecked(s.skip_remote_drives())
        self.chk_removable.setChecked(s.skip_removable_drives())
        self.chk_strict.setChecked(s.strict_system())
        self.chk_perceptual.setChecked(s.perceptual())
        self.spn_threshold.setValue(s.perceptual_threshold())
        self.chk_log.setChecked(s.enable_logging())
        lv_idx = self.cmb_log_level.findText(s.log_level())
        if lv_idx >= 0:
            self.cmb_log_level.setCurrentIndex(lv_idx)

    def _save_to_state(self):
        s = self.state
        s.set("scan/algo", self.cmb_algo.currentData())
        s.set("scan/use_prefix", self.chk_prefix.isChecked())
        s.set("scan/workers", self.spn_workers.value())
        s.set("scan/min_size_mb", self.spn_min.value())
        s.set("scan/max_size_mb", self.spn_max.value())
        s.set("scan/include_exts", self.edt_inc.text())
        s.set("scan/exclude_exts", self.edt_exc.text())
        s.set("scan/skip_dirs", self.txt_skip.toPlainText().strip())
        s.set("safety/dry_run", self.chk_dryrun.isChecked())
        s.set("safety/skip_remote", self.chk_remote.isChecked())
        s.set("safety/skip_removable", self.chk_removable.isChecked())
        s.set("safety/strict_system", self.chk_strict.isChecked())
        s.set("scan/perceptual", self.chk_perceptual.isChecked())
        s.set("scan/perceptual_threshold", self.spn_threshold.value())
        s.set("log/enable", self.chk_log.isChecked())
        s.set("log/level", self.cmb_log_level.currentText())
        s.commit()

    def _on_apply(self):
        self._save_to_state()
        QMessageBox.information(self, "설정 저장됨", "설정이 적용 및 저장되었습니다.")

    def _on_reset(self):
        ok = QMessageBox.question(
            self, "모든 설정 초기화",
            "정말로 모든 설정을 기본값으로 되돌리시겠습니까?\n이 작업은 되돌릴 수 없습니다.",
        )
        if ok != QMessageBox.Yes:
            return
        self.state.qs.clear()
        self.state.commit()
        self._load_from_state()

    def _on_vacuum_cache(self):
        try:
            self.state.cache().vacuum_stale(max_age_days=90)
            QMessageBox.information(self, "캐시 정리", "90일 이상 된 캐시 항목 삭제 완료.")
        except Exception as e:
            QMessageBox.critical(self, "오류", f"캐시 정리 실패: {e}")


class FullDriveSafetyDialog(QDialog):
    def __init__(self, state: AppState, root: Path, parent=None):
        super().__init__(parent)
        self.state = state
        self.root = root
        self.force_dry_run = False
        self.setWindowTitle("⚠ 전체 드라이브 스캔 안전 확인")
        self.resize(560, 480)

        layout = QVBoxLayout(self)

        fda_msg = ""
        if sys.platform.startswith("darwin"):
            fda = has_full_disk_access_macos()
            if fda is False:
                fda_msg = ("\n\n⚠ macOS Full Disk Access 권한 없음.\n"
                           "시스템 설정 > 개인정보 및 보안 > 전체 디스크 접근 권한에서\n"
                           "Python/본 앱을 추가해야 일부 폴더 접근 가능.")
            elif fda is True:
                fda_msg = "\n\n✓ macOS Full Disk Access 권한 확인됨."

        protected = state.build_protected_paths()
        protected_preview = sorted(protected.paths)[:10]
        more = len(protected.paths) - 10

        msg = QLabel(
            f"전체 드라이브 ({root}) 스캔을 시작합니다.\n\n"
            f"다음 시스템·민감 폴더는 자동 스킵됩니다:\n"
            + "\n".join(f"  • {p}" for p in protected_preview)
            + (f"\n  • ...외 {more}개" if more > 0 else "")
            + "\n\n권장: 첫 스캔은 드라이런(시뮬레이션)."
            + fda_msg
        )
        msg.setWordWrap(True)
        layout.addWidget(msg)

        self.chk_dryrun = QCheckBox("첫 스캔은 드라이런 모드로 실행 (권장)")
        self.chk_dryrun.setChecked(True)
        layout.addWidget(self.chk_dryrun)

        self.chk_understood = QCheckBox("내용을 읽었으며 위험을 이해합니다.")
        layout.addWidget(self.chk_understood)

        layout.addStretch(1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel, parent=self,
        )
        buttons.button(QDialogButtonBox.Ok).setText("진행")
        buttons.button(QDialogButtonBox.Cancel).setText("취소")
        buttons.accepted.connect(self._on_ok)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_ok(self):
        if not self.chk_understood.isChecked():
            QMessageBox.warning(self, "확인 필요", "체크박스를 확인해 주세요.")
            return
        self.force_dry_run = self.chk_dryrun.isChecked()
        self.accept()


class _UndoBatchModel(QAbstractTableModel):
    HEADERS = ("파일 수", "시각", "배치 ID")

    def __init__(self, batches):
        super().__init__()
        self._rows = batches

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()):
        return len(self.HEADERS)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or role != Qt.DisplayRole:
            return None
        batch_id, count, ts = self._rows[index.row()]
        if index.column() == 0:
            return str(count)
        if index.column() == 1:
            return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))
        return batch_id

    def headerData(self, section, orient, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orient == Qt.Horizontal:
            return self.HEADERS[section]

    def batch_id_at(self, row: int) -> Optional[str]:
        if 0 <= row < len(self._rows):
            return self._rows[row][0]
        return None


class UndoDialog(QDialog):
    def __init__(self, state: AppState, parent=None):
        super().__init__(parent)
        self.state = state
        self.setWindowTitle("최근 삭제 기록")
        self.resize(640, 480)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("최근 삭제 작업 (휴지통에서 직접 복원하세요)"))

        try:
            batches = state.cache().list_recent_batches(limit=30)
        except Exception as e:
            QMessageBox.critical(self, "오류", f"Undo 기록 로드 실패: {e}")
            batches = []

        self.model = _UndoBatchModel(batches)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QTableView.SelectRows)
        self.table.setSelectionMode(QTableView.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        layout.addWidget(self.table)

        btn_view = QPushButton("경로 보기")
        btn_view.clicked.connect(self._on_view)
        btn_close = QPushButton("닫기")
        btn_close.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addWidget(btn_view); row.addStretch(1); row.addWidget(btn_close)
        layout.addLayout(row)

    def _on_view(self):
        idx = self.table.currentIndex()
        if not idx.isValid():
            return
        bid = self.model.batch_id_at(idx.row())
        if not bid:
            return
        try:
            paths = self.state.cache().get_batch(bid)
        except Exception as e:
            QMessageBox.critical(self, "오류", f"배치 조회 실패: {e}")
            return
        sub = QDialog(self)
        sub.setWindowTitle(f"Batch {bid}")
        sub.resize(800, 500)
        sl = QVBoxLayout(sub)
        text = QPlainTextEdit("\n".join(paths))
        text.setReadOnly(True)
        sl.addWidget(text)
        btn = QPushButton("닫기")
        btn.clicked.connect(sub.accept)
        sl.addWidget(btn)
        sub.exec()
