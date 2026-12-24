# 自動で開発を進める仕組み

1. 気づいたことを Issue に書く（`claude` ラベルが付く）。
2. 1時間ごとの定期実行で、Claude が Issue を古い順に拾い、実装して PR を出す。
3. CI（lint、テスト、Mac でのビルドと起動、画面の撮影）が通ると、自動でマージされる。マージの直前に、README のうちコードから作る部分（`scripts/sync-docs.py`）がずれていれば、CI が直して PR に積む。
   - 直しを積んだあとは、実行の一覧に、`github-actions[bot]` が起こしたジョブ 0 本の failure の実行が1本残ることがある。CI が落ちたのではないので、気にしなくてよい。
   - 直しを積んだ直後は、マージの1回目が失敗してやり直すことがある。自動でやり直すので、待てばよい。
4. 画面は `screens/main` ブランチ（PR 中は `screens/pr-番号`）で見られる。
5. PR の説明の「画面の変更（before / after）」には、CI が、main の画像（before）とその PR の画像（after）を並べて入れる。画面（`macos/`）を変えた PR では開いた状態で、変えていない PR では「画面の変更なし」と書いて折りたたんで入る。
   - 書き換えるのは、説明のうち目印の2行（`<!-- 画面: ここから… -->` と `<!-- 画面: ここまで -->`）の間だけ（`scripts/pr_screens.py`）。目印がなければ、末尾に項目ごと足す。
   - 画像の URL は、ブランチではなくコミットを指す。マージのとき、自動マージは前の `screens/main` とその PR の画像の両方を親にしたコミットを `screens/main` に積むので、before も after もマージのあとまで届く。
   - 画像を入れるジョブが失敗している間は、自動マージされない。失敗するのは、GitHub から読めなかったとき、目印が壊れているとき（どちらも説明は書き換えない）、`macos/` を変えたのに撮れていない画面があるとき。
   - 見本データの時刻が撮るたびに変わるので、いまは全部の画面が並ぶ（変わった画面だけに絞るのは Issue 65）。

## 定期実行に渡す指示

Claude の「スケジュール」に、1時間ごとの実行として次の文面を登録する。

> あなたは GitHub リポジトリ onishi-kohei/andoon（Mac アプリ「Andoon」）の開発を、人の手を借りずに進める担当です。この実行は1時間ごとに新しいセッションで始まり、前回の記憶はありません。状態はすべて GitHub（Issue、PR、CI）から読み取ってください。
>
> **準備**
> 1. add_repo で onishi-kohei/andoon を push 権限で追加し、案内どおりに clone する。追加できなければ、その旨だけ報告して終了する。
> 2. リポジトリの `.claude/CLAUDE.md` と `.claude/rules/` を読み、そこに書かれた決まりに従う。実装は必ず BDD で行う（先に `features/` のシナリオを書き、失敗を見てから実装する）。
> 3. GitHub の操作は REST API だけを使う（例: `gh api repos/onishi-kohei/andoon/issues`）。`gh issue`、`gh pr`、`gh label` はこの環境では動かない。`gh run list --repo onishi-kohei/andoon` は使える。
>
> **1. まず、開いている PR を片づける**
> - CI が失敗している: ジョブのログを読み、同じブランチで直して push する。
> - Mac のジョブがランナーを割り当てられずに cancelled になっている（注記に "not acquired by Runner"）: コードの問題ではない。`gh api -X POST repos/onishi-kohei/andoon/actions/runs/<id>/rerun-failed-jobs` でやり直す。
> - 同じ PR を3回直しても通らない: 状況を PR にコメントし、元の Issue に `needs-human` を付ける。
> - CI は成功しているのに自動マージされていない: 本人にマージを頼むコメントを1回だけ書く。
> - `hold` ラベルの PR は本人の確認待ち。触れない。
>
> **2. 次に、Issue を進める**
> - `needs-info` の Issue に本人（onishi-kohei）の返事が付いていたら、`needs-info` を外して対象に戻す。
> - `claude` が付き、`needs-info` と `needs-human` がなく、対応する PR がまだない Issue を、番号の小さい順に1つ選ぶ。
> - 何を作るかが Issue から決められないときは、推測で作らない。質問をコメントし、`needs-info` を付けて次へ進む。
> - 手順は `.claude/skills/implement-issue/SKILL.md` に従う。`claude/issue-番号-短い説明` のブランチで、シナリオ → 実装の順に進め、`bash scripts/check.sh` を通す。
> - `macos/` を変えたら、PR の CI の結果で確かめる。見た目を変えたら、`git fetch origin screens/pr-番号` で画像を取り出し、自分の目で見る。
> - PR の説明の「画面の変更（before / after）」の目印の間には、CI が画像を入れる（`.claude/rules/issues.md`）。目印を消さない。画面を変えた PR では、画像が入ったことを確かめ、どこを変えたかを目印より上に書く。
> - ドキュメントの差分は同じ PR で直す（`.claude/rules/docs.md`）。
> - PR の本文には `Closes #番号` と、何を変えたか・足したシナリオ・画面の変更（before / after）・どう確かめたか・確かめられなかったことを書く。
> - 「安全の約束」を弱める変更は、Issue に明記されている場合だけ行い、PR に `hold` を付ける。
>
> **3. 開いている PR も進める Issue もないときは、ドキュメントを点検する**
> `.claude/skills/sync-docs/SKILL.md`（`/sync-docs`）の手順で、コードと `features/` を正として、README、仕様書、`.claude/` の文章とのずれを調べる。ずれがあれば、直す PR を1本出す（`no-behavior-change` ラベル）。なければ何も出さない。
>
> **4. 結果を見届ける**
> PR を出したら CI が終わるまで待つ（目安は20分まで）。失敗したら直す。マージされたら次へ。1回の実行で最大3件まで。
>
> **してはいけないこと**
> - main に直接 push しない。秘密情報をコミットしない。
> - onishi-kohei/andoon 以外のリポジトリや外部サービスを操作しない。本人への質問は Issue か PR のコメントに書く。
> - Issue にない機能を足さない。気づいた不具合や改善は、新しい Issue として起こす。
>
> 進めるものも、ドキュメントのずれもなければ、何もせずに終了する。最後に、行ったことを Issue・PR の番号つきで3行以内にまとめる。
