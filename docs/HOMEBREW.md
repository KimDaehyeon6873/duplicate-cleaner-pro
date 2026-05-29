# Homebrew Cask 배포 전략

Duplicate Cleaner Pro는 macOS GUI 앱이므로 Homebrew 배포는 Formula보다 **Cask**가 적합합니다. 서명/노타라이즈 비용을 감당하지 않는 전제에서는 공식 `homebrew/cask` 등재보다 개인 tap을 운영하는 방식이 현실적입니다.

## 권장 모델

```bash
brew tap KimDaehyeon6873/tap
brew install --cask duplicate-cleaner-pro
brew install --cask duplicate-cleaner-pro-qt
```

- `duplicate-cleaner-pro`: Tk 프론트엔드. 기본/안정 배포용.
- `duplicate-cleaner-pro-qt`: Qt 프론트엔드. 대용량 결과 관리와 고급 UI용.

두 프론트엔드는 의존성, 앱 이름, LGPL 고려사항이 다르므로 cask도 분리합니다.

## 서명하지 않는 배포의 사용자 경험

서명하지 않은 앱도 개인 tap으로 배포할 수는 있지만, macOS Gatekeeper 경고는 피할 수 없습니다.

사용자는 최초 실행 시 다음 중 하나가 필요할 수 있습니다.

1. Finder에서 앱 우클릭 → 열기 → 확인.
2. 시스템 설정 → 개인정보 보호 및 보안 → 차단된 앱 열기 허용.

프로젝트는 사용자의 보안을 우회하지 않습니다. cask에서 quarantine을 강제로 제거하지 않고, README/Release notes와 cask `caveats`에서 unsigned 앱임을 명확히 고지합니다. 사용자가 `brew install --cask --no-quarantine ...`를 선택할 수는 있지만, 이는 Homebrew가 quarantine xattr을 붙이지 않게 할 뿐 Gatekeeper/노타라이즈 평가를 없애는 기능이 아닙니다.

## GitHub Release 산출물

현재 GitHub Actions는 tag push(`v*`) 때 macOS 산출물을 생성하고 Release에 업로드합니다.

- Tk:
  - `DuplicateCleanerPro.dmg`
  - `dcp-tk-macOS.app.zip`
  - `dcp-tk-macOS.sha256`
- Qt:
  - `DuplicateCleanerProQt.dmg`
  - `dcp-qt-macOS.app.zip`
  - `dcp-qt-macOS.sha256`

Cask에는 `.dmg`를 우선 사용합니다. DMG 생성이 실패한 경우 `.app.zip`을 fallback으로 사용할 수 있습니다.

## Tap repo 구조

별도 repo를 만듭니다.

```text
homebrew-tap/
  Casks/
    duplicate-cleaner-pro.rb
    duplicate-cleaner-pro-qt.rb
```

사용자는 `brew tap <owner>/tap`으로 등록합니다. Homebrew는 `homebrew-` prefix를 제거해서 `KimDaehyeon6873/homebrew-tap` repo를 `KimDaehyeon6873/tap`으로 사용할 수 있습니다.

## Tk cask

```ruby
cask "duplicate-cleaner-pro" do
  version "2.1.0"
  sha256 "ec72103a99901c143f568c34e9de5f7903238e49af7ff6c0ee2039192a1573f9"

  url "https://github.com/KimDaehyeon6873/duplicate-cleaner-pro/releases/download/v#{version}/DuplicateCleanerPro.dmg",
      verified: "github.com/KimDaehyeon6873/duplicate-cleaner-pro/"
  name "Duplicate Cleaner Pro"
  desc "Local-first duplicate file cleaner"
  homepage "https://github.com/KimDaehyeon6873/duplicate-cleaner-pro"

  livecheck do
    url :url
    strategy :github_latest
  end

  app "DuplicateCleanerPro.app"

  caveats <<~EOS
    #{token} is not signed or notarized. On first launch macOS may block it.
    To run it, right-click the app in /Applications, choose Open, and confirm;
    or use System Settings → Privacy & Security → Open Anyway after a blocked launch.
    Each update may re-trigger this prompt.
  EOS

  zap trash: [
    "~/.DuplicateCleanerPro/settings.json",
    "~/.DuplicateCleanerPro/app.log",
    "~/Library/Preferences/dev.bookend.duplicatecleanerpro.plist",
  ]
end
```

## Qt cask

```ruby
cask "duplicate-cleaner-pro-qt" do
  version "2.1.0"
  sha256 "a43b9b0aaff4083f9f945493edbbe2e6c1b7e79d584e0b593baa8061682c1154"

  url "https://github.com/KimDaehyeon6873/duplicate-cleaner-pro/releases/download/v#{version}/DuplicateCleanerProQt.dmg",
      verified: "github.com/KimDaehyeon6873/duplicate-cleaner-pro/"
  name "Duplicate Cleaner Pro Qt"
  desc "Qt frontend for Duplicate Cleaner Pro"
  homepage "https://github.com/KimDaehyeon6873/duplicate-cleaner-pro"

  livecheck do
    url :url
    strategy :github_latest
  end

  app "DuplicateCleanerProQt.app"

  caveats <<~EOS
    #{token} is not signed or notarized. On first launch macOS may block it.
    To run it, right-click the app in /Applications, choose Open, and confirm;
    or use System Settings → Privacy & Security → Open Anyway after a blocked launch.
    Each update may re-trigger this prompt.
  EOS

  zap trash: [
    "~/.DuplicateCleanerPro/hash_cache.sqlite3",
    "~/Library/Preferences/dev.bookend.duplicatecleanerproqt.plist",
  ]
end
```

위 cask 파일들은 현재 `v2.1.0` 릴리즈 기준으로 tap에 그대로 복사할 수 있습니다. 다음 릴리즈부터는 새 tag와 DMG checksum에 맞게 `version`과 `sha256`을 갱신해야 합니다.

`zap`은 사용자가 `brew uninstall --zap --cask ...`를 실행할 때만 적용됩니다. 해시 캐시에는 Undo 기록도 들어 있으므로, 기본 uninstall에서는 삭제하지 않고 `zap`에만 둡니다.

## 릴리즈 때 cask 갱신 절차

1. 앱 repo에서 tag 생성:

```bash
git tag v2.1.0
git push origin v2.1.0
```

2. GitHub Release workflow 완료 대기.
3. Release의 `.sha256` 파일 또는 로컬 `shasum`으로 DMG checksum 확인:

```bash
shasum -a 256 DuplicateCleanerPro.dmg
shasum -a 256 DuplicateCleanerProQt.dmg
```

4. `homebrew-tap` repo의 cask 파일에서 `version`, `sha256` 갱신.
5. 로컬 검증:

```bash
brew audit --cask --new Casks/duplicate-cleaner-pro.rb
brew install --cask ./Casks/duplicate-cleaner-pro.rb
brew uninstall --cask duplicate-cleaner-pro
```

## 자동화 가능 범위

무료로 자동화 가능한 것:

- tag push 시 GitHub Release 생성
- macOS DMG/ZIP 생성
- SHA256 생성
- 별도 `homebrew-tap` repo에 cask 파일 자동 PR 생성

돈이 필요한 것:

- Apple Developer ID 서명
- notarization
- Windows code signing

따라서 당장은 **unsigned cask + 명확한 Gatekeeper 안내 + 개인 tap**으로 시작하고, 사용자가 생긴 뒤 서명 비용을 검토합니다.
