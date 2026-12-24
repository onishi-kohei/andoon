#!/bin/bash
# このMacで「Andoon.app」を作り、自分の「アプリケーション」に入れる（管理者権限は不要）
set -euo pipefail
[ "$(uname)" = Darwin ] || { echo "Mac で実行してください"; exit 1; }
cd "$(dirname "$0")"
[ "$(sw_vers -productVersion | cut -d. -f1)" -ge 13 ] || { echo "macOS 13 以上が必要です"; exit 1; }
xcrun --find swiftc >/dev/null 2>&1 || { echo "先に xcode-select --install を実行してください"; exit 1; }
/usr/bin/python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' || { echo "xcode-select --install でコマンドラインツールを新しくしてください"; exit 1; }

DEST="$HOME/Applications/Andoon.app"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
APP="$WORK/Andoon.app"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources/python" "$HOME/Applications"

echo "作っています…"
xcrun swiftc -O -parse-as-library -swift-version 5 -target "$(uname -m)-apple-macos13.0" \
  -o "$APP/Contents/MacOS/Andoon" macos/Backend.swift macos/App.swift
cp macos/Info.plist "$APP/Contents/Info.plist"
cp macos/AppIcon.icns "$APP/Contents/Resources/"
cp -R andoon "$APP/Contents/Resources/python/"
find "$APP" -name __pycache__ -prune -exec rm -rf {} +
xattr -cr "$APP"
codesign --force --sign - "$APP"

if [ -n "${BUILD_ONLY:-}" ]; then  # 自動チェック用: 作るだけで、入れない
  rm -rf build && mkdir build && ditto "$APP" "build/Andoon.app"
  echo "できました: build/Andoon.app"
  exit 0
fi

if pgrep -x Andoon >/dev/null; then
  osascript -e 'tell application id "local.andoon" to quit' >/dev/null 2>&1 || true
  sleep 2
fi
rm -rf "$DEST"
ditto "$APP" "$DEST"
echo "できました: $DEST"
open "$DEST"
