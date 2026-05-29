# Current cask: copy into the Homebrew tap for the packaged release.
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
