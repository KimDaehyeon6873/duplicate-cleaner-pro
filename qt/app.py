"""PySide6 메인 윈도우 — v3 풀 기능 (Phase 4B 완성).

기능:
  - 폴더 추가/제거 (드래그앤드롭 지원)
  - 스캔 시작/취소 (ScanController + 진행률)
  - 결과 가상화 테이블 (DuplicateModel + QTableView, 다중선택)
  - PHash 시각적 dedup (설정 토글, 결과는 일반 그룹과 함께 표시)
  - 휴지통 이동 비동기 (TrashController + 진행률 + Undo 기록)
  - 풀드라이브 안전 다이얼로그 (FDA 검사 + 보호 경로 미리보기 + 드라이런 권장)
  - 고급 설정 다이얼로그 (5탭: 일반/필터링/안전/시각적/고급)
  - 최근 삭제 다이얼로그 (Undo 큐 조회)
  - QSettings로 윈도우 geometry/컬럼 폭/사용자 설정 영속화
  - Qt.ColorScheme 다크/라이트/시스템 토글

미구현 (v3.x):
  - 한국어 .ts/.qm i18n 번역 파일
  - 썸네일 delegate
  - PyInstaller/Nuitka 빌드 스크립트
"""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QListWidget,
    QListWidgetItem, QMainWindow, QMessageBox, QProgressBar, QPushButton,
    QStatusBar, QTableView, QVBoxLayout, QWidget,
)

from dcp_core import (
    DuplicateGroup, expose_cloud_placeholders, has_full_disk_access_macos,
    is_root_drive,
)

from .dialogs import FullDriveSafetyDialog, SettingsDialog, UndoDialog
from .models import DuplicateModel
from .state import APP, ORG, AppState
from .workers import ScanController, TrashController


def _human(n: int) -> str:
    value = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024:
            return f"{value:.2f} {unit}"
        value /= 1024
    return f"{value:.2f} PB"


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(self.tr("Duplicate Cleaner Pro v3 (Qt)"))
        self.resize(1200, 760)

        self.state = AppState()
        self.model = DuplicateModel(self)
        self.scan_ctrl = ScanController(self)
        self.trash_ctrl = TrashController(self)
        self._latest_groups: list[DuplicateGroup] = []

        self.setAcceptDrops(True)

        self._build_ui()
        self._wire_controllers()
        self._restore_geometry()

    def _build_ui(self):
        menubar = self.menuBar()
        m_file = menubar.addMenu(self.tr("&파일"))
        m_file.addAction(QAction(self.tr("폴더 추가..."), self,
                                 shortcut=QKeySequence.New,
                                 triggered=self._on_add_folder))
        m_file.addSeparator()
        m_file.addAction(QAction(self.tr("종료"), self, shortcut=QKeySequence.Close,
                                 triggered=self.close))

        m_scan = menubar.addMenu(self.tr("&스캔"))
        m_scan.addAction(QAction(self.tr("선택 폴더 스캔"), self,
                                 shortcut="Ctrl+R", triggered=self._on_start_scan))
        m_scan.addAction(QAction(self.tr("⚠ 전체 드라이브 스캔..."), self,
                                 triggered=self._on_full_drive_scan))
        m_scan.addAction(QAction(self.tr("취소"), self, shortcut="Ctrl+.",
                                 triggered=self._on_cancel_scan))

        m_action = menubar.addMenu(self.tr("&액션"))
        m_action.addAction(QAction(self.tr("선택 파일 휴지통 이동"), self,
                                   shortcut="Ctrl+Backspace",
                                   triggered=self._on_trash_selected))
        m_action.addAction(QAction(self.tr("폴더에서 보기"), self, shortcut="Ctrl+Return",
                                   triggered=self._on_show_in_folder))
        m_action.addSeparator()
        m_action.addAction(QAction(self.tr("고급 설정..."), self, shortcut="Ctrl+,",
                                   triggered=self._on_open_settings))
        m_action.addAction(QAction(self.tr("최근 삭제..."), self, shortcut="Ctrl+H",
                                   triggered=self._on_open_undo))

        m_view = menubar.addMenu(self.tr("&보기"))
        m_view.addAction(QAction(self.tr("시스템 다크모드"), self,
                                 triggered=lambda: self._set_color_scheme("auto")))
        m_view.addAction(QAction(self.tr("강제 다크"), self,
                                 triggered=lambda: self._set_color_scheme("dark")))
        m_view.addAction(QAction(self.tr("강제 라이트"), self,
                                 triggered=lambda: self._set_color_scheme("light")))

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(8, 8, 8, 8)

        layout.addWidget(QLabel(self.tr("대상 폴더 (드래그앤드롭 가능)")))
        self.folder_list = QListWidget()
        self.folder_list.setMaximumHeight(120)
        self.folder_list.setSelectionMode(QListWidget.ExtendedSelection)
        layout.addWidget(self.folder_list)

        btn_row = QHBoxLayout()
        btn_add = QPushButton(self.tr("폴더 추가")); btn_add.clicked.connect(self._on_add_folder)
        btn_remove = QPushButton(self.tr("선택 삭제")); btn_remove.clicked.connect(self._on_remove_folder)
        self.btn_scan = QPushButton(self.tr("스캔")); self.btn_scan.clicked.connect(self._on_start_scan)
        self.btn_full = QPushButton(self.tr("⚠ 전체 드라이브")); self.btn_full.clicked.connect(self._on_full_drive_scan)
        self.btn_cancel = QPushButton(self.tr("취소")); self.btn_cancel.clicked.connect(self._on_cancel_scan)
        self.btn_cancel.setEnabled(False)
        btn_row.addWidget(btn_add); btn_row.addWidget(btn_remove)
        btn_row.addStretch(1)
        btn_row.addWidget(self.btn_scan); btn_row.addWidget(self.btn_full); btn_row.addWidget(self.btn_cancel)
        layout.addLayout(btn_row)

        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QTableView.SelectRows)
        self.table.setSelectionMode(QTableView.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.doubleClicked.connect(self._on_table_double)
        layout.addWidget(self.table, 1)

        action_row = QHBoxLayout()
        btn_select_dups = QPushButton(self.tr("첫 파일 제외 선택"))
        btn_select_dups.clicked.connect(self._on_select_dups_only)
        btn_clear_sel = QPushButton(self.tr("선택 해제"))
        btn_clear_sel.clicked.connect(self.table.clearSelection)
        btn_show = QPushButton(self.tr("폴더에서 보기"))
        btn_show.clicked.connect(self._on_show_in_folder)
        self.btn_trash = QPushButton(self.tr("선택 파일 휴지통 이동"))
        self.btn_trash.clicked.connect(self._on_trash_selected)
        action_row.addWidget(btn_select_dups); action_row.addWidget(btn_clear_sel)
        action_row.addStretch(1)
        action_row.addWidget(btn_show); action_row.addWidget(self.btn_trash)
        layout.addLayout(action_row)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        layout.addWidget(self.progress)

        self.setCentralWidget(central)
        self.setStatusBar(QStatusBar())
        self.statusBar().showMessage(self.tr("폴더를 추가하세요."))

    def _wire_controllers(self):
        self.scan_ctrl.progress.connect(self._on_scan_progress)
        self.scan_ctrl.scan_done.connect(self._on_scan_done)
        self.scan_ctrl.scan_error.connect(self._on_scan_error)
        self.scan_ctrl.scan_canceled.connect(self._on_scan_canceled)

        self.trash_ctrl.progress.connect(self._on_trash_progress)
        self.trash_ctrl.trash_done.connect(self._on_trash_done)
        self.trash_ctrl.trash_error.connect(self._on_trash_error)

    def _restore_geometry(self):
        geo = self.state.qs.value("ui/geometry")
        if geo:
            self.restoreGeometry(geo)
        cw0 = self.state.qs.value("ui/col0_width")
        if cw0:
            try:
                self.table.setColumnWidth(0, int(cw0))
            except (TypeError, ValueError):
                pass

    def closeEvent(self, event):
        self.state.set("ui/geometry", self.saveGeometry())
        self.state.set("ui/col0_width", self.table.columnWidth(0))
        self.state.commit()
        self.scan_ctrl.shutdown()
        self.trash_ctrl.shutdown()
        self.state.close_cache()
        super().closeEvent(event)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        added = 0
        for u in event.mimeData().urls():
            p = Path(u.toLocalFile())
            if p.is_dir():
                self._add_folder_path(str(p))
                added += 1
        if added:
            self.statusBar().showMessage(self.tr("{0}개 폴더 추가됨").format(added))

    def _add_folder_path(self, path: str):
        existing = {self.folder_list.item(i).text()
                    for i in range(self.folder_list.count())}
        if path in existing:
            return
        if is_root_drive(path):
            QMessageBox.warning(
                self, self.tr("경고"),
                self.tr("루트 드라이브({0})는 일반 스캔에서 차단됩니다.\n"
                        "전체 드라이브 스캔 메뉴를 사용하세요.").format(path),
            )
            return
        self.folder_list.addItem(QListWidgetItem(path))

    def _set_color_scheme(self, mode: str):
        hints = QApplication.styleHints()
        scheme = {
            "dark": Qt.ColorScheme.Dark,
            "light": Qt.ColorScheme.Light,
        }.get(mode, Qt.ColorScheme.Unknown)
        hints.setColorScheme(scheme)
        self.state.set("ui/color_scheme", mode)
        self.state.commit()

    def _on_add_folder(self):
        d = QFileDialog.getExistingDirectory(self, self.tr("폴더 선택"))
        if d:
            self._add_folder_path(d)

    def _on_remove_folder(self):
        for item in self.folder_list.selectedItems():
            self.folder_list.takeItem(self.folder_list.row(item))

    def _on_start_scan(self):
        roots = [self.folder_list.item(i).text()
                 for i in range(self.folder_list.count())]
        if not roots:
            QMessageBox.information(
                self, self.tr("알림"), self.tr("폴더를 추가하세요."))
            return
        self._kickoff_scan(roots, full_drive=False)

    def _on_full_drive_scan(self):
        if sys.platform.startswith("win"):
            import os
            root = Path(os.environ.get("SYSTEMDRIVE", "C:") + "\\")
        else:
            root = Path("/")
        dlg = FullDriveSafetyDialog(self.state, root, parent=self)
        if dlg.exec() != dlg.DialogCode.Accepted:
            return
        if dlg.force_dry_run:
            self.state.set("safety/dry_run", True)
            self.state.commit()
        self._kickoff_scan([str(root)], full_drive=True)

    def _kickoff_scan(self, roots, *, full_drive: bool):
        if sys.platform.startswith("darwin") and full_drive:
            fda = has_full_disk_access_macos()
            if fda is False:
                QMessageBox.information(
                    self, self.tr("권한 안내"),
                    self.tr("macOS Full Disk Access 권한이 없습니다. 일부 폴더는 스킵됩니다."),
                )
        cfg = self.state.build_scan_config(full_drive=full_drive)
        self._set_scan_running(True)
        self.progress.setValue(0)
        self.statusBar().showMessage(self.tr("스캔 시작..."))
        self.scan_ctrl.start(
            roots, cfg,
            perceptual=self.state.perceptual(),
            threshold=self.state.perceptual_threshold(),
        )

    def _on_cancel_scan(self):
        self.scan_ctrl.cancel()
        self.statusBar().showMessage(self.tr("취소 요청 보냄..."))

    def _set_scan_running(self, running: bool):
        self.btn_scan.setEnabled(not running)
        self.btn_full.setEnabled(not running)
        self.btn_cancel.setEnabled(running)
        self.btn_trash.setEnabled(not running)

    def _on_scan_progress(self, phase: str, walked: int, hashed: int,
                          total: int, groups: int):
        if total > 0:
            self.progress.setValue(int(100 * hashed / total))
        elif phase == "walk":
            self.progress.setValue(min(95, walked // 100))
        self.statusBar().showMessage(
            self.tr("{0} · 탐색 {1} · 해시 {2}/{3} · 그룹 {4}").format(
                phase, f"{walked:,}", f"{hashed:,}", f"{total:,}", groups,
            )
        )

    def _on_scan_done(self, groups):
        self._latest_groups = groups
        self.model.set_groups(groups)
        self.progress.setValue(100)
        total_files = sum(len(g.paths) for g in groups)
        reclaim = sum(g.reclaimable for g in groups) / (1024**3)
        dry_note = self.tr(" · 드라이런 ON") if self.state.dry_run() else ""
        self.statusBar().showMessage(
            self.tr("스캔 완료 · 중복 세트 {0}개 · {1}개 파일 · "
                    "확보 가능 ≈ {2} GB{3}").format(
                len(groups), f"{total_files:,}", f"{reclaim:,.2f}", dry_note,
            )
        )
        self.table.resizeColumnToContents(0)
        self.table.resizeColumnToContents(2)
        self._set_scan_running(False)

    def _on_scan_error(self, msg: str):
        self.progress.setValue(0)
        self.statusBar().showMessage(self.tr("오류: {0}").format(msg))
        QMessageBox.critical(self, self.tr("스캔 오류"), msg)
        self._set_scan_running(False)

    def _on_scan_canceled(self):
        self.progress.setValue(0)
        self.statusBar().showMessage(self.tr("스캔 취소됨."))
        self._set_scan_running(False)

    def _on_table_double(self, index):
        if not index.isValid():
            return
        path = self.model.path_at(index.row())
        if path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def _on_select_dups_only(self):
        self.table.clearSelection()
        sel = self.table.selectionModel()
        last_key = None
        first = True
        for row in range(self.model.rowCount()):
            key = self.model.group_key_at(row)
            if key != last_key:
                last_key = key
                first = True
                continue
            if first:
                first = False
                continue
            idx = self.model.index(row, 0)
            sel.select(idx, sel.SelectionFlag.Select | sel.SelectionFlag.Rows)
        n = len(sel.selectedRows())
        self.statusBar().showMessage(
            self.tr("{0}개 파일 선택됨 (각 그룹 첫 파일 제외)").format(n))

    def _on_show_in_folder(self):
        idx = self.table.currentIndex()
        if not idx.isValid():
            return
        path = self.model.path_at(idx.row())
        if path:
            parent = Path(path).parent
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(parent)))

    def _on_trash_selected(self):
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        if not rows:
            QMessageBox.information(
                self, self.tr("알림"), self.tr("삭제할 파일을 선택하세요."))
            return
        paths = [self.model.path_at(r) for r in rows]
        paths = [p for p in paths if p]
        if not paths:
            return
        total_b = 0
        for p in paths:
            try:
                total_b += Path(p).stat().st_size
            except OSError:
                pass
        dry = self.state.dry_run()
        action = self.tr("드라이런(시뮬레이션)") if dry else self.tr("휴지통 이동")
        ok = QMessageBox.question(
            self, self.tr("삭제 확인"),
            self.tr("{0}개 파일 ({1})을 {2} 하시겠습니까?").format(
                len(paths), _human(total_b), action,
            ),
        )
        if ok != QMessageBox.Yes:
            return
        self.btn_trash.setEnabled(False)
        self.progress.setValue(0)
        self.statusBar().showMessage(self.tr("{0} 진행 중...").format(action))
        self.trash_ctrl.start(
            paths, dry_run=dry,
            cache=None if dry else self.state.cache(),
        )

    def _on_trash_progress(self, idx: int, total: int, current: str):
        if total > 0:
            self.progress.setValue(int(100 * idx / total))
        name = Path(current).name if current else ""
        self.statusBar().showMessage(
            self.tr("삭제 {0}/{1} · {2}").format(idx, total, name))

    def _on_trash_done(self, succeeded, failed):
        self.btn_trash.setEnabled(True)
        self.progress.setValue(100)
        if self.state.dry_run():
            QMessageBox.information(
                self, self.tr("드라이런 완료"),
                self.tr("{0}개 파일이 휴지통으로 이동될 예정입니다.\n"
                        "(실제로는 이동되지 않음)").format(len(succeeded)),
            )
            self.statusBar().showMessage(
                self.tr("드라이런 완료 · {0}개").format(len(succeeded)))
            return
        if failed:
            preview = "\n".join(f"- {Path(p).name}: {e}" for p, e in failed[:8])
            more = (self.tr("\n... 외 {0}개").format(len(failed) - 8)
                    if len(failed) > 8 else "")
            QMessageBox.critical(
                self, self.tr("삭제 일부 실패"), f"{preview}{more}")

        succeeded_set = {str(Path(p)) for p in succeeded}
        new_groups: list[DuplicateGroup] = []
        for g in self._latest_groups:
            kept = [p for p in g.paths if str(Path(p)) not in succeeded_set]
            if len(kept) >= 2:
                new_groups.append(DuplicateGroup(key=g.key, paths=kept, size=g.size))
        self._latest_groups = new_groups
        self.model.set_groups(new_groups)

        self.statusBar().showMessage(
            self.tr("휴지통 이동 완료 · {0}개 (실패 {1}개)").format(
                len(succeeded), len(failed),
            )
        )

    def _on_trash_error(self, msg: str):
        self.btn_trash.setEnabled(True)
        self.progress.setValue(0)
        QMessageBox.critical(self, self.tr("삭제 오류"), msg)
        self.statusBar().showMessage(self.tr("오류: {0}").format(msg))

    def _on_open_settings(self):
        dlg = SettingsDialog(self.state, parent=self)
        dlg.exec()

    def _on_open_undo(self):
        dlg = UndoDialog(self.state, parent=self)
        dlg.exec()


def main() -> int:
    expose_cloud_placeholders()
    app = QApplication(sys.argv)
    app.setOrganizationName(ORG)
    app.setApplicationName(APP)

    from .i18n import install_translators
    app._translators = install_translators(app)

    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
