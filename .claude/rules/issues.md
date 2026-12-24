# Issue と PR の進め方

| ラベル | 意味 |
|---|---|
| `claude` | Claude が進めてよい。定期実行が古い順に拾う |
| `needs-info` | 質問中。本人の返事を待つ |
| `needs-human` | 本人の Mac や社内での確認が要る。Claude は手を付けない |
| `hold`（PR） | 自動マージしない |
| `no-behavior-change`（PR） | 振る舞いを変えない変更。シナリオの追加を求めない |

1. `claude` が付き、`needs-info` と `needs-human` がなく、対応する PR がまだない Issue を、古い順に1つ選ぶ。
2. 何を作るかが Issue から決められないときは、推測で作らない。質問をコメントし、`needs-info` を付けて次へ進む。
3. `claude/issue-番号-短い説明` のブランチで、BDD の手順（`.claude/rules/bdd.md`）で実装する。
4. PR の本文には `Closes #番号` と、何を変えたか・足したシナリオ・どう確かめたか・確かめられなかったことを書く。
5. 1つの PR は1つの Issue だけ。ついでの修正は別の Issue にする。
6. CI が通れば自動でマージされる。落ちたら同じ PR で直す。3回直しても通らなければ、状況をコメントして `needs-human` を付ける。
   自動マージは、PR の本文に `Closes #番号`（`Fixes`、`Resolves` なども）で挙げた Issue を、「#PR番号 のマージで閉じました」とコメントして閉じる（GITHUB_TOKEN でのマージでは GitHub が閉じないため。`.github/workflows/ci.yml` の `automerge` と `scripts/closing_issues.py`）。
   コードの書式（バッククォートで囲んだ部分、``` や ~~~ のコードブロック）の中は拾わない。引用（行頭が `>`）や HTML コメントの中、否定文の中は拾うので、閉じたくない Issue の番号を、閉じる言葉に続けて書かない。
7. 作業中に見つけた不具合や改善は、新しい Issue として起こす（`claude` を付けるのは、仕様の判断が要らないものだけ）。

## この開発環境での注意

- GitHub の操作は REST API を使う（`gh api repos/onishi-kohei/andoon/...`）。`gh issue`、`gh pr`、`gh label` は動かないことがある。
- Mac の CI は、GitHub 側の混雑で始まるまで10〜20分かかることがある。ランナーを割り当てられずに取り消されたとき（注記に "not acquired by Runner"）は、コードの問題ではないので `rerun-failed-jobs` でやり直す。
