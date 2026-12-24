---
name: implement-issue
description: Andoon の Issue を1つ、BDD で実装して PR を出す。Issue 番号を渡して使う。Issue の実装、不具合の修正、要望への対応を頼まれたときに使う。
---

# Issue を1つ実装する

引数の Issue 番号（なければ、`.claude/rules/issues.md` の条件で選んだもの）を、次の順で進める。

1. **読む。** `gh api repos/onishi-kohei/andoon/issues/番号` と、そのコメントを読む。何を作るかが決められなければ、質問をコメントして `needs-info` を付け、ここで終える。
2. **ブランチを切る。** main を最新にして、`claude/issue-番号-短い説明`。
3. **シナリオを書く。** 「完了の条件」を `features/*.feature` のシナリオにする。足りないステップの定義を `tests/steps.py` に足す。
4. **失敗するのを見る。** `python3 -m unittest tests/test_features.py -v`。新しいシナリオが、期待どおりの理由で失敗していること。
5. **実装する。** シナリオが通る最小の変更にする。安全の約束（`.claude/rules/safety.md`）に触れるなら、Issue に明記があるかを確かめる。
6. **周りを合わせる。** 細かい場合分けのテスト、`README.md`、`docs/spec/build.py`。裏側と画面の両方に関わる変更は、型や選択肢の対応を取る。
7. **チェックを通す。** `bash scripts/check.sh`。
8. **PR を出す。** 本文は次の形にする。

       Closes #番号

       ## 何を変えたか
       ## 足した・変えたシナリオ
       ## どう確かめたか
       ## 確かめられなかったこと

   振る舞いを変えない変更なら `no-behavior-change`、安全の約束や CI を弱めるなら `hold` のラベルを付ける。
9. **見届ける。** CI が終わるまで待つ。失敗したらログを読んで同じ PR で直す。`macos/` を変えたときは、スクリーンショットを取り出して見る。マージされ、Issue が閉じたことを確かめる。
