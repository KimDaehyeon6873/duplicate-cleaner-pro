"""i18n 로더. Qt Linguist `.qm` 파일을 locale에 따라 자동 적재.

워크플로:
  1. 코드의 사용자 노출 문자열을 `self.tr("...")` (또는 `QObject.tr`)로 마크업
  2. `scripts/lupdate.sh` 실행 → `translations/dcp_<lang>.ts` 갱신
  3. Qt Linguist에서 .ts 번역
  4. `scripts/lrelease.sh` 실행 → `.qm` 컴파일
  5. 앱 시작 시 `install_translators(app)` 호출 → 자동 적용

소스 언어: 한국어 (Korean). 기본 fallback: 한국어. 영어 번역은 `dcp_en.qm` 제공 시 자동 적용.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import QLocale, QTranslator, QLibraryInfo


_TRANSLATIONS_DIR = Path(__file__).resolve().parent.parent / "translations"


def install_translators(app, lang: Optional[str] = None) -> list[QTranslator]:
    """앱 + Qt 자체 번역 파일 적재. 반환된 리스트의 strong-ref가 살아있어야 함.

    lang None 이면 시스템 locale에서 자동 감지. 명시 시 e.g. "en", "ko".
    """
    keepers: list[QTranslator] = []

    if lang is None:
        loc = QLocale()
    else:
        loc = QLocale(lang)

    qt_dir = QLibraryInfo.path(QLibraryInfo.TranslationsPath)
    qt_tr = QTranslator(app)
    if qt_tr.load(loc, "qtbase", "_", qt_dir):
        app.installTranslator(qt_tr)
        keepers.append(qt_tr)

    app_tr = QTranslator(app)
    if app_tr.load(loc, "dcp", "_", str(_TRANSLATIONS_DIR)):
        app.installTranslator(app_tr)
        keepers.append(app_tr)

    return keepers


def available_locales() -> list[str]:
    """`translations/dcp_*.qm` 또는 `.ts` 에서 사용 가능 언어 추출."""
    if not _TRANSLATIONS_DIR.is_dir():
        return []
    out: set[str] = set()
    for ext in ("qm", "ts"):
        for f in _TRANSLATIONS_DIR.glob(f"dcp_*.{ext}"):
            stem = f.stem
            if stem.startswith("dcp_"):
                out.add(stem[len("dcp_"):])
    return sorted(out)
