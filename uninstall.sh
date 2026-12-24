#!/bin/bash
# アプリ・データ・トークンをすべて消す。以前の名前（Mimawari）のデータとトークンも、引き継ぎの元として残してあるので一緒に消す
set -uo pipefail
read -r -p "Andoonのデータとトークンをすべて消します（以前の名前 Mimawari の分も含みます）。よろしいですか？ [y/N] " a
[ "$a" = y ] || exit 0
osascript -e 'tell application id "local.andoon" to quit' >/dev/null 2>&1
sleep 2
rm -rf "$HOME/Applications/Andoon.app" "$HOME/Library/Application Support/Andoon" "$HOME/Library/Logs/Andoon" \
  "$HOME/Library/Application Support/Mimawari" "$HOME/Library/Logs/Mimawari"
for s in andoon mimawari; do
  for a in slack slack_app atlassian github; do security delete-generic-password -s "$s" -a "$a" >/dev/null 2>&1; done
done
echo "消しました。Slack・GitHub・Atlassian 側のトークンも、それぞれの管理画面で無効にしてください。"
