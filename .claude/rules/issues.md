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
4. PR の本文には `Closes #番号` と、何を変えたか・足したシナリオ・画面の変更（before / after）・どう確かめたか・確かめられなかったことを書く。
   **画面を変えた PR の説明には、before と after の画像を必ず並べる。** 画像は CI が入れる（下の「画面の before / after」）。
5. 1つの PR は1つの Issue だけ。ついでの修正は別の Issue にする。
6. CI が通れば自動でマージされる。落ちたら同じ PR で直す。3回直しても通らなければ、状況をコメントして `needs-human` を付ける。
   自動マージは、PR の本文に `Closes #番号`（`Fixes`、`Resolves` なども）で挙げた Issue を、「#PR番号 のマージで閉じました」とコメントして閉じる（GITHUB_TOKEN でのマージでは GitHub が閉じないため。`.github/workflows/ci.yml` の `automerge` と `scripts/closing_issues.py`）。
7. 作業中に見つけた不具合や改善は、新しい Issue として起こす（`claude` を付けるのは、仕様の判断が要らないものだけ）。

## 画面の before / after（PR の説明）

- PR の説明の「## 画面の変更（before / after）」にある目印の2行（`<!-- 画面: ここから… -->` と `<!-- 画面: ここまで -->`）の間は、CI のジョブ「PR の説明に画面の before / after を入れる」が、画面を撮るたびに書き換える（`scripts/pr_screens.py`）。before は main の画像（`screens/main`）、after はその PR の CI が撮った画像（`screens/pr-番号`）で、どちらもコミットを指す URL なので、マージのあとも切れない。
- 目印の間は手で書かない。目印を消さない。見てほしい所や気づいたことは、目印より上に書く。目印のない説明には、CI が末尾に項目ごと足す。目印が片方だけ・2組あるときは、CI は書き換えずに失敗するので、説明を直してからジョブをやり直す（`rerun-failed-jobs`）。
- `macos/` を変えた PR では開いた状態で、変えていない PR では「画面の変更なし」と書いて折りたたんで入る。新しく足した画面は before が「なし」、撮らなくなった画面は after が「なし」と入る。
- いまは、見本データの時刻が撮るたびに変わるので、見た目を変えていない画面も並ぶ（変わった画面だけに絞るのは Issue 65）。どの画面を変えたかは、目印より上に書く。
- このジョブが失敗している間は、自動マージされない。`macos/` を変えたのに画像を1枚も撮れなかったときも、失敗になる。
- 入った画像は、自分でも開いて見る（`.claude/rules/swift.md` の取り出し方）。CI が入れたことは、見たことの代わりにならない。

## この開発環境での注意

- GitHub の操作は REST API を使う（`gh api repos/onishi-kohei/andoon/...`）。`gh issue`、`gh pr`、`gh label` は動かないことがある。
- Mac の CI は、GitHub 側の混雑で始まるまで10〜20分かかることがある。ランナーを割り当てられずに取り消されたとき（注記に "not acquired by Runner"）は、コードの問題ではないので `rerun-failed-jobs` でやり直す。
