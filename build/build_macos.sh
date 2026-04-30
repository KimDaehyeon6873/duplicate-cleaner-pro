#!/usr/bin/env bash
# macOS 빌드 — PyInstaller + codesign + notarytool + create-dmg
#
# 사용법:
#   FRONTEND=qt build/build_macos.sh        # Qt 빌드 (.app + .dmg)
#   FRONTEND=tk build/build_macos.sh        # Tk 빌드
#   SIGN_IDENTITY="Developer ID Application: Your Name (TEAMID)" \
#     NOTARY_PROFILE=AC_NOTARY \
#     FRONTEND=qt build/build_macos.sh
#
# 사전요건:
#   - PyInstaller, create-dmg(brew install create-dmg)
#   - 사이닝/노타라이즈 시: Apple Developer ID Application 인증서 + 키체인,
#     `xcrun notarytool store-credentials AC_NOTARY` 1회 실행 필요

set -euo pipefail
cd "$(dirname "$0")/.."

FRONTEND="${FRONTEND:-qt}"
SIGN_IDENTITY="${SIGN_IDENTITY:-}"
NOTARY_PROFILE="${NOTARY_PROFILE:-}"

case "$FRONTEND" in
    qt) SPEC="build/dcp_qt.spec"; APP_NAME="DuplicateCleanerProQt" ;;
    tk) SPEC="build/dcp_tk.spec"; APP_NAME="DuplicateCleanerPro"   ;;
    *)  echo "FRONTEND must be 'qt' or 'tk'" >&2; exit 1 ;;
esac

if [[ -d translations ]]; then
    echo "==> compiling .qm files"
    bash scripts/lrelease.sh || echo "(lrelease optional, skipping)"
fi

echo "==> running PyInstaller ($SPEC)"
rm -rf "build/build_${FRONTEND}" "dist/${APP_NAME}.app"
pyinstaller --clean "$SPEC"

APP_PATH="dist/${APP_NAME}.app"
[[ -d "$APP_PATH" ]] || { echo "ERROR: $APP_PATH not produced"; exit 1; }

if [[ -n "$SIGN_IDENTITY" ]]; then
    echo "==> codesign (deep)"
    find "$APP_PATH" -name "*.dylib" -o -name "*.so" \
        | xargs -I {} codesign --force --options runtime --timestamp \
            --sign "$SIGN_IDENTITY" {}
    codesign --force --options runtime --timestamp --deep \
        --sign "$SIGN_IDENTITY" "$APP_PATH"
    codesign --verify --deep --strict --verbose=2 "$APP_PATH"
fi

DMG="dist/${APP_NAME}.dmg"
rm -f "$DMG"
if command -v create-dmg >/dev/null 2>&1; then
    echo "==> create-dmg"
    create-dmg \
        --volname "${APP_NAME}" \
        --window-size 600 400 \
        --icon-size 100 \
        --app-drop-link 450 200 \
        --icon "${APP_NAME}.app" 150 200 \
        "$DMG" "dist/" || true
else
    echo "==> hdiutil (create-dmg 미설치 fallback)"
    hdiutil create -volname "${APP_NAME}" -srcfolder "$APP_PATH" \
        -ov -format UDZO "$DMG"
fi

if [[ -n "$NOTARY_PROFILE" && -n "$SIGN_IDENTITY" ]]; then
    echo "==> notarytool submit (waiting...)"
    xcrun notarytool submit "$DMG" --keychain-profile "$NOTARY_PROFILE" --wait
    xcrun stapler staple "$DMG"
    xcrun stapler staple "$APP_PATH"
fi

echo
echo "==> Done. Artifacts:"
echo "    $APP_PATH"
echo "    $DMG"
