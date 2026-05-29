"""QAbstractTableModel adapter for dcp_core.DuplicateGroup list.

가상화 테이블 모델 — `QTableView`가 보이는 행만 paint 호출. 100K+ 행도 부드럽게.
필요시 canFetchMore/fetchMore 패턴으로 점진적 로딩 추가 가능 (현재는 set_groups
한 번에 일괄 로딩, 메모리에 모두 보유).
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt

from dcp_core import DuplicateGroup


class DuplicateModel(QAbstractTableModel):
    HEADERS = ("대표 파일명", "경로", "크기 (MB)", "그룹")

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: list[tuple[str, str, str, str]] = []
        self._group_keys: list[str] = []

    def set_groups(self, groups: list[DuplicateGroup]) -> None:
        self.beginResetModel()
        self._rows = []
        self._group_keys = []
        for g in groups:
            short = g.key[:12] if not g.key.startswith("phash:") else g.key[:18]
            sz_mb = f"{g.size / 1024 / 1024:,.2f}"
            for p in g.paths:
                self._rows.append((Path(p).name, p, sz_mb, short))
                self._group_keys.append(g.key)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return len(self.HEADERS)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        if role == Qt.DisplayRole:
            return self._rows[index.row()][index.column()]
        if role == Qt.TextAlignmentRole and index.column() == 2:
            return Qt.AlignRight | Qt.AlignVCenter
        return None

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return self.HEADERS[section]
        return None

    def path_at(self, row: int) -> str | None:
        if 0 <= row < len(self._rows):
            return self._rows[row][1]
        return None

    def group_key_at(self, row: int) -> str | None:
        if 0 <= row < len(self._group_keys):
            return self._group_keys[row]
        return None
