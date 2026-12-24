#!/bin/bash
# アプリ・データ・トークンをすべて消す
set -uo pipefail
read -r -p "Andoonのデータとトークンをすべて消します。よろしいですか？ [y/N] " a
[ "$a" = y ] || exit 0
osascript -e 'tell application id "local.andoon" to quit' >/dev/null 2>&1
sleep 2
rm -rf "$HOME/Applications/Andoon.app" "$HOME/Library/Application Support/Andoon" "$HOME/Library/Logs/Andoon"
for a in slack slack_app atlassian github; do security delete-generic-password -s andoon -a "$a" >/dev/null 2>&1; done
echo "消しました。Slack・GitHub・Atlassian 側のトークンも、それぞれの管理画面で無効にしてください。"
