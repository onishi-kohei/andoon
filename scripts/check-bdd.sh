#!/bin/bash
# 振る舞いを変える PR に、シナリオの変更が入っているかを確かめる。
#   bash scripts/check-bdd.sh <比べる先（例: origin/main）> [PR のラベルをカンマ区切りで]
set -euo pipefail
BASE="${1:?比べる先を指定してください}"
LABELS=",${2:-},"
changed="$(git diff --name-only "$BASE"...HEAD)"
if ! grep -qE '^(andoon|macos)/' <<<"$changed"; then
  echo "アプリの中身を変えていないので、シナリオの確認は不要です"; exit 0
fi
if grep -qE '^features/' <<<"$changed"; then
  echo "シナリオの変更があります"; exit 0
fi
if [[ "$LABELS" == *",no-behavior-change,"* ]]; then
  echo "no-behavior-change ラベルがあるので、シナリオの変更は求めません"; exit 0
fi
echo "NG: andoon/ か macos/ を変えていますが、features/ のシナリオが変わっていません。"
echo "    振る舞いを変えるなら、先にシナリオを書いてください（.claude/rules/bdd.md）。"
echo "    振る舞いを変えない変更なら、PR に no-behavior-change ラベルを付けて理由を書いてください。"
exit 1
