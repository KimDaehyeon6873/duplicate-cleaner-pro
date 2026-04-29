"""PySide6 메인 윈도우 셸 (Phase 4B 스캐폴딩).

기능 범위 (스캐폴딩):
  - 폴더 추가/제거 (QListWidget)
  - 스캔 시작/취소 (ScanController)
  - 결과 가상화 테이블 (DuplicateModel + QTableView)
  - 진행률 + 상태바
  - 메뉴바 (파일/스캔/보기)
  - 다크/라이트 시스템 팔레트 자동

미구현 (v3에서 추가 예정):
  - 설정 다이얼로그 (현재 dcp_core 기본값 사용)
  - 휴지통 이동 / Undo 다이얼로그
  - PHash / strict_system 토글
  - 풀드라이브 안전 다이얼로그
  - i18n / Linguist .qm
  - 썸네일 delegate
"""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt, QSettings
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QHBoxLayout, QLabel, QListWidget,
    QMainWindow, QMessageBox, QProgressBar, QPushButton, QStatusBar,
    QTableView, QVBoxLayout, QWidget,
)

from dcp_core import (
    HashAlgo, ScanConfig, expose_cloud_placeholders,
    has_full_disk_access_macos, is_root_drive,
)

from .models import DuplicateModel
from .workers import ScanController


APP_ORG = "DuplicateCleanerPro"
APP_NAME = "DuplicateCleanerProQt"


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Duplicate Cleaner Pro v3 (Qt scaffold)")
        self.resize(1100, 720)

        self._settings = QSettings(APP_ORG, APP_NAME)
        self.model = DuplicateModel(self)
        self.controller = ScanController(self)

        self._build_ui()
        self._wire_controller()
        self._restore_geometry()

    def _build_ui(self):
        menubar = self.menuBar()
        m_file = menubar.addMenu("&파일")
        m_file.addAction(QAction("폴더 추가...", self, triggered=self._on_add_folder))
        m_file.addSeparator()
        m_file.addAction(QAction("종료", self, triggered=self.close))

        m_scan = menubar.addMenu("&스캔")
        m_scan.addAction(QAction("선택 폴더 스캔", self, triggered=self._on_start_scan))
        m_scan.addAction(QAction("취소", self, triggered=self._on_cancel_scan))

        m_view = menubar.addMenu("&보기")
        m_view.addAction(QAction("시스템 다크모드 자동", self,
                                 triggered=lambda: self._set_color_scheme("auto")))
        m_view.addAction(QAction("강제 다크", self,
                                 triggered=lambda: self._set_color_scheme("dark")))
        m_view.addAction(QAction("강제 라이트", self,
                                 triggered=lambda: self._set_color_scheme("light")))

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(8, 8, 8, 8)

        layout.addWidget(QLabel("대상 폴더"))
        self.folder_list = QListWidget()
        self.folder_list.setMaximumHeight(110)
        self.folder_list.setSelectionMode(QListWidget.ExtendedSelection)
        layout.addWidget(self.folder_list)

        btn_row = QHBoxLayout()
        btn_add = QPushButton("폴더 추가"); btn_add.clicked.connect(self._on_add_folder)
        btn_remove = QPushButton("선택 삭제"); btn_remove.clicked.connect(self._on_remove_folder)
        btn_scan = QPushButton("스캔"); btn_scan.clicked.connect(self._on_start_scan)
        btn_cancel = QPushButton("취소"); btn_cancel.clicked.connect(self._on_cancel_scan)
        btn_row.addWidget(btn_add); btn_row.addWidget(btn_remove)
        btn_row.addStretch(1)
        btn_row.addWidget(btn_scan); btn_row.addWidget(btn_cancel)
        layout.addLayout(btn_row)

        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QTableView.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(False)
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.horizontalHeader().setSectionResizeMode(1, self.table.horizontalHeader().ResizeMode.Stretch)
        layout.addWidget(self.table, 1)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        layout.addWidget(self.progress)

        self.setCentralWidget(central)

        self.setStatusBar(QStatusBar())
        self.statusBar().showMessage("폴더를 추가하세요.")

    def _wire_controller(self):
        self.controller.progress.connect(self._on_progress)
        self.controller.scan_done.connect(self._on_scan_done)
        self.controller.scan_error.connect(self._on_scan_error)
        self.controller.scan_canceled.connect(self._on_scan_canceled)

    def _restore_geometry(self):
        geo = self._settings.value("ui/geometry")
        if geo:
            self.restoreGeometry(geo)

    def closeEvent(self, event):
        self._settings.setValue("ui/geometry", self.saveGeometry())
        self.controller.shutdown()
        super().closeEvent(event)

    def _set_color_scheme(self, mode: str):
        hints = QApplication.styleHints()
        if mode == "dark":
            hints.setColorScheme(Qt.ColorScheme.Dark)
        elif mode == "light":
            hints.setColorScheme(Qt.ColorScheme.Light)
        else:
            hints.setColorScheme(Qt.ColorScheme.Unknown)

    def _on_add_folder(self):
        d = QFileDialog.getExistingDirectory(self, "폴더 선택")
        if not d:
            return
        if is_root_drive(d):
            QMessageBox.warning(self, "경고",
                                f"루트 드라이브({d})는 일반 스캔에서 차단됩니다.\n"
                                "전체 드라이브 스캔은 v3에서 구현 예정.")
            return
        existing = {self.folder_list.item(i).text() for i in range(self.folder_list.count())}
        if d in existing:
            return
        self.folder_list.addItem(d)

    def _on_remove_folder(self):
        for item in self.folder_list.selectedItems():
            self.folder_list.takeItem(self.folder_list.row(item))

    def _on_start_scan(self):
        roots = [self.folder_list.item(i).text() for i in range(self.folder_list.count())]
        if not roots:
            QMessageBox.information(self, "알림", "폴더를 추가하세요.")
            return
        if sys.platform.startswith("darwin"):
            fda = has_full_disk_access_macos()
            if fda is False:
                QMessageBox.information(
                    self, "권한 안내",
                    "macOS Full Disk Access 권한이 없습니다.\n"
                    "시스템 설정에서 부여하지 않으면 일부 폴더가 스킵됩니다.",
                )
        self.progress.setValue(0)
        self.statusBar().showMessage("스캔 시작...")
        cfg = ScanConfig(algo=HashAlgo.best_available())
        self.controller.start(roots, cfg)

    def _on_cancel_scan(self):
        self.controller.cancel()
        self.statusBar().showMessage("취소 요청 보냄...")

    def _on_progress(self, phase: str, walked: int, hashed: int, total: int, groups: int):
        if total > 0:
            self.progress.setValue(int(100 * hashed / total))
        elif phase == "walk":
            self.progress.setValue(min(95, walked // 100))
        self.statusBar().showMessage(
            f"{phase} · 탐색 {walked:,} · 해시 {hashed:,}/{total:,} · 그룹 {groups}"
        )

    def _on_scan_done(self, groups):
        self.model.set_groups(groups)
        self.progress.setValue(100)
        total_files = sum(len(g.paths) for g in groups)
        reclaim = sum(g.reclaimable for g in groups) / (1024**3)
        self.statusBar().showMessage(
            f"스캔 완료 · 중복 세트 {len(groups)}개 · {total_files:,} 파일 · "
            f"확보 가능 ≈ {reclaim:,.2f} GB"
        )
        self.table.resizeColumnToContents(0)
        self.table.resizeColumnToContents(2)

    def _on_scan_error(self, msg: str):
        self.progress.setValue(0)
        self.statusBar().showMessage(f"오류: {msg}")
        QMessageBox.critical(self, "스캔 오류", msg)

    def _on_scan_canceled(self):
        self.progress.setValue(0)
        self.statusBar().showMessage("스캔 취소됨.")


def main() -> int:
    expose_cloud_placeholders()
    app = QApplication(sys.argv)
    app.setOrganizationName(APP_ORG)
    app.setApplicationName(APP_NAME)
    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
