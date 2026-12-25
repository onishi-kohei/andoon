# Andoon

Slack・GitHub・Jira・Confluence の出来事を受け取り、利用者が組んだワークフロー（きっかけ → 条件 → やること）を実行する Mac アプリ。利用者は1人、動く場所はその人の Mac。

- 使い方と全体像: `README.md`
- 細かい動作: `docs/spec/build.py`（機能仕様書の元）
- 振る舞いの約束: `features/*.feature`（日本語のシナリオ。これが正）
- 自動で開発を進める仕組み: `docs/automation.md`

## 構成

| 場所 | 中身 |
|---|---|
| `andoon/` | 裏側（Python 3.9 以上、標準ライブラリのみ） |
| `andoon/core.py` | 出来事の受け付けと、ワークフローの実行（確認待ち、歯止め） |
| `andoon/workflows.py` | きっかけ・やることの種類、定義の検査、ひな形 |
| `andoon/sources.py` | Slack・GitHub・Atlassian の読み書き、伏せ字 |
| `andoon/engine.py` | Claude Code の呼び出し、権限、費用の上限 |
| `andoon/host.py` | 画面との会話（標準入出力に JSON を1行ずつ） |
| `macos/` | 画面（SwiftUI、macOS 13 以上） |
| `features/` | 振る舞いのシナリオ |
| `tests/steps.py` | シナリオのステップの定義 |
| `tests/test_app.py` | 部品ごとの細かいテスト |
| `tests/test_mask.py` | 伏せ字のテスト（伏せる形の一覧、長い入力での時間、切れ目をまたぐ秘匿情報） |
| `tests/bridge/main.swift` | 画面と裏側の会話を、見本データで端から端まで通すテスト |
| `scripts/check.sh` | チェック一式。CI も同じものを使う |
| `scripts/sync-docs.py` | README の生成部分（目印で囲んだ表）を、コードから作り直す |
| `scripts/pr_screens.py` | PR の説明の「画面の変更（before / after）」に、CI が撮った画像を入れる |
| `scripts/automerge.py` | 自動マージの、レビューの確認と、マージと、PR の本文に挙げた Issue を閉じる手順（CI の `automerge` が使う） |
| `scripts/docdata.py` | README と仕様書に載せる一覧を、コードから取り出す |
| `scripts/lock-ci.py` | CI と手元のチェックの道具のロックファイル（`requirements-ci.txt`）を作る |
| `requirements-ci.txt` | CI の道具（`ruff`）の版とハッシュ。アプリには入らない |

## よく使うコマンド

    bash scripts/check.sh                           # lint、シナリオ、テスト、仕様書の生成
    bash scripts/check.sh mac                       # Mac があるとき: ビルドと会話のテストも
    python3 scripts/sync-docs.py                    # README の生成部分を、コードから作り直す
    python3 -m unittest tests/test_features.py -v   # シナリオだけを、名前つきで実行
    bash build.sh                                   # Mac でアプリを作って入れる

## 実装の進め方（必ず守る）

1. **BDD で進める。** 先に `features/` のシナリオを書くか直し、失敗するのを見てから実装する。詳しくは `.claude/rules/bdd.md`。
2. **安全の約束を弱めない。** `.claude/rules/safety.md`。
3. **Issue → PR → レビュー → CI → 自動マージ。** main に直接 push しない。`.claude/rules/issues.md`。レビューは、実装とは別のエージェントがする。`.claude/rules/review.md`。
4. **ドキュメントの差分を、同じ PR で直す。** 種類や初期値の表は `python3 scripts/sync-docs.py` で作り直し、文章は自分で直す。どこを直すかは `.claude/rules/docs.md`。全体を見直すときはスキル `/sync-docs`。
5. Issue を1つ実装するときの手順は、スキル `/implement-issue` にまとめてある。PR を1本レビューするときは `/review-pr`。

## 書き方

- 画面の言葉、コメント、コミット、PR、シナリオは日本語。利用者に見える言葉は平易に。
- コメントは「なぜそうしているか」だけを書く。
- 例外を握りつぶさない。失敗は画面か記録に出す。
- 外部ライブラリは足さない（Python は標準ライブラリのみ、Swift は Apple のフレームワークのみ）。CI の道具は `requirements-ci.txt` にだけ足す（`.claude/rules/python.md`）。
