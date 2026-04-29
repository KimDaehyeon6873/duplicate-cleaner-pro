"""Duplicate Cleaner Pro Qt frontend (v3).

dcp_core.py 도메인 로직을 PySide6 UI에 연결하는 패키지. v3에서 풀 기능 완성:
설정/안전/Undo 다이얼로그, 비동기 휴지통, 풀드라이브 스캔, PHash 통합.

모듈 구조:
  state    — AppState (QSettings facade + ScanConfig 빌더 + 캐시 lifecycle)
  models   — DuplicateModel (QAbstractTableModel)
  workers  — ScanWorker/Controller, TrashWorker/Controller (signal/slot)
  dialogs  — SettingsDialog, FullDriveSafetyDialog, UndoDialog
  app      — MainWindow + main() 엔트리
"""
