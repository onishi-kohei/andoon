---
name: sync-docs
description: Andoon のコードと features/ を正として、README、機能仕様書（docs/spec/build.py）、.claude/ の文章とのずれを洗い出して直す。ドキュメントが古い、コードと合っていない、ドキュメントを見直してほしいと言われたときや、進める Issue がないときの定期点検に使う。
---

# ドキュメントのずれを洗い出して直す

正はコードと `features/`。ドキュメントをそれに合わせる。逆（ドキュメントに合わせてコードを変える）はしない。コードのほうが誤りに見えるときは、直さずに Issue を起こす。何が何の正かは `.claude/rules/docs.md` にある。

1. **生成部分を作り直す。** `python3 scripts/sync-docs.py`。README の目印の中は、これで合う。書き換わったら、その差分も PR に含める。
2. **仕様書を作る。** `python3 docs/spec/build.py /tmp/andoon-spec.html`。例外で止まったら、メッセージに出た辞書（`docs/spec/build.py` の `EVENT_NOTE` など）に、足りない種類の説明を足す。
3. **最近の変更を読む。** `git log --oneline -30` と、気になるコミットの `git show --stat`・`git diff`。ドキュメントを伴わずに `andoon/`、`macos/`、`features/`、`scripts/`、`.github/` が変わっているコミットを重点的に見る。
4. **記述を1つずつ突き合わせる。** 次の文章を上から読み、事実を述べている文ごとに、根拠になるコードかシナリオを開いて確かめる。思い出して判断しない。
   - `README.md`（目印の外）: 手順、仕組みの説明、数字、ファイルの一覧。
   - `docs/spec/build.py`: 各章の規則の表と文章、説明の辞書、「画面」の章（`macos/App.swift` の画面の言葉と比べる）、「検証状況」（シナリオとテストの件数、CI の Python の版は `scripts/docdata.py` が数えて入れる。見るのは、何を確かめていて何を確かめていないかの文章）。
   - `.claude/CLAUDE.md`、`.claude/rules/`、`.claude/skills/`、`docs/automation.md`、`.github/pull_request_template.md`: 構成の表、コマンド、CI の動き（`.github/workflows/ci.yml`、`scripts/` と比べる）。
   - 確かめる観点: 書いてあるものがコードにあるか。コードにあるのに書いていない振る舞い・設定・画面はないか。数字、名前、画面の言葉、ファイルの場所は合っているか。同じことを2か所に書いて食い違っていないか。
5. **直す。** 文章は平易な日本語で、いまの書き方に合わせる。生成部分は手で直さない。種類の一覧や初期値を目印の外に書き足さない。`.claude/rules/` の安全の約束や CI を弱める書き換えはしない。
6. **確かめる。** `bash scripts/check.sh`。
7. **PR を出す。** ずれがあったときだけ。ブランチは `claude/sync-docs-日付`、ラベルは `no-behavior-change`。本文に、直した箇所ごとに「何がどうずれていたか」と根拠にしたコードの場所を書く。Issue が元なら `Closes #番号` を付ける。ずれがなければ、何も出さずに終える。

確かめられなかった記述（Mac の実機でしか分からない画面の動きなど）は、推測で直さず、PR の「確かめられなかったこと」に挙げる。
