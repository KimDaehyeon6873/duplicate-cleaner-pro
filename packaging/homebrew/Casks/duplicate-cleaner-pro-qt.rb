# Current cask: copy into the Homebrew tap for the packaged release.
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
