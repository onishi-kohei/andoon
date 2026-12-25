#!/bin/bash
# 見本データでアプリを起動し、各画面と編集画面を撮る。落ちたら失敗にする。撮影だけの失敗では止めない。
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

# 編集画面（見本データのワークフローを開いた状態で起動する。開くだけで、保存も削除もしない）。
# アプリが「editor: ok ID …」を書くのは、編集画面が実際に出たあと。待つだけにせず、その行で確かめる。
#   名前:ワークフローのID:選んでおく場所（なければ空）:場所の選択肢をなくすなら none:開いたあとに選ぶ別のきっかけ（なければ空）
#   editor-github-kinds は種類の多いきっかけ（ボタンが1行に収まるか）、editor-no-places は設定に受け取る場所が1つもないときの案内、
#   editor-switched はきっかけを切り替えて場所の選択が外れたときの表示、editor-manual は「自分で始める」を選んだところ
for shot in "editor-slack-places:t-slack-mention:C1:" "editor-slack-reply:t-slack-canned::" \
            "editor-github-kinds:t-github-review::" "editor-no-places:t-slack-mention::none" \
            "editor-switched:t-slack-mention:C1::github.notification" \
            "editor-manual:t-slack-mention:::manual"; do
  IFS=: read -r name id place none switch <<<"$shot"
  log="build/screens/$name.log"
  "$APP" --demo --edit "$id" ${place:+--edit-place "$place"} ${none:+--edit-no-places} ${switch:+--edit-switch "$switch"} >"$log" 2>&1 &
  pid=$!
  for _ in $(seq 60); do  # 最長 60 秒。編集画面の行と、ウィンドウの行（起動の6秒後）の両方を待つ
    kill -0 "$pid" 2>/dev/null || break
    grep -q "^editor: " "$log" && grep -q "^windows: " "$log" && break
    sleep 1
  done
  if ! kill -0 "$pid" 2>/dev/null; then
    echo "NG: $name の画面で終了しました"; tail -20 "$log"; status=1; continue
  fi
  if ! grep -q "^windows: [1-9]" "$log"; then
    echo "NG: $name でウィンドウが開いていません"; cat "$log"; status=1
  fi
  if ! grep -q "^editor: ok $id .*unchanged=true" "$log"; then
    echo "NG: $name で編集画面が開いていないか、ワークフローが変わりました"; cat "$log"; status=1
  fi
  if [ -n "$none" ] && ! grep -q "^editor: ok $id places=0 .*hint=true" "$log"; then
    echo "NG: $name で、場所の選択肢が残っているか、設定の案内が出ていません"; cat "$log"; status=1
  fi
  if [ "$switch" = manual ]; then  # 場所も種類もないきっかけなので、「すべて」になったことは出ない
    grep -q "^editor: ok $id places=0 chosen=0 hint=false widened=false" "$log" || {
      echo "NG: $name で、場所が残っているか、場所の案内が出ています"; cat "$log"; status=1; }
  elif [ -n "$switch" ] && ! grep -q "^editor: ok $id .*chosen=0 .*widened=true" "$log"; then
    echo "NG: $name で、前の場所が残っているか、「すべて」になったことが出ていません"; cat "$log"; status=1
  fi
  grep "^editor: " "$log" || true
  osascript -e 'tell application "System Events" to set frontmost of (first process whose unix id is '"$pid"') to true' 2>/dev/null || true
  sleep 1
  screencapture -x "build/screens/$name.png" 2>/dev/null || echo "（$name は撮れませんでした）"
  sleep 1
  if ! kill -0 "$pid" 2>/dev/null; then
    echo "NG: $name の画面を撮る間に終了しました"; tail -20 "$log"; status=1; continue
  fi
  kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null
done

# 設定画面で、目のボタンを押してトークンを1つ表示した状態（自己テスト secret-timeout が、ボタンと同じ処理で押す）。
# 見本データなので、写るのは作りものの値（andoon/demo.py の SECRETS）。本物のキーチェーンは読まない。
# 表示は30秒で隠れるので、アプリが「secret-shown: 名前」を書いたらすぐ撮る。
name=settings-secret-shown; log="build/screens/$name.log"
"$APP" --demo --page settings --selftest secret-timeout >"$log" 2>&1 &
pid=$!
for _ in $(seq 60); do
  kill -0 "$pid" 2>/dev/null || break
  grep -q "^secret-shown: \|^selftest: " "$log" && grep -q "^windows: " "$log" && break
  sleep 1
done
if ! kill -0 "$pid" 2>/dev/null; then
  echo "NG: $name の画面で終了しました"; tail -20 "$log"; status=1
else
  if ! grep -q "^secret-shown: slack" "$log" || grep -q "^selftest: " "$log"; then
    echo "NG: $name でトークンが表示されていません"; cat "$log"; status=1
  fi
  osascript -e 'tell application "System Events" to set frontmost of (first process whose unix id is '"$pid"') to true' 2>/dev/null || true
  sleep 1
  screencapture -x "build/screens/$name.png" 2>/dev/null || echo "（$name は撮れませんでした）"
  kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null
fi

# 設定を読み込めなかったときの設定画面（自己テスト settings-load-failure が、見本の裏側を止めてから読み直させ、そのまま終える）
name=settings-load-failed; log="build/screens/$name.log"
"$APP" --demo --page settings --selftest settings-load-failure >"$log" 2>&1 &
pid=$!
for _ in $(seq 60); do
  kill -0 "$pid" 2>/dev/null || break
  grep -q "^selftest: " "$log" && grep -q "^windows: " "$log" && break
  sleep 1
done
if ! kill -0 "$pid" 2>/dev/null; then
  echo "NG: $name の画面で終了しました"; tail -20 "$log"; status=1
else
  if ! grep -q "^selftest: ok settings-load-failure" "$log"; then
    echo "NG: $name で、読み込めなかったことが出ていません"; cat "$log"; status=1
  fi
  osascript -e 'tell application "System Events" to set frontmost of (first process whose unix id is '"$pid"') to true' 2>/dev/null || true
  sleep 1
  screencapture -x "build/screens/$name.png" 2>/dev/null || echo "（$name は撮れませんでした）"
  kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null
fi
# 一覧の「実行」を開いて、文章を入れた状態（自己テスト manual-start-open が、「自分で始める」のワークフローを作って開き、押さずに終える）
name=manual-start; log="build/screens/$name.log"
"$APP" --demo --page flows --selftest manual-start-open >"$log" 2>&1 &
pid=$!
for _ in $(seq 60); do
  kill -0 "$pid" 2>/dev/null || break
  grep -q "^selftest: " "$log" && grep -q "^windows: " "$log" && break
  sleep 1
done
if ! kill -0 "$pid" 2>/dev/null; then
  echo "NG: $name の画面で終了しました"; tail -20 "$log"; status=1
else
  if ! grep -q "^selftest: ok manual-start-open" "$log"; then
    echo "NG: $name で、「実行」の欄が開いていません"; cat "$log"; status=1
  fi
  osascript -e 'tell application "System Events" to set frontmost of (first process whose unix id is '"$pid"') to true' 2>/dev/null || true
  sleep 1
  screencapture -x "build/screens/$name.png" 2>/dev/null || echo "（$name は撮れませんでした）"
  kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null
fi
# 「実行」の文章が上限の字数を超えた状態（自己テスト manual-start-over が、上限より多く入れて押し、動かないことを見て、そのまま終える）
name=manual-start-over; log="build/screens/$name.log"
"$APP" --demo --page flows --selftest manual-start-over >"$log" 2>&1 &
pid=$!
for _ in $(seq 60); do
  kill -0 "$pid" 2>/dev/null || break
  grep -q "^selftest: " "$log" && grep -q "^windows: " "$log" && break
  sleep 1
done
if ! kill -0 "$pid" 2>/dev/null; then
  echo "NG: $name の画面で終了しました"; tail -20 "$log"; status=1
else
  if ! grep -q "^selftest: ok manual-start-over" "$log"; then
    echo "NG: $name で、上限を超えたことが出ていないか、始まってしまいました"; cat "$log"; status=1
  fi
  osascript -e 'tell application "System Events" to set frontmost of (first process whose unix id is '"$pid"') to true' 2>/dev/null || true
  sleep 1
  screencapture -x "build/screens/$name.png" 2>/dev/null || echo "（$name は撮れませんでした）"
  kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null
fi
ls -la build/screens
exit $status
