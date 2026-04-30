from __future__ import annotations

import time
from typing import Optional

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QHeaderView, QLabel, QMessageBox,
    QPlainTextEdit, QPushButton, QTableView, QVBoxLayout,
)

from ..state import AppState


class _UndoBatchModel(QAbstractTableModel):
    HEADERS_KEYS = ("count", "ts", "batch_id")

    def __init__(self, batches, headers: tuple[str, str, str]):
        super().__init__()
        self._rows = batches
        self._headers = headers

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()):
        return 3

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
            return self._headers[section]
        return None

    def batch_id_at(self, row: int) -> Optional[str]:
        if 0 <= row < len(self._rows):
            return self._rows[row][0]
        return None


class UndoDialog(QDialog):
    def __init__(self, state: AppState, parent=None):
        super().__init__(parent)
        self.state = state
        self.setWindowTitle(self.tr("최근 삭제 기록"))
        self.resize(640, 480)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(self.tr("최근 삭제 작업 (휴지통에서 직접 복원하세요)")))

        try:
            batches = state.cache().list_recent_batches(limit=30)
        except Exception as e:
            QMessageBox.critical(
                self, self.tr("오류"),
                self.tr("Undo 기록 로드 실패: {0}").format(e),
            )
            batches = []

        headers = (self.tr("파일 수"), self.tr("시각"), self.tr("배치 ID"))
        self.model = _UndoBatchModel(batches, headers)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QTableView.SelectRows)
        self.table.setSelectionMode(QTableView.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        layout.addWidget(self.table)

        btn_view = QPushButton(self.tr("경로 보기"))
        btn_view.clicked.connect(self._on_view)
        btn_close = QPushButton(self.tr("닫기"))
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
            QMessageBox.critical(
                self, self.tr("오류"),
                self.tr("배치 조회 실패: {0}").format(e),
            )
            return
        sub = QDialog(self)
        sub.setWindowTitle(self.tr("Batch {0}").format(bid))
        sub.resize(800, 500)
        sl = QVBoxLayout(sub)
        text = QPlainTextEdit("\n".join(paths))
        text.setReadOnly(True)
        sl.addWidget(text)
        btn = QPushButton(self.tr("닫기"))
        btn.clicked.connect(sub.accept)
        sl.addWidget(btn)
        sub.exec()
