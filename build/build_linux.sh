#!/usr/bin/env bash
# Linux 빌드 — PyInstaller + AppImage 래퍼
#
# 사용법:
#   FRONTEND=qt build/build_linux.sh
#   FRONTEND=tk build/build_linux.sh
#
# 사전요건:
#   - PyInstaller, appimagetool (https://github.com/AppImage/appimagetool)
#   - Qt 빌드 시: linuxdeployqt 권장 (Qt dylib + 의존성 자동 수집)

set -euo pipefail
cd "$(dirname "$0")/.."

FRONTEND="${FRONTEND:-qt}"

case "$FRONTEND" in
    qt) SPEC="build/dcp_qt.spec"; APP_NAME="DuplicateCleanerProQt"; APP_LOWER="duplicate-cleaner-pro-qt" ;;
    tk) SPEC="build/dcp_tk.spec"; APP_NAME="DuplicateCleanerPro";   APP_LOWER="duplicate-cleaner-pro"   ;;
    *)  echo "FRONTEND must be 'qt' or 'tk'" >&2; exit 1 ;;
esac

if [[ -d translations ]]; then
    bash scripts/lrelease.sh || true
fi

echo "==> PyInstaller ($SPEC)"
rm -rf "build/build_${FRONTEND}" "dist/${APP_NAME}"
pyinstaller --clean "$SPEC"

APPDIR="dist/${APP_NAME}.AppDir"
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/bin"
cp -r "dist/${APP_NAME}/." "$APPDIR/usr/bin/"

cat > "$APPDIR/AppRun" <<EOF
#!/bin/bash
HERE="\$(dirname "\$(readlink -f "\${0}")")"
exec "\${HERE}/usr/bin/${APP_NAME}" "\$@"
EOF
chmod +x "$APPDIR/AppRun"

cat > "$APPDIR/${APP_LOWER}.desktop" <<EOF
[Desktop Entry]
Name=${APP_NAME}
Exec=${APP_NAME}
Icon=${APP_LOWER}
Type=Application
Categories=Utility;FileTools;
EOF

if [[ -f duplicate_cleaner.ico ]]; then
    cp duplicate_cleaner.ico "$APPDIR/${APP_LOWER}.png" || true
fi

if command -v appimagetool >/dev/null 2>&1; then
    echo "==> appimagetool"
    appimagetool "$APPDIR" "dist/${APP_NAME}-x86_64.AppImage"
    echo "==> Done: dist/${APP_NAME}-x86_64.AppImage"
else
    echo "appimagetool 미설치 — AppDir 생성에서 멈춤."
    echo "다운로드: https://github.com/AppImage/appimagetool/releases"
    echo "AppDir: $APPDIR"
fi
