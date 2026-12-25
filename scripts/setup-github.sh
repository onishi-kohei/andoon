#!/bin/bash
# リポジトリを作った直後に1回だけ実行する: ラベルと、最初の Issue を用意する。
set -euo pipefail
R="${1:?使い方: bash scripts/setup-github.sh 持ち主/andoon}"
# gh の label / issue コマンドは使えない環境があるので、REST API を直接呼ぶ
label() {
  gh api -X POST "repos/$R/labels" -f name="$1" -f color="$2" -f description="$3" --silent 2>/dev/null ||
    gh api -X PATCH "repos/$R/labels/$1" -f color="$2" -f description="$3" --silent
}
label claude 1f6feb "Claude が進めてよい"
label needs-info d4a72c "質問中。本人の返事を待つ"
label needs-human b60205 "本人の Mac や社内での確認が要る"
label hold 6e7781 "自動マージしない"
label reviewed 0e8a16 "実装とは別のエージェントがレビューを通した。これがないと自動マージしない"
label no-behavior-change c5def5 "振る舞いを変えない変更。シナリオの追加を求めない"
issue() { gh api -X POST "repos/$R/issues" -f title="$1" -f "labels[]=$2" -f body="$3" --jq '"#\(.number) \(.title)"'; }
issue "実際の Claude Code で「Claude を試しに呼ぶ」が通るか確かめる" needs-human \
"サインイン済みの Mac でアプリを作り、設定の「Claude を試しに呼ぶ」を押す。NG のときは表示をこの Issue に貼る。

権限とコネクタの指定（\`andoon/engine.py\` の \`command\`）は公式ドキュメントに沿って組んだだけで、実行して確かめていない。"
issue "Slack・GitHub・Atlassian に実際につないで、接続の確認が通るか確かめる" needs-human \
"設定にトークンと場所を入れ、「接続を確認」を押す。NG の表示があればこの Issue に貼る。まずは Slack の1チャンネルだけで試す。"
issue "ワークフローの画面を、Slack のワークフロービルダーの見た目に寄せる" needs-info \
"参考: https://www.sunbridge.com/blog/column/how-to-make-slack-workflow/

開発環境からは参考画像を取得できなかった。寄せたい画面のスクリーンショットをこの Issue に貼ってもらえれば進める。CI の成果物 \`screens\` にある現在の画面と見比べて、違いを挙げてもらえるとなお良い。"
issue "期限の知らせを勤務時間内に限る" claude \
"Jira の期限の出来事は、時間外でも Mac の復帰や Slack の再接続で読み直したときに実行待ちに入る。実行は勤務時間まで待つが、「勤務時間外も動かす」ワークフローでは夜間に通知が出る。

完了の条件: 期限の出来事（\`jira.due\`）は、「勤務時間外も動かす」がオンでも勤務時間にだけ実行する。テストを足し、README と仕様書に書く。"
issue "文章で自由に頼む「裏で頼む」を、手動で始めるワークフローとして戻す" claude \
"0.3 でなくなった機能。きっかけに「自分で始める」を足し、開始時に入力した文章を \`{{body}}\` として使えるようにする。一覧の「試す」とは別に「実行」ボタンを出す。

完了の条件: 手動のきっかけを選べる。実行時に文章を入力できる。外への書き込みは各ステップの確認設定に従う。テスト、README、仕様書を合わせる。"
issue "画面と裏側の会話のテストで、結果を検査して失敗させる" claude \
"\`tests/bridge/main.swift\` は結果を表示するだけで、最後まで進めば成功になる。承認の結果、二重実行が断られること、保存したワークフローの中身を検査し、違えば 0 以外で終了するようにする。"
echo "用意できました: https://github.com/$R/issues"
