# Duplicate Cleaner Pro

> 로컬에서만 동작하는 고성능 중복 파일 정리 도구. Tk 안정 프론트엔드와 Qt 고급 프론트엔드를 제공하며, 정확한 바이트 중복 탐지와 이미지 PHash 기반 시각적 중복 탐지를 함께 지원합니다.

[![Build](https://github.com/KimDaehyeon6873/duplicate-cleaner-pro/actions/workflows/build.yml/badge.svg)](https://github.com/KimDaehyeon6873/duplicate-cleaner-pro/actions/workflows/build.yml)

## 핵심 요약

Duplicate Cleaner Pro는 대용량 폴더를 안전하게 스캔해서 같은 파일을 찾아내고, 삭제 대신 운영체제 휴지통으로 이동시키는 데 집중한 데스크톱 앱입니다. 모든 처리는 로컬 디스크와 로컬 SQLite 캐시에서 끝나며, 텔레메트리·크래시 리포트·자동 업데이트 체크 같은 외부 전송 기능은 없습니다.

- **정확한 중복 탐지**: 파일 크기 → 64KB prefix hash → full hash 순서로 후보를 좁혀 불필요한 전체 파일 읽기를 줄입니다.
- **시각적 이미지 중복 탐지**: `imagehash`/`Pillow`가 설치되어 있으면 PHash로 리사이즈·재압축·EXIF 차이만 있는 사진까지 묶을 수 있습니다.
- **대용량 친화 성능**: SQLite WAL 해시 캐시, 재사용 가능한 `ProcessPoolExecutor`, bounded Future 제출로 수십만 파일에서도 메모리 폭증을 피합니다.
- **안전 우선 삭제**: 보호 경로 차단, OneDrive/iCloud/Dropbox placeholder skip, dry-run, `send2trash`, 성공한 휴지통 이동만 Undo 큐에 기록합니다.
- **두 가지 UI**: 가벼운 Tk 프론트엔드와 100K+ 행 가상화 테이블을 갖춘 PySide6 Qt 프론트엔드를 선택할 수 있습니다.

## 빠른 시작

### 1. 소스에서 실행

```bash
git clone https://github.com/KimDaehyeon6873/duplicate-cleaner-pro
cd duplicate-cleaner-pro

# Tk 프론트엔드: 안정적이고 가벼운 기본 GUI
pip install -e '.[fast,perceptual]'
python duplicate_cleaner_pro.py

# Qt 프론트엔드: 가상화 테이블, QSettings, 다크/라이트/시스템 테마
pip install -e '.[fast,perceptual,qt]'
duplicate-cleaner-pro-qt
```

`requirements.txt`는 더 이상 사용하지 않습니다. 의존성은 `pyproject.toml`의 extras로 관리합니다.

### 2. uv 사용

```bash
# 개발/테스트 의존성까지 설치
uv sync --extra fast --extra perceptual --extra dev

# Tk 실행
uv run python duplicate_cleaner_pro.py

# Qt 실행
uv sync --extra fast --extra perceptual --extra qt --extra dev
uv run duplicate-cleaner-pro-qt
```

### 3. 바이너리 배포본

GitHub Releases에 빌드 아티팩트를 올릴 때의 목표 형식은 다음과 같습니다.

- macOS: `.dmg`
- Windows: `.exe` 또는 onedir 배포 폴더
- Linux: `.tar.gz` onedir 아카이브. AppImage는 검증된 `appimagetool`을 사용할 때만 수동/별도 배포

Qt 빌드는 LGPL 요구사항 때문에 기본적으로 사용자가 Qt 동적 라이브러리를 교체할 수 있는 onedir/standalone 형태를 권장합니다. 자세한 내용은 [docs/LICENSING.md](docs/LICENSING.md)를 참고하세요.

### 4. Homebrew Cask

서명/노타라이즈 비용 없이 시작하는 배포는 공식 Homebrew Cask가 아니라 개인 tap을 권장합니다. 예시 cask는 `packaging/homebrew/Casks/`에 있으며, 운용 가이드는 [docs/HOMEBREW.md](docs/HOMEBREW.md)에 있습니다. unsigned 앱이므로 최초 실행 시 macOS Gatekeeper 경고가 표시될 수 있습니다.

```bash
brew tap KimDaehyeon6873/tap
brew install --cask duplicate-cleaner-pro
# 또는 Qt 프론트엔드
brew install --cask duplicate-cleaner-pro-qt
```

## 기능 상세

### 스캔 파이프라인

1. **파일 열거**
   - `os.scandir` 기반 명시적 스택 walker로 중복 `stat()` 호출을 줄입니다.
   - 사용자 지정 제외 폴더, 확장자 필터, 최소/최대 크기 필터를 적용합니다.
   - Windows junction/symlink/reparse point, cloud placeholder, 시스템 메타데이터 파일을 안전 정책에 따라 건너뜁니다.

2. **크기 bucket**
   - 같은 크기 파일만 중복 후보가 될 수 있으므로 파일 크기로 1차 그룹을 만듭니다.
   - 크기가 유일한 파일은 해시 계산 없이 바로 제외됩니다.

3. **prefix hash**
   - 후보가 많은 큰 파일에 대해 앞 64KB만 먼저 해시합니다.
   - prefix가 다른 파일은 full hash를 읽지 않아 I/O를 줄입니다.

4. **full hash**
   - 최종 후보만 전체 파일 해시를 계산합니다.
   - 기본 해시는 dedup 목적에 충분히 빠른 `xxh3_128`입니다.
   - `fast` extra 설치 시 `blake3` 옵션도 사용할 수 있고, 필요하면 SHA-256도 선택할 수 있습니다.

5. **결과 그룹화**
   - 같은 full hash를 가진 파일을 `DuplicateGroup`으로 묶습니다.
   - 하드링크/동일 inode 정책을 고려해 같은 물리 파일을 중복 삭제 후보로 오해하지 않도록 처리합니다.

### PHash 이미지 중복

`perceptual` extra를 설치하면 이미지 PHash 모드를 사용할 수 있습니다.

```bash
pip install -e '.[perceptual]'
```

- `imagehash` + `Pillow`로 이미지별 perceptual hash를 계산합니다.
- 해밍 거리 threshold 이내인 이미지를 유사 이미지로 묶습니다.
- 현재 core hotspot 개선으로 O(n²) 전체 pairwise 비교 대신 BK-tree + union-find 클러스터링을 사용합니다.
- 결과 키는 기존 UI 계약과 호환되도록 `phash:` prefix 형식을 유지합니다.

### 캐시와 병렬 처리

- 해시 캐시는 `~/.DuplicateCleanerPro/hash_cache.sqlite3`에 저장됩니다.
- SQLite WAL 모드를 사용해 반복 스캔에서 이전 `(path, size, mtime, ino, dev, algo)` 결과를 재사용합니다.
- Tk/Qt 워커는 `ProcessPoolExecutor`를 재사용해 스캔마다 프로세스를 다시 만들지 않습니다.
- prefix/full hash 작업은 `workers * 4` 수준의 sliding window로 제출되어 파일 수만큼 Future를 한꺼번에 쌓지 않습니다.
- 취소 신호를 주기적으로 확인해 긴 스캔도 중단 요청에 빠르게 반응하도록 설계되어 있습니다.

## 안전 모델

Duplicate Cleaner Pro의 기본 원칙은 “삭제하지 말고, 먼저 안전하게 확인하고, 되돌릴 수 있게 하자”입니다.

### 보호 경로

`ProtectedPaths`는 플랫폼별 위험 경로를 기본 차단합니다.

- macOS: `/System`, TCC 보호 경로, Mail/Messages 등 사용자 데이터가 민감한 위치
- Windows: `%WINDIR%`, `%PROGRAMFILES%`, `Recovery`, `System Volume Information`, junction/reparse 위험 경로
- Linux: `/proc`, `/sys`, `/dev`, `/boot`, `/etc`, `/usr` 등 시스템 경로

전체 드라이브 스캔은 보호 경로 프리뷰, dry-run 권장, 명시적 동의 같은 안전 장치를 거쳐야 합니다.

### Cloud placeholder 차단

Windows cloud storage는 online-only 파일을 일반 파일처럼 열면 OneDrive/iCloud/Dropbox가 자동 다운로드를 시작할 수 있습니다. 이 앱은 프로세스 시작 시 placeholder 노출 모드를 켜고, `RECALL_ON_*`, `OFFLINE`, `REPARSE_POINT` 같은 속성을 검사해 placeholder 파일과 디렉터리를 자동 skip합니다.

### 휴지통과 Undo

- 실제 영구 삭제 대신 `send2trash`로 OS 휴지통에 보냅니다.
- dry-run 모드에서는 삭제 후보만 계산하고 파일을 이동하지 않습니다.
- Undo 기록은 휴지통 이동이 실제로 성공한 항목만 `undo_queue`에 저장합니다. 이 동작은 success-only Undo recording으로, 부분 실패가 있어도 성공 항목과 Undo 기록이 일치하게 합니다.
- 실패한 파일은 Undo 큐에 남기지 않아 “복원할 수 없는 항목이 복원 가능하다고 보이는” 상태를 피합니다.

## UI 선택 가이드

| 항목 | Tk 프론트엔드 | Qt 프론트엔드 |
|---|---|---|
| 실행 | `python duplicate_cleaner_pro.py` 또는 `duplicate-cleaner-pro` | `duplicate-cleaner-pro-qt` 또는 `python duplicate_cleaner_qt.py` |
| 장점 | 가볍고 안정적, 표준 라이브러리 기반 GUI | 100K+ 행 가상화, QThread/Signal, QSettings, 고급 테이블 UX |
| 결과 테이블 | Tk Treeview 기반 | `QAbstractTableModel` 기반 가상화 |
| 드래그앤드롭 | 기본 워크플로는 버튼 중심 | 폴더 패널 드래그앤드롭 지원 |
| 테마 | `sv-ttk`, `darkdetect` 기반 system/light/dark | Qt ColorScheme 기반 system/light/dark |
| 설정 저장 | JSON/로컬 파일 | OS별 QSettings |
| 키보드 중심 사용 | 기본 단축키 중심 | `Ctrl+R`, `Ctrl+.`, `Ctrl+Backspace`, `Ctrl+,`, `Ctrl+H` |
| 권장 사용자 | 빠른 실행과 단순한 워크플로 | 대량 결과 관리, 고급 설정, 장기적 메인 UI |

## 설치 옵션

패키지 메타데이터의 기준은 `pyproject.toml`입니다. PyInstaller spec 파일은 프론트엔드별 배포 이름/번들 메타데이터를 따로 갖고 있으므로, 의존성·엔트리포인트·Python 버전 설명은 `pyproject.toml`을 정본으로 봅니다.

`pyproject.toml` 기준 extras는 다음과 같습니다.

| Extra | 포함 의존성 | 용도 |
|---|---|---|
| 기본 | `send2trash`, `xxhash`, `sv-ttk`, `darkdetect` | Tk 실행과 정확 중복 탐지 |
| `fast` | `blake3` | 선택 해시 알고리즘 |
| `perceptual` | `imagehash`, `Pillow` | PHash 이미지 유사 중복 |
| `qt` | `PySide6` | Qt 프론트엔드 |
| `dev` | `pytest`, `ruff` | 테스트와 린트 |
| `build` | `nuitka` | 향후 Nuitka 빌드 실험 |

권장 개발 설치:

```bash
pip install -e '.[fast,perceptual,qt,dev]'
```

## 개발 명령

```bash
# 테스트
uv run --extra dev pytest -q

# 린트
uv run --extra dev ruff check .

# 타입 체크: 현재 CI에서는 결과를 노출하지만 non-blocking으로 운영
uv run --with mypy mypy dcp_core.py qt/

# 핵심 파일 문법 확인
python -m py_compile dcp_core.py duplicate_cleaner_pro.py duplicate_cleaner_qt.py
```

현재 알려진 mypy baseline에는 일부 Windows 전용 `ctypes.WinDLL`/`ctypes.windll` 플랫폼 진단이 남아 있습니다. CI는 이를 표시하되 빌드를 막지는 않고, 테스트와 ruff를 더 강한 품질 게이트로 사용합니다.

## 빌드와 CI

GitHub Actions 워크플로는 `.github/workflows/build.yml`에 있습니다.

- `lint`: `ruff check .`, `mypy dcp_core.py qt/` (`continue-on-error: true`)
- `test`: Linux에서 `pip install -e '.[fast,perceptual,dev]'` 후 `pytest -q`
- `build`: Ubuntu/macOS/Windows × Qt/Tk matrix. 수동 실행(`workflow_dispatch`)에서는 `qt`, `tk`, `both` 중 하나만 선택할 수 있습니다.
- Qt 빌드는 `scripts/lrelease.sh`로 번역 파일 컴파일을 시도합니다. lrelease가 없으면 optional로 넘어갑니다.
- Linux/macOS smoke test는 `dcp_core` public API import와 Tk entrypoint AST parse를 확인합니다.
- 배포 산출물은 OS별로 자동 패키징합니다: macOS `.dmg` + `.app.zip`, Linux `.tar.gz`, Windows `.zip`. AppImage는 unpinned 외부 실행파일을 CI에서 받지 않기 위해 기본 자동 배포에서 제외합니다.
- 각 산출물은 SHA-256 checksum을 함께 생성하며, `v*` tag push에서는 GitHub Release에 자동 업로드합니다.

로컬 빌드 스크립트:

```bash
# Linux
FRONTEND=qt bash build/build_linux.sh
FRONTEND=tk bash build/build_linux.sh

# macOS
FRONTEND=qt bash build/build_macos.sh
FRONTEND=tk bash build/build_macos.sh

# Windows PowerShell
$env:FRONTEND = 'qt'; ./build/build_windows.ps1
$env:FRONTEND = 'tk'; ./build/build_windows.ps1
```

Qt 배포 시에는 [docs/LICENSING.md](docs/LICENSING.md)의 LGPL 체크리스트를 먼저 확인하세요.

## 개인정보와 데이터 보관

자세한 정책은 [docs/PRIVACY.md](docs/PRIVACY.md)에 있습니다. 요약하면 다음과 같습니다.

| 데이터 | 저장 위치 | 외부 전송 |
|---|---|---|
| 파일 경로/메타데이터 | 로컬 메모리 + SQLite | 없음 |
| 파일 해시 | `~/.DuplicateCleanerPro/hash_cache.sqlite3` | 없음 |
| PHash | 로컬 메모리 | 없음 |
| Undo 기록 | SQLite `undo_queue` | 없음 |
| 설정 | JSON 또는 OS별 QSettings | 없음 |
| 텔레메트리/크래시 리포트 | 수집하지 않음 | 없음 |

## 프로젝트 구조

```text
dcp_core.py                 # core scanner, hashing, cache, safety, trash/undo, PHash clustering
duplicate_cleaner_pro.py    # Tk frontend entrypoint
duplicate_cleaner_qt.py     # Qt compatibility entrypoint
qt/                         # PySide6 frontend package
  app.py                    # MainWindow and Qt application bootstrap
  workers.py                # QThread/Signal scan and trash controllers
  models.py                 # virtualized table model
  state.py                  # QSettings facade and ScanConfig builder
  dialogs.py                # settings, safety, undo dialogs
docs/                       # privacy and licensing notes
build/                      # PyInstaller specs and platform build scripts
scripts/                    # Qt Linguist helper scripts
tests/                      # core behavior, safety, cache, trash, perceptual tests
.github/workflows/build.yml # lint/test/build matrix
pyproject.toml              # package metadata, dependencies, extras, tool config
```

## 테스트 범위

테스트는 core 동작을 중심으로 구성되어 있습니다.

- 해시 캐시 회귀 테스트
- protected path safety 테스트
- trash/undo safety 테스트
- scan pipeline과 injected pool reuse 테스트
- PHash/BK-tree clustering 테스트
- OS별 marker (`windows`, `macos`, `linux`) 기반 플랫폼 테스트

실행:

```bash
uv run --extra dev pytest -q
```

## 트러블슈팅

| 증상 | 원인/해결 |
|---|---|
| `requirements.txt`를 찾을 수 없음 | 정상입니다. 이 프로젝트는 `pyproject.toml` extras로 전환되었습니다. `pip install -e '.[fast,perceptual]'`를 사용하세요. |
| PHash 기능이 비활성화됨 | `perceptual` extra가 필요합니다. `pip install -e '.[perceptual]'` 또는 전체 설치 `pip install -e '.[fast,perceptual,qt,dev]'`를 실행하세요. |
| Qt 실행 명령을 찾을 수 없음 | `qt` extra가 필요합니다. `pip install -e '.[qt]'` 또는 `pip install -e '.[fast,perceptual,qt]'`를 실행하세요. |
| macOS 전체 디스크 스캔 결과가 비어 있음 | Full Disk Access 권한이 필요할 수 있습니다. 시스템 설정의 개인정보 보호/보안에서 앱 또는 터미널에 권한을 부여하세요. |
| OneDrive 폴더 스캔에서 파일이 건너뛰어짐 | online-only placeholder를 의도적으로 skip합니다. 의도치 않은 대량 다운로드를 막기 위한 안전 장치입니다. |
| mypy가 Windows `ctypes.windll` 진단을 표시함 | 알려진 baseline입니다. CI에서도 표시하지만 현재는 non-blocking입니다. |

## 로드맵

- [x] core hotspot 개선: bounded executor submission, BK-tree PHash clustering, 성공 항목 기반 Undo 기록
- [x] `requirements.txt` 제거 후 `pyproject.toml` extras 중심 설치로 전환
- [ ] Safe-delete ledger 고도화: 휴지통 이동 전후 상태, 실패 원인, 복원 가능성 표시 강화
- [ ] Index-first incremental scan: 파일 시스템 변경분만 재스캔하는 인덱스 레이어
- [ ] Qt thumbnail delegate: PHash 결과를 시각적으로 비교하는 썸네일 컬럼
- [ ] mypy baseline 정리 후 CI blocking 전환
- [ ] Nuitka 빌드 옵션 검증
- [ ] Rust/PyO3 hot path 실험: Python UI/API 계약은 유지하고 해시/cluster 병목만 native화
- [ ] CLIP/OpenCLIP + FAISS 기반 의미적 이미지 dedup 실험

## 라이선스

본 프로젝트 코드는 MIT License입니다. Qt/PySide6를 포함하는 배포본은 LGPLv3 의무가 추가로 발생하므로 [docs/LICENSING.md](docs/LICENSING.md)를 확인하세요.

## 기여

버그 리포트, 성능 프로파일, 안전 정책 제안, UI 개선 제안 모두 환영합니다. 특히 대용량 사진 라이브러리, Windows cloud placeholder, macOS Full Disk Access, Linux AppImage 환경에서의 재현 가능한 리포트가 큰 도움이 됩니다.
