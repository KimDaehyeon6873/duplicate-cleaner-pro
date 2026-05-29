from __future__ import annotations

import os

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGroupBox,
    QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox,
    QTabWidget, QVBoxLayout, QWidget,
)

from dcp_core import HashAlgo

from ..state import AppState


_AVAIL = {a for a in HashAlgo if HashAlgo.is_available(a)}


class SettingsDialog(QDialog):
    def __init__(self, state: AppState, parent=None):
        super().__init__(parent)
        self.state = state
        self.setWindowTitle(self.tr("고급 설정"))
        self.resize(640, 540)

        tabs = QTabWidget(self)
        tabs.addTab(self._build_general(), self.tr("일반"))
        tabs.addTab(self._build_filter(), self.tr("필터링"))
        tabs.addTab(self._build_safety(), self.tr("안전"))
        tabs.addTab(self._build_perceptual(), self.tr("시각적 dedup"))
        tabs.addTab(self._build_advanced(), self.tr("고급"))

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
        labels = {
            HashAlgo.XXH3_128: self.tr("xxh3 (권장, 가장 빠름)"),
            HashAlgo.BLAKE3:   self.tr("BLAKE3 (cryptographic)"),
            HashAlgo.SHA256:   self.tr("SHA-256 (cryptographic)"),
        }
        for a in HashAlgo:
            label = labels[a]
            if a not in _AVAIL:
                label += "  · " + self.tr("미설치")
            self.cmb_algo.addItem(label, userData=a.value)
            if a not in _AVAIL:
                idx = self.cmb_algo.count() - 1
                self.cmb_algo.model().item(idx).setEnabled(False)
        form.addRow(self.tr("해시 알고리즘:"), self.cmb_algo)

        self.chk_prefix = QCheckBox(self.tr("헤더 프리픽스(64KB) 단축평가"))
        form.addRow("", self.chk_prefix)

        self.spn_workers = QSpinBox()
        self.spn_workers.setRange(1, max(1, os.cpu_count() or 1))
        form.addRow(self.tr("멀티프로세스 코어 수:"), self.spn_workers)

        return w

    def _build_filter(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        self.spn_min = QSpinBox(); self.spn_min.setRange(0, 102400); self.spn_min.setSuffix(" MB")
        self.spn_max = QSpinBox(); self.spn_max.setRange(0, 1024000); self.spn_max.setSuffix(" MB")
        self.edt_inc = QLineEdit(); self.edt_inc.setPlaceholderText(self.tr("예: jpg,png"))
        self.edt_exc = QLineEdit(); self.edt_exc.setPlaceholderText(self.tr("예: log,tmp"))
        self.txt_skip = QPlainTextEdit(); self.txt_skip.setMaximumHeight(80)
        form.addRow(self.tr("최소 크기 (0=제한없음):"), self.spn_min)
        form.addRow(self.tr("최대 크기 (0=제한없음):"), self.spn_max)
        form.addRow(self.tr("포함 확장자:"), self.edt_inc)
        form.addRow(self.tr("제외 확장자:"), self.edt_exc)
        form.addRow(self.tr("제외 폴더 (; 구분):"), self.txt_skip)
        return w

    def _build_safety(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)

        self.chk_dryrun = QCheckBox(self.tr("드라이런 모드 (시뮬레이션 — 실제 휴지통 이동 안 함)"))
        layout.addWidget(self.chk_dryrun)

        gb_drive = QGroupBox(self.tr("드라이브 타입 정책 (Windows)"))
        gd = QVBoxLayout(gb_drive)
        self.chk_remote = QCheckBox(self.tr("네트워크 드라이브(SMB/UNC) 자동 스킵 (권장)"))
        self.chk_removable = QCheckBox(self.tr("이동식 드라이브(USB/SD) 자동 스킵"))
        gd.addWidget(self.chk_remote)
        gd.addWidget(self.chk_removable)
        gd.addWidget(QLabel(self.tr("CD-ROM·RAM 디스크는 항상 자동 스킵")))
        layout.addWidget(gb_drive)

        gb_strict = QGroupBox(self.tr("엄격 모드 (옵션, Windows)"))
        gs = QVBoxLayout(gb_strict)
        self.chk_strict = QCheckBox(
            self.tr("시스템 owner SID 파일 자동 스킵 (~50µs/파일)"))
        gs.addWidget(self.chk_strict)
        gs.addWidget(QLabel(self.tr("보호 경로 외부의 system-owned 파일까지 잡습니다.")))
        layout.addWidget(gb_strict)

        layout.addStretch(1)
        return w

    def _build_perceptual(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        self.chk_perceptual = QCheckBox(self.tr("이미지 PHash 시각적 dedup 활성화"))
        self.spn_threshold = QSpinBox(); self.spn_threshold.setRange(0, 20)
        form.addRow("", self.chk_perceptual)
        form.addRow(self.tr("유사도 임계값 (해밍 거리):"), self.spn_threshold)
        try:
            import imagehash  # noqa: F401
            from PIL import Image  # noqa: F401
            avail = self.tr("✓ imagehash + Pillow 사용 가능")
        except ImportError:
            avail = self.tr("✗ pip install imagehash Pillow 필요")
        form.addRow(self.tr("상태:"), QLabel(avail))
        return w

    def _build_advanced(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        gb_log = QGroupBox(self.tr("로깅"))
        gl = QFormLayout(gb_log)
        self.chk_log = QCheckBox(self.tr("로그 파일 사용"))
        self.cmb_log_level = QComboBox()
        self.cmb_log_level.addItems(["DEBUG", "INFO", "WARNING", "ERROR"])
        gl.addRow("", self.chk_log)
        gl.addRow(self.tr("레벨:"), self.cmb_log_level)
        layout.addWidget(gb_log)
        btn_vacuum = QPushButton(self.tr("해시 캐시 비우기 (90일 이상)"))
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
        QMessageBox.information(
            self, self.tr("설정 저장됨"),
            self.tr("설정이 적용 및 저장되었습니다."),
        )

    def _on_reset(self):
        ok = QMessageBox.question(
            self, self.tr("모든 설정 초기화"),
            self.tr("정말로 모든 설정을 기본값으로 되돌리시겠습니까?\n"
                    "이 작업은 되돌릴 수 없습니다."),
        )
        if ok != QMessageBox.Yes:
            return
        self.state.qs.clear()
        self.state.commit()
        self._load_from_state()

    def _on_vacuum_cache(self):
        try:
            self.state.cache().vacuum_stale(max_age_days=90)
            QMessageBox.information(
                self, self.tr("캐시 정리"),
                self.tr("90일 이상 된 캐시 항목 삭제 완료."),
            )
        except Exception as e:
            QMessageBox.critical(
                self, self.tr("오류"),
                self.tr("캐시 정리 실패: {0}").format(e),
            )
