#!/bin/bash
# 変更を出す前に通すチェック。CI も同じものを実行する。
#   bash scripts/check.sh        … lint とテスト（どこでも動く）
#   bash scripts/check.sh mac    … 加えて、Mac でのビルドと、画面と裏側の会話の確認
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${PYTHON:-python3}"

echo "== lint"
"$PY" -m ruff check .

echo "== シナリオ（features/）"
"$PY" -W error::SyntaxWarning -m unittest tests/test_features.py

echo "== テスト"
"$PY" -W error::SyntaxWarning -m unittest discover -s tests

echo "== 仕様書が作れること"
"$PY" docs/spec/build.py "${TMPDIR:-/tmp}/andoon-spec.html"

echo "== README の生成部分が、コードと合っているか"
# ずれ（終了コード 1）では止めない。自動マージが直すので、人も CI も待たせない。作れない（2）など、ほかの失敗では止める。
# 「|| { [ $? = 1 ] && … }」の形では止まらない（set -e は、|| の右側の中の失敗を見逃す）ので、終了コードを受けてから分ける
rc=0
"$PY" scripts/sync-docs.py --check || rc=$?
if [ "$rc" = 1 ]; then
  echo "ずれていますが、マージのときに自動で直ります。手元で直すなら python3 scripts/sync-docs.py"
elif [ "$rc" != 0 ]; then
  # ${rc} と波かっこで区切る。Mac の bash 3.2 は、$rc のすぐあとに全角の文字が続くと、その文字を壊して出す
  echo "README の生成部分を作れませんでした（終了コード ${rc}）。上の表示を見て直してください"
  exit "$rc"
fi

if [ "${1:-}" = mac ]; then
  echo "== Mac アプリのビルド"
  BUILD_ONLY=1 bash build.sh
  echo "== 画面と裏側の会話（見本データ）"
  xcrun swiftc -swift-version 5 -o build/bridge macos/Backend.swift tests/bridge/main.swift
  build/bridge /usr/bin/python3 "$PWD"
  echo "== 画面の操作のシナリオ（@mac。ビルドしたアプリを見本データで起動する）"
  ANDOON_APP="$PWD/build/Andoon.app/Contents/MacOS/Andoon" "$PY" -W error::SyntaxWarning -m unittest tests/test_features.py -v
fi
echo "すべて通りました"
