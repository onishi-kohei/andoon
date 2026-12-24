#!/bin/bash
# 見本データでアプリを起動し、各画面を撮る。落ちたら失敗にする。撮影だけの失敗では止めない。
set -uo pipefail
cd "$(dirname "$0")/.."
APP="build/Andoon.app/Contents/MacOS/Andoon"
mkdir -p build/screens
status=0
for page in notices review flows runs settings; do
  "$APP" --demo --page "$page" >"build/screens/$page.log" 2>&1 &
  pid=$!
  sleep 22  # 見本の投稿が届き、ワークフローが進むまで
  if ! kill -0 "$pid" 2>/dev/null; then
    echo "NG: $page の画面で終了しました"; tail -20 "build/screens/$page.log"; status=1; continue
  fi
  if ! grep -q "^windows: [1-9]" "build/screens/$page.log"; then
    echo "NG: $page でウィンドウが開いていません"; cat "build/screens/$page.log"; status=1
  fi
  osascript -e 'tell application "System Events" to set frontmost of (first process whose unix id is '"$pid"') to true' 2>/dev/null || true
  sleep 1
  screencapture -x "build/screens/$page.png" 2>/dev/null || echo "（$page は撮れませんでした）"
  kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null
done
ls -la build/screens
exit $status
