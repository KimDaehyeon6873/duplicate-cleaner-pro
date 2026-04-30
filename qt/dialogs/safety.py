from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QLabel, QMessageBox, QVBoxLayout,
)

from dcp_core import has_full_disk_access_macos

from ..state import AppState


class FullDriveSafetyDialog(QDialog):
    def __init__(self, state: AppState, root: Path, parent=None):
        super().__init__(parent)
        self.state = state
        self.root = root
        self.force_dry_run = False
        self.setWindowTitle(self.tr("⚠ 전체 드라이브 스캔 안전 확인"))
        self.resize(560, 480)

        layout = QVBoxLayout(self)

        fda_msg = ""
        if sys.platform.startswith("darwin"):
            fda = has_full_disk_access_macos()
            if fda is False:
                fda_msg = self.tr(
                    "\n\n⚠ macOS Full Disk Access 권한 없음.\n"
                    "시스템 설정 > 개인정보 및 보안 > 전체 디스크 접근 권한에서\n"
                    "Python/본 앱을 추가해야 일부 폴더 접근 가능."
                )
            elif fda is True:
                fda_msg = self.tr("\n\n✓ macOS Full Disk Access 권한 확인됨.")

        protected = state.build_protected_paths()
        protected_preview = sorted(protected.paths)[:10]
        more = len(protected.paths) - 10

        msg = QLabel(
            self.tr("전체 드라이브 ({0}) 스캔을 시작합니다.\n\n"
                    "다음 시스템·민감 폴더는 자동 스킵됩니다:").format(root)
            + "\n"
            + "\n".join(f"  • {p}" for p in protected_preview)
            + (self.tr("\n  • ...외 {0}개").format(more) if more > 0 else "")
            + self.tr("\n\n권장: 첫 스캔은 드라이런(시뮬레이션).")
            + fda_msg
        )
        msg.setWordWrap(True)
        layout.addWidget(msg)

        self.chk_dryrun = QCheckBox(
            self.tr("첫 스캔은 드라이런 모드로 실행 (권장)"))
        self.chk_dryrun.setChecked(True)
        layout.addWidget(self.chk_dryrun)

        self.chk_understood = QCheckBox(
            self.tr("내용을 읽었으며 위험을 이해합니다."))
        layout.addWidget(self.chk_understood)

        layout.addStretch(1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel, parent=self,
        )
        buttons.button(QDialogButtonBox.Ok).setText(self.tr("진행"))
        buttons.button(QDialogButtonBox.Cancel).setText(self.tr("취소"))
        buttons.accepted.connect(self._on_ok)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_ok(self):
        if not self.chk_understood.isChecked():
            QMessageBox.warning(
                self, self.tr("확인 필요"),
                self.tr("체크박스를 확인해 주세요."),
            )
            return
        self.force_dry_run = self.chk_dryrun.isChecked()
        self.accept()
