# Issue と PR の進め方

| ラベル | 意味 |
|---|---|
| `claude` | Claude が進めてよい。定期実行が古い順に拾う |
| `needs-info` | 質問中。本人の返事を待つ |
| `needs-human` | 本人の Mac や社内での確認が要る。Claude は手を付けない |
| `hold`（PR） | 自動マージしない |
| `mac`（PR） | `hold` が付いている間も、Mac のジョブを動かす |
| `no-behavior-change`（PR） | 振る舞いを変えない変更。シナリオの追加を求めない |

1. `claude` が付き、`needs-info` と `needs-human` がなく、対応する PR がまだない Issue を、古い順に1つ選ぶ。
2. 何を作るかが Issue から決められないときは、推測で作らない。質問をコメントし、`needs-info` を付けて次へ進む。
3. `claude/issue-番号-短い説明` のブランチで、BDD の手順（`.claude/rules/bdd.md`）で実装する。
4. PR の本文には `Closes #番号` と、何を変えたか・足したシナリオ・どう確かめたか・確かめられなかったことを書く。
5. 1つの PR は1つの Issue だけ。ついでの修正は別の Issue にする。
6. CI が通れば自動でマージされる。落ちたら同じ PR で直す。3回直しても通らなければ、状況をコメントして `needs-human` を付ける。
   自動マージは、PR の本文に `Closes #番号`（`Fixes`、`Resolves` なども）で挙げた Issue を、「#PR番号 のマージで閉じました」とコメントして閉じる（GITHUB_TOKEN でのマージでは GitHub が閉じないため。`.github/workflows/ci.yml` の `automerge` と `scripts/closing_issues.py`）。
7. 作業中に見つけた不具合や改善は、新しい Issue として起こす（`claude` を付けるのは、仕様の判断が要らないものだけ）。

## この開発環境での注意

- GitHub の操作は REST API を使う（`gh api repos/onishi-kohei/andoon/...`）。`gh issue`、`gh pr`、`gh label` は動かないことがある。
- Mac の CI は、GitHub 側の混雑で始まるまで10〜20分かかることがある。ランナーを割り当てられずに取り消されたとき（注記に "not acquired by Runner"）は、コードの問題ではないので `rerun-failed-jobs` でやり直す。

## CI では、標準のランナーだけを使う

- `.github/workflows/` の `runs-on` に書いてよいのは、GitHub が用意する標準のランナーだけ。いまは `ubuntu-latest` と `macos-15`。
- 大きいランナー（larger runners。`macos-15-xlarge`、`ubuntu-latest-16-cores`、GPU つきなど）と、セルフホストのランナー（`self-hosted`）は足さない。標準のランナーは public リポジトリでは無料だが、大きいランナーは public でも課金される。セルフホストは、外の人の PR のコードが本人の機械で動くことになる。
- ランナーの種類を足す・変える必要があるときは、実装せず、Issue で本人に確かめる（`claude` ラベルを付けない）。標準のランナーの版を上げる（`macos-15` を次の版にする、など）のは、Issue に明記されていれば行ってよい。
- この決まりは `tests/test_scripts.py` の `CiWorkflowTest` が確かめている。ランナーを変えるときは、テストの一覧も同じ PR で変える。

## Mac のジョブは、要るときだけ動かす

Mac のランナーは実行時間が高く数えられ、同時に動かせる数も少ない（アカウント全体で 5 つ）。

- `hold` が付いている PR では、Mac のジョブ（「Mac でのビルドと動作」）は動かない。`hold` を外すと CI が動き直し、そこで Mac のジョブが通ってから自動マージされる。マージされるコミットが Mac で確かめてあることは変わらない。
- `hold` のまま Mac で確かめたいとき（`@mac` のシナリオの失敗を見る、画面を撮って見る）だけ、PR に `mac` ラベルを付ける。確かめ終わったら外す。画面（`macos/`）を変えた PR は、レビューの前に一度は `mac` を付けて画像を見る。
- ラベルは1回の呼び出しでまとめて付ける。push は細かく分けず、手元で確かめられること（`bash scripts/check.sh`、型検査）を済ませてからにする。
- Mac のジョブが "not acquired by Runner" で取り消されたときのやり直しは1回まで。それでも始まらなければ、待たずに状況を報告する。
