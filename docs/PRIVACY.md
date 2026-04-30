# Privacy Policy / 개인정보 처리방침

> **요약: Duplicate Cleaner Pro는 어떠한 사용자 데이터도 외부로 전송하지 않습니다.**

## 데이터 수집 범위

본 앱이 액세스하는 모든 데이터는 **로컬 디스크에서만** 처리되며, 어떠한 네트워크 통신도 수행하지 않습니다.

| 항목 | 처리 위치 | 외부 전송 여부 |
|---|---|---|
| 사용자가 선택한 폴더의 파일 경로/메타데이터 | 로컬 메모리 + SQLite | ❌ |
| 파일 해시 (xxh3/BLAKE3/SHA-256) | 로컬 SQLite 캐시 (`~/.DuplicateCleanerPro/hash_cache.sqlite3`) | ❌ |
| 이미지 PHash (선택 모드) | 로컬 메모리 | ❌ |
| 휴지통 이동 기록 (Undo) | 로컬 SQLite (`undo_queue` 테이블) | ❌ |
| 사용자 설정 | macOS plist / Windows Registry / Linux INI (`QSettings`) 또는 JSON | ❌ |
| 윈도우 위치/크기 | 위와 동일 | ❌ |
| 텔레메트리/사용 통계 | **수집 안 함** | ❌ |
| 크래시 리포트 | **수집 안 함** | ❌ |
| 자동 업데이트 체크 | **수행 안 함** | ❌ |

## 네트워크 동작

본 앱은 **인터넷에 접속하지 않습니다**. 외부 통신이 발생하는 유일한 경로:

1. **OneDrive/iCloud/Dropbox placeholder** — Windows에서 cloud-tied 파일을 hashing하면 cloud provider가 자동으로 hydrate(다운로드)할 수 있음.  
   본 앱은 **placeholder를 자동 감지하고 skip**(`expose_cloud_placeholders` + `_is_cloud_placeholder`)하여 의도치 않은 다운로드를 방지합니다.

## 휴지통 이동의 역방향

- "휴지통 이동" 액션은 OS의 표준 휴지통(`send2trash`)을 사용. 영구 삭제 아닙니다.
- 사용자가 직접 휴지통에서 복원 가능.
- 본 앱의 `undo_queue` 테이블은 어떤 파일을 휴지통으로 보냈는지 **로컬 기록만** 합니다 (외부 백업/전송 없음).

## 데이터 보관 위치 (사용자가 직접 삭제 가능)

| 경로 | 내용 |
|---|---|
| `~/.DuplicateCleanerPro/hash_cache.sqlite3` | 해시 캐시 + Undo 기록 (Tk/Qt 공통) |
| `~/.DuplicateCleanerPro/settings.json` | Tk 빌드 설정 (선택적) |
| `~/.DuplicateCleanerPro/app.log` | 로그 (사용자가 활성화 시) |
| `~/Library/Preferences/com.DuplicateCleanerPro.*.plist` (macOS) | Qt 빌드 `QSettings` |
| `HKEY_CURRENT_USER\Software\DuplicateCleanerPro` (Windows) | Qt 빌드 `QSettings` |
| `~/.config/DuplicateCleanerPro/*.conf` (Linux) | Qt 빌드 `QSettings` |

위 모든 파일은 사용자가 임의로 삭제 가능. 캐시 정리는 메뉴 → 고급 설정 → "해시 캐시 비우기" 또는 직접 파일 삭제.

## 권한 요청

| 권한 | 용도 |
|---|---|
| 파일 시스템 read | 사용자가 명시 선택한 폴더 스캔 |
| 파일 시스템 write | 휴지통 이동만. 다른 위치 쓰기 안 함 (단, 캐시 디렉터리 제외) |
| macOS Full Disk Access | 풀드라이브 스캔 시 시스템 보호 폴더 접근 (사용자 명시 동의 후) |
| 네트워크 | **요청 안 함** |
| 카메라/마이크/위치 | **요청 안 함** |

## 변경 이력

- 2026-04-30: 본 정책 작성. v1.0.

## 문의

GitHub Issues: https://github.com/KimDaehyeon6873/duplicate-cleaner-pro/issues
