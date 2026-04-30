# Duplicate Cleaner Pro

> 고성능·다중 플랫폼 중복 파일 정리 도구. **Tk** 프론트엔드(현 안정) 또는 **Qt** 프론트엔드(v3) 선택 가능.
> 100K+ 파일 가상화, OneDrive placeholder 자동 차단, PHash 시각적 dedup, 휴지통 + Undo, 드라이런.

[![Build](https://github.com/KimDaehyeon6873/duplicate-cleaner-pro/actions/workflows/build.yml/badge.svg)](https://github.com/KimDaehyeon6873/duplicate-cleaner-pro/actions/workflows/build.yml)

## ⚡ Quick Start

```bash
git clone https://github.com/KimDaehyeon6873/duplicate-cleaner-pro
cd duplicate-cleaner-pro

# 옵션 A — Tk 프론트엔드 (안정, 가벼움)
pip install -r requirements.txt
python duplicate_cleaner_pro.py

# 옵션 B — Qt 프론트엔드 (v3, 가상화 테이블 + 다크모드 + i18n)
pip install -e ".[qt]"
duplicate-cleaner-pro-qt
```

또는 빌드된 바이너리 [Releases](https://github.com/KimDaehyeon6873/duplicate-cleaner-pro/releases) 페이지에서:
- macOS: `.dmg` (서명·노타리이즈 완료)
- Windows: `.exe` 인스톨러
- Linux: `.AppImage`

## 📷 스크린샷

> 스크린샷/데모 GIF 위치 (TODO — 실제 빌드 후 추가):
> - `docs/screenshots/qt_dark.png` — Qt 다크모드
> - `docs/screenshots/tk_sv.png` — Tk + sv-ttk 다크
> - `docs/demo.gif` — 스캔 → 결과 → 휴지통 시연

## 📚 문서

- [LICENSING](docs/LICENSING.md) — LGPL 컴플라이언스 체크리스트 (Qt 빌드)
- [PRIVACY](docs/PRIVACY.md) — 개인정보 처리방침 (외부 전송 없음)
- [Changelog](#-발견된-문제점-및-업데이트-내역) — v1 → v3.2

---

## 🚀 상세 — 고성능 중복 파일 제거 프로그램 (Tk + Qt)

---

### **개요**

**Duplicate Cleaner Pro**는 Windows, macOS, Linux에서 동작하는 고성능 중복 파일 탐지 및 정리 도구입니다.
모든 파일을 바이트 단위로 정확히 비교하고, 안전하게 운영체제의 휴지통으로 이동시켜 복구가 가능하도록 설계되었습니다.
직관적인 GUI, 빠른 해시 계산(xxh3/BLAKE3/SHA-256), SQLite 캐시, 이미지 시각적 dedup(PHash), 보호 경로 화이트리스트, 드라이런 모드, OneDrive placeholder 자동 차단(v2.1), Reparse tag·드라이브 타입 정책·엄격 owner SID 검사(v2.2) 등 v2.2 신기능을 제공합니다.

---

## ✨ **주요 기능**

### 🚀 스캔 및 탐지

- **백그라운드 스캔**
  - UI 멈춤 없이 백그라운드에서 스캔 (진행률/취소 지원)
- **다중 스캔 모드**
  - **선택 폴더 스캔**: 지정 폴더 및 하위 폴더 전체 스캔  
  - **전체 드라이브 스캔(현재 비활성화)**: *시스템 보호/안정성상 UI·코드상 비활성화. 구조는 확장성과 병렬처리 최적화를 위해 구현되어 있으나, 실사용자는 접근할 수 없음*
- **고성능 해싱/병렬 처리**
  - BLAKE3(자동 감지) 또는 SHA-256, 다중 CPU 코어 활용  
  - 대량 파일을 효율적으로 처리
- **효율적 중복 판별**
  - 1차 파일 크기 필터 + 2차 해시 비교 (불필요 연산 최소화)
- **유연한 고급 필터링**
  - 파일 크기/확장자/제외 폴더(사용자 지정, OS별 기본값 제공)

### 📊 결과 및 관리 (Tkinter Treeview)

- **중복 파일 그룹화/정렬**: 대표 파일명 기준 그룹화, 다양한 정렬/검색/열기 기능
- **점진적 UI 업데이트**: 대량 스캔 시 결과를 실시간으로 반영
- **스마트 파일 선택/토글**: '첫 파일 제외 선택'/'전체 선택 해제' 토글
- **휴지통 이동 및 즉시 통계 갱신**
- **실시간 상태/진행률/통계 피드백**

### ⚙️ 사용자 정의 및 편의 기능

- **고급 설정 패널** (해시 알고리즘, 필터, 멀티프로세싱 코어 수, 로깅 등)
- **최초 실행 가이드, 상태 초기화, 창 자동 정렬**
- **트리뷰 및 전체 창 크기 자동 조정**
- **종료 시 확인**

---

## ❗️ **전체 드라이브 스캔 기능 안내**

> ⚠️ **중요:**
> 전체 드라이브(예: `C:\` 또는 `/`)를 대상으로 하는 스캔 기능은
> **시스템 파일/중요 폴더까지 접근하며, 예기치 않은 오류·데이터 손상 위험이 매우 큼**  
> 최종 공개/배포 버전에서는 **UI 및 코드 상에서 비활성화**되어 있습니다.
>
> **내부적으로는 대용량/다수 폴더 병렬 처리를 위한 Producer-Consumer, 멀티스레드·프로세스 구조까지 설계/구현되어 있습니다.  
> 추후, 보안·필터링 검증 후 확장될 수 있습니다.**

---

## 🛡️ **설계 및 안전에 대한 추가 설명**

- **단일 폴더 스캔**  
  내부적으로 해시 계산만 병렬 처리하여, 과도한 오버헤드 없이 빠른 속도를 보장
- **전체 드라이브/다중 폴더 병렬화**  
  Producer-Consumer(생산자-소비자) 패턴, 작업 큐 기반 병렬 처리를 설계하였으나  
  안전성 문제로 현 버전에서는 UI/실행 경로에서 차단
- **코드 및 구조적 설계**  
  확장성과 기술적 고민을 기록하기 위해 관련 코드는 소스 내에 주석과 함께 남겨두었습니다.

---

## 📦 **요구 사항**

- Python 3.10 이상 (v2부터)
- 필수: `send2trash`, `xxhash` (기본 해시), `sv-ttk` (다크/라이트 테마), `darkdetect` (system 다크모드 감지)
- 선택:
  - `blake3` — cryptographic 해시 옵션
  - `imagehash` + `Pillow` — 이미지 시각적 dedup (PHash)
  - `PySide6` — Qt 프론트엔드(`duplicate_cleaner_qt.py`, v3 스캐폴딩)

### 두 가지 UI 중 택일

```bash
# Tk 프론트엔드 (현재 production, sv-ttk 다크모드 지원)
pip install -r requirements.txt
python duplicate_cleaner_pro.py

# Qt 프론트엔드 (v3 스캐폴딩 — 가상화 테이블, 시스템 팔레트 자동)
pip install -e ".[qt]"
python duplicate_cleaner_qt.py
# 또는 install 시:
duplicate-cleaner-pro-qt
```

### uv (권장, 재현 빌드)

```bash
uv sync                     # Tk 기본
uv sync --extra qt          # Qt 프론트엔드 포함
uv run duplicate_cleaner_pro.py     # 또는 duplicate_cleaner_qt.py
```

---

## 🚧 **향후 추가 예정 기능**

* [x] **(v2)** 안전한 전체 드라이브 스캔 — 보호 경로 화이트리스트 + 드라이런 + macOS FDA 가이드
* [x] **(v2.3)** 다크모드 전환 — sv-ttk 통합
* [x] **(v3)** PySide6 가상화 테이블 + 풀 UI 마이그레이션 — `qt/` 패키지 풀 기능 완성
* [x] **(v3.1)** Qt Linguist i18n 프레임워크 (영/일 시작 번역)
* [x] **(v3.2)** PyInstaller spec + 빌드 스크립트 + macOS/Windows 사이닝 + GH Actions CI
* [ ] **(v3.3)** 썸네일 delegate (PHash 결과 시각 비교)
* [ ] **(v3.3)** Nuitka 빌드 옵션 (PyInstaller 대안, 시작속도 ↑)
* [ ] **(v4)** CLIP/OpenCLIP + FAISS 의미 기반 이미지 dedup
* [ ] **(v4)** 포맷-크로스 dedup (.docx ↔ .pdf ↔ .epub)

---

## ☠️ **발견된 문제점 및 업데이트 내역**

### v3.2 (2026/04/30) — 빌드 자동화 (PyInstaller + 코드사이닝 + CI)

크로스플랫폼 빌드 + 사이닝/노타라이즈 + GitHub Actions matrix CI.

**PyInstaller spec 파일**
* `build/dcp_qt.spec` — Qt 프론트엔드 (`--onedir`, LGPL 컴플라이언스 위해 동적 링크 유지). macOS `.app` BUNDLE에 NS*UsageDescription Info.plist 포함
* `build/dcp_tk.spec` — Tk 프론트엔드 (sv-ttk + darkdetect 포함, PySide6 제외)

**플랫폼별 빌드 스크립트**
* `build/build_macos.sh` — `FRONTEND=qt|tk` + 옵션 `SIGN_IDENTITY` + `NOTARY_PROFILE` 환경변수. PyInstaller → codesign --options=runtime --timestamp --deep → create-dmg(또는 hdiutil) → notarytool submit + stapler staple
* `build/build_windows.ps1` — `$env:FRONTEND` + 옵션 `$env:SIGN_THUMBPRINT`. PyInstaller → signtool sign /sha1 ... /tr timestamp /td SHA256
* `build/build_linux.sh` — PyInstaller → AppDir 구성 → appimagetool

**CI**
* `.github/workflows/build.yml` — Ubuntu/macOS/Windows × Qt/Tk = 6잡 matrix. 태그 푸시 또는 수동 디스패치 시 빌드, 아티팩트 14일 보관

**사이닝/노타라이즈 사전요건**
* macOS: Apple Developer ID Application 인증서 + `xcrun notarytool store-credentials AC_NOTARY` (1회)
* Windows: 현대 권장 = **Azure Trusted Signing** (월 ~$10, HSM 불필요). EV 인증서의 SmartScreen 즉시 우회는 2024년부로 폐지됨 — 평판 누적 전략 필요

### v3.1 (2026/04/30) — i18n 프레임워크 (Qt Linguist)

`tr()` 마크업의 점진적 적용을 위한 인프라 + 영/일 번역 시작.

* `qt/i18n.py` — `install_translators(app)`: `QLocale` 자동 감지 + Qt 자체(`qtbase_*.qm`) + 앱(`dcp_*.qm`) 번역 자동 적재. 반환 리스트 strong-ref 유지 필수(QT의 [악명 높은 GC 트랩](https://doc.qt.io/qt-6/qcoreapplication.html#installTranslator) — translator 객체가 GC되면 silent fail)
* `translations/dcp.pro` — Qt Linguist 프로젝트 (소스 = Korean, 타겟 = en/ja)
* `translations/dcp_en.ts` + `translations/dcp_ja.ts` — 시작 번역 (수십 개 핵심 문자열)
* `scripts/lupdate.sh` — `pyside6-lupdate translations/dcp.pro` 래퍼
* `scripts/lrelease.sh` — `.ts` → `.qm` 컴파일 일괄 처리
* `qt/app.py main()` — 앱 시작 시 `install_translators(app)` 호출, 결과를 `app._translators`에 보관(GC 방어)

**번역 워크플로**
```bash
# 코드 변경 후
./scripts/lupdate.sh                              # 새 문자열 추출
pyside6-linguist translations/dcp_en.ts          # Linguist GUI 번역
./scripts/lrelease.sh                             # .qm 컴파일
duplicate-cleaner-pro-qt                          # 자동 적용 확인
```

**범위 명시**: `tr()` 마크업이 코드 전반에 점진적으로 적용 중. 미마크업 문자열은 한국어로 표시. v3.1 시점에서 핵심 메뉴/버튼/상태바 위주.

### v3 (2026/04/29) — PySide6 풀 기능 (Phase 4B 완성)

`qt/` 패키지가 스캐폴딩 → **풀 기능 v3 GUI**로 완성. Tk 프론트엔드와 동등한 기능 + Qt 본연의 가상화/시그널/QSettings 이점 추가.

**아키텍처**
* `qt/state.py` — `AppState`: QSettings facade + `ScanConfig` 빌더 + `HashCache` lifecycle. 키 네임스페이스 (`scan/*`, `safety/*`, `ui/*`, `log/*`) 강제로 충돌 차단
* `qt/models.py` — `DuplicateModel(QAbstractTableModel)`: 가상화 (Qt가 보이는 행만 paint, 100K+ 행 OK)
* `qt/workers.py` — `ScanController` + `TrashController`: `QObject`+`QThread`+`Signal/Slot`. `_start_request` 시그널 indirection으로 cross-thread 호출 안전성 확보. `ProcessPoolExecutor` 재사용 + `_worker_init` initializer로 placeholder 노출 모드 자식 프로세스 전파
* `qt/dialogs.py` — `SettingsDialog`(5탭) + `FullDriveSafetyDialog`(FDA 검사) + `UndoDialog`(HashCache 배치 조회)
* `qt/app.py` — `MainWindow` 풀 와이어업

**v3 기능**
* 폴더 추가/제거 + **드래그앤드롭** 지원
* 일반 스캔 + **전체 드라이브 스캔** (안전 다이얼로그 + macOS FDA 사전 검사)
* 결과 가상화 테이블 (다중선택, 더블클릭 기본 앱 열기, "첫 파일 제외 선택")
* PHash 시각적 dedup 통합 (설정 토글)
* **휴지통 이동 비동기** (진행률 + 취소 + Undo 자동 기록)
* **드라이런 모드** (실제 삭제 없이 시뮬레이션)
* 풀드라이브 안전 다이얼로그 (보호 경로 미리보기 + 드라이런 권장 + 명시 동의 체크)
* 설정 5탭: 일반/필터링/안전/시각적/고급 (Tk 버전과 동등)
* 최근 삭제 다이얼로그: HashCache `undo_queue` 배치별 경로 조회
* `Qt.ColorScheme` 다크/라이트/시스템 토글
* `QSettings` 윈도우 geometry + 컬럼 폭 + 사용자 설정 영속화
* 키보드 단축키: Ctrl+R 스캔, Ctrl+. 취소, Ctrl+Backspace 휴지통, Ctrl+, 설정, Ctrl+H 최근 삭제

**미구현 (v3.x로 분리)**
* 한국어 .ts/.qm i18n 번역 파일 (Linguist 연결)
* 썸네일 delegate (PHash 결과 시각 비교)
* PyInstaller/Nuitka 빌드 + macOS 코드사이닝 자동화

**실행**
```bash
pip install -e ".[qt]"
duplicate-cleaner-pro-qt
# 또는
python duplicate_cleaner_qt.py
```

### v2.3 (2026/04/29) — Phase 4A: sv-ttk 다크/라이트 테마

* **sv-ttk 통합**: `set_theme("dark"/"light")` — 기존 ttk Treeview 그대로, Sun Valley 룩
* **`darkdetect` 자동 감지**: `theme="system"` 모드는 OS 다크모드 자동 추종
* **테마 토글 UI**: 설정 > 일반 > 테마 LabelFrame (system/light/dark)
* **알려진 sv-ttk 가로-stretch 버그 우회**: 테마 적용 후 `geometry(w x h)` 명시 재설정
* **JSON 영속화**: `theme` 키 추가, 다음 실행 시 복원
* 의존성 추가: `sv-ttk>=2.6.0`, `darkdetect>=0.8.0`

### v3 scaffold (2026/04/29) — Phase 4B 전작업: PySide6 패키지 골격

`qt/` 새 패키지 추가. **셸 + 패턴 검증** 수준 — 실제 풀 마이그레이션은 v3에서 완성:

* `qt/__init__.py` — 패키지 마커
* `qt/models.py` — `DuplicateModel(QAbstractTableModel)` — 가상화 테이블 (100K+ 행)
* `qt/workers.py` — `ScanWorker(QObject)` + `ScanController(QObject)` — `QThread` + Signal/Slot으로 `queue.Queue + after-poll` 패턴 대체. `_start_request` indirection 시그널로 cross-thread 호출 안전성 확보
* `qt/app.py` — `MainWindow(QMainWindow)` — 메뉴바 / 폴더 패널 / `QTableView` / 진행률 / 상태바, `Qt.ColorScheme` 다크모드 토글, `QSettings` 윈도우 geometry 영속화
* `duplicate_cleaner_qt.py` — 엔트리 스크립트 (`python duplicate_cleaner_qt.py` 또는 `pip install -e ".[qt]" && duplicate-cleaner-pro-qt`)
* pyproject.toml: `[project.optional-dependencies] qt = ["PySide6>=6.7.0"]`

**셸의 미구현 (v3에서 추가)**: 설정 다이얼로그, 휴지통 이동/Undo, PHash/strict_system 토글, 풀드라이브 안전 다이얼로그, i18n, 썸네일 delegate.

### v2.2 (2026/04/29) — Phase 3.2 Windows 정밀화 (Item 6-9)

* **KNOWNFOLDERID PRIMARY**: `SHGetKnownFolderPath` ctypes 직접 호출로 9개 시스템 폴더(Windows/System/SystemX86/Fonts/ProgramFiles/ProgramFilesX64/ProgramFilesX86/ProgramFilesCommon/ProgramData) 정식 해석. 환경변수 변조 위협 방어 — env var는 KNOWNFOLDERID 미해결 항목 fallback 한정
* **Reparse tag 정밀 감지**: `IO_REPARSE_TAG_*` 7개 상수 + `get_reparse_tag()` ctypes(`GetFileInformationByHandleEx(FileAttributeTagInfo)`) + `_is_name_surrogate()`(`tag & 0x20000000`) — junction/symlink/cloud placeholder 구분
* **Junction skip 보강**: walker가 디렉터리에 `FILE_ATTRIBUTE_REPARSE_POINT` 비트 + `not follow_symlinks`면 무조건 skip. Python `is_symlink()`이 NTFS junction을 놓치는 버전 대응 (`Documents and Settings` → `Users` 무한루프 방지)
* **Drive type 정책**: `DriveType` enum (FIXED/REMOTE/REMOVABLE/CDROM/RAMDISK) + `get_drive_type()` (`GetDriveTypeW`) + `is_safe_drive()`. 기본 정책: 네트워크/CD-ROM/RAM 디스크 자동 skip, USB는 사용자 토글
* **Owner SID strict 모드 (옵션)**: `is_system_owned()` — pywin32 `GetFileSecurity` 우선, ctypes (`advapi32.GetNamedSecurityInfoW`) fallback. SYSTEM/LocalService/NetworkService/BUILTIN\\Administrators/TrustedInstaller(S-1-5-80-*) 검출. 보호 경로 외부의 system-owned 파일 잡기. 비용 ~50µs/파일 → 기본 OFF
* **GUI 안전 탭**: '드라이브 타입 정책' + '엄격 모드' LabelFrame 추가 (3개 토글)

### v2.1 (2026/04/29) — Phase 3.1 Windows 안전 강화 (OneDrive 트랩 차단)

* **🔥 가장 중요한 변경 — `expose_cloud_placeholders()`**: 프로세스 시작 시 `RtlSetProcessPlaceholderCompatibilityMode(PHCM_EXPOSE_PLACEHOLDERS=2)` 호출. CPython bpo-39312에 따라 Python은 placeholder reparse point를 disguise 모드로 처리해 `RECALL_ON_*`/`OFFLINE`/`REPARSE_POINT` 비트가 마스킹됨 → dedup이 OneDrive online-only 파일을 일반 파일로 보고 hashing 시도 → cldflt.sys가 cloud provider에 hydrate 요청 → **모든 OneDrive 파일 강제 다운로드 + 디스크/네트워크 폭증**. 이 한 줄로 차단
* **Cloud placeholder 자동 skip**: `_is_cloud_placeholder(st)` — `RECALL_ON_DATA_ACCESS`/`RECALL_ON_OPEN`/`(OFFLINE+REPARSE)` 비트 검사. `iter_files`가 placeholder 파일/디렉터리 자동 가지치기
* **JUNK_BASENAMES**: 14개 OS 무관 deny list (`thumbs.db`/`desktop.ini`/`.DS_Store`/`pagefile.sys`/`hiberfil.sys`/`swapfile.sys` 등)
* **`_is_system_metadata_file`**: basename + Windows `SYSTEM+HIDDEN` 동시 비트 검사
* **워커 프로세스 전파**: `ProcessPoolExecutor(initializer=_worker_init)` — 자식 프로세스에서도 placeholder 모드 전환
* **Windows 시스템 경로 확장**: `Windows.old`/`$WINDOWS.~BT`/`$WINDOWS.~WS`/`$Windows.~Q`/`MSOCache`/`PerfLogs`/`PROGRAMW6432`/`COMMONPROGRAMFILES(X86)` 추가
* **Cloud user folders 보조**: OneDrive/iCloudDrive/Dropbox/Google Drive 사용자 루트 식별 (`_cloud_user_folders`)

### v2 (2026/04/29) — Phase 1+2+3 modernization

코어 dedup 엔진을 `dcp_core.py`로 분리. UI는 그대로 유지 + 신규 탭(안전, 시각적 dedup) 추가.

**Phase 1 — 즉효 성능**
* `xxh3_128` 기본 해시 (BLAKE3 대비 M-series Mac에서 ~20× 빠름; dedup엔 비암호 충분)
* SQLite WAL 캐시: `(path, size, mtime, ino, dev, algo)` → 두 번째 스캔 거의 무료
* `os.scandir` 명시적 스택 walker (rglob + 중복 stat() 제거)
* 헤더 프리픽스(64KB) 단축평가 → 큰 파일 후보군에서 풀 해시 회피
* `ProcessPoolExecutor` 재사용 (생성/해체 오버헤드 제거)
* `pyproject.toml` + `uv` 마이그레이션

**Phase 2 — 본질적 가치**
* 이미지 PHash 시각적 dedup (`imagehash`) — 재압축/리사이즈/EXIF만 다른 사진 검출
* 하드링크/심볼릭링크 inode 정책 (`(dev, ino)` 자동 dedup)
* 즉시 취소 반응 (`ScanCanceled` 예외 + `stop_evt` 주기 검사) — 측정 ~83ms
* 휴지통 이동 비동기 배치 + 진행률 콜백
* Undo 큐 (SQLite `undo_queue` 테이블, `최근 삭제` 메뉴)

**Phase 3 — 풀드라이브 스캔 부활**
* `ProtectedPaths` 화이트리스트:
  * macOS: `/System`, `~/Library/Mail`, `~/Library/Messages`, TCC 보호 경로 등
  * Windows: `%WINDIR%`, `%PROGRAMFILES%`, `Recovery`, `System Volume Information` 등
  * Linux: `/proc`, `/sys`, `/dev`, `/boot`, `/etc`, `/usr` 등
* 드라이런 모드 (시뮬레이션, 실제 삭제 없음)
* macOS Full Disk Access 사전 검사 + 안내 다이얼로그
* 명시적 동의 체크박스 + 첫 스캔 드라이런 권장

**버그픽스**
* macOS `/var → /private/var` 심볼릭 링크 정규화 불일치 (`realpath` 일원화)
* 트리뷰 매 청크 클리어/재삽입 깜빡임 (스캔 완료 시 1회 populate로 변경)
* 취소 신호 후에도 워커 폴더 끝까지 진행하던 문제

### 이전

* **2025/06/19**: 전체 드라이브 스캔 기능 비활성화 및 경고 강화, UI/코드/가이드 반영
* **2025/05/29**: C:\ 전체 탐색/삭제가 시스템에 치명적일 수 있음 → 사용자 지정 폴더 제한

---

## 📄 **라이선스**

MIT License

---

### 🙋‍♂️ **문의/기여**

* 기능 제안, 버그 리포트, 코드 리뷰 등은 언제든 환영합니다!
