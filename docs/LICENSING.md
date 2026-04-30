# LGPL Compliance Checklist

본 문서는 Duplicate Cleaner Pro Qt 빌드(`qt/`)의 LGPLv3 의무를 정리합니다. Tk 빌드(`duplicate_cleaner_pro.py`)는 영향 없음 (Tkinter는 PSF License).

## 1. 본 프로젝트 라이선스

- **Duplicate Cleaner Pro 코어 (`dcp_core.py`, `qt/`, `duplicate_cleaner_pro.py`)**: MIT (LICENSE 파일 참조)
- 본 코드 자체는 MIT로 자유롭게 사용/수정/배포 가능

## 2. 제3자 라이브러리

| 라이브러리 | 라이선스 | dedup 빌드 영향 |
|---|---|---|
| Python 표준 라이브러리 | PSF | 없음 |
| `xxhash` | BSD-2 | 없음 |
| `blake3` | CC0 / Apache-2 | 없음 |
| `send2trash` | BSD-3 | 없음 |
| `imagehash` | BSD-2 | 없음 (옵션) |
| `Pillow` | HPND (MIT-like) | 없음 (옵션) |
| `sv-ttk` | MIT | 없음 |
| `darkdetect` | BSD-3 | 없음 |
| **`PySide6` / Qt 6.x** | **LGPLv3 / Commercial** | **Qt 빌드 시 의무 발생** |

## 3. PySide6 / Qt LGPLv3 의무 (Qt 빌드 한정)

LGPL은 사용자가 **Qt 라이브러리를 자기 빌드로 교체할 수 있어야** 합니다. 본 빌드 구성으로 자동 충족:

### ✅ 충족 항목 (자동)

1. **동적 링크**: `pyside6-deploy --mode standalone` 또는 PyInstaller `--onedir`로 빌드 → PySide6/Qt 라이브러리는 `.dylib`/`.dll`/`.so` 형태로 번들. 사용자가 자체 빌드한 Qt로 교체 가능.
2. **Qt 소스 변조 없음**: 본 프로젝트는 Qt를 수정하지 않고 그대로 사용. → Qt 소스 코드 재배포 의무 없음 (수정한 부분만 의무).

### ✅ 충족 필요 (배포자 책임)

3. **About 다이얼로그/README에 라이선스 고지** — 다음 텍스트 포함:
   > This product uses Qt under the LGPLv3 license. The Qt source code can be obtained from https://www.qt.io/. Pursuant to LGPLv3, we provide the means to relink the application against modified versions of Qt.
4. **LGPLv3 사본 동봉** — 배포 패키지(`.dmg`/`.exe`/`.AppImage`)에 `LGPL-3.0.txt` 포함
5. **재링크 가이드** — 사용자가 dylib/dll 교체 방법 안내 (단순히 dist 디렉터리 안의 `*.dylib`/`Qt6*.dll` 교체 또는 `--onedir`이면 소스 추출 + relink 가이드 링크)

### ❌ 회피 사항

- `pyside6-deploy --mode onefile` (Nuitka onefile)은 LGPL 컴플라이언스 어렵다 — 사용자가 단일 실행파일 안의 Qt를 교체할 수 없음. **상업 클로즈드 소스 배포는 `standalone` 모드 권장**. (Qt Forum #154468 토론)
- Qt Charts, Qt 3D 등 일부 모듈은 GPL/Commercial로 LGPL 아님 — 본 프로젝트는 Qt Core/Widgets/Gui만 사용 → 영향 없음

## 4. 클로즈드 소스 배포 가능 여부

✅ **가능**. LGPL은 본 앱 코드를 비공개로 둘 수 있습니다. GPL 아님. 의무는 Qt 라이브러리에 한정.

## 5. 체크리스트 (배포 전)

- [ ] About 다이얼로그에 Qt LGPL 고지 표시 (Qt 빌드 한정)
- [ ] 배포 패키지에 `LGPL-3.0.txt` 포함
- [ ] README에 third-party licenses 섹션
- [ ] `pyside6-deploy` 사용 시 `--mode standalone` (onefile 회피)
- [ ] PyInstaller 사용 시 `--onedir` (기본값)
- [ ] Qt 소스 변조 안 함을 확인
- [ ] 사용한 Qt 모듈이 LGPL 범위인지 확인 (Qt Charts/3D 등 GPL-only 회피)

## 6. 참고 자료

- [Qt for Python Licensing](https://doc.qt.io/qtforpython-6/licenses.html)
- [Qt Licensing Overview](https://doc.qt.io/qt-6/licensing.html)
- [LGPL FAQ](https://www.gnu.org/licenses/lgpl-faq.html)
- [Qt Forum: Onefile vs LGPL](https://forum.qt.io/topic/154468/)

## 7. 면책

본 문서는 안내일 뿐 법적 자문이 아닙니다. 상업 배포 시 변호사 검토 권장.
