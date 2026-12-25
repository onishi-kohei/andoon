# ドキュメントをコードに合わせる

コードを変えたら、同じ PR でドキュメントも合わせる。ずれたまま main に入れない。

## 何が正か

| 内容 | 正 | ドキュメント側 |
|---|---|---|
| 振る舞いの約束 | `features/*.feature` | README と仕様書の文章 |
| 種類（きっかけ、絞り込める種類、やること、差し込める言葉、権限、ひな形）と設定の初期値 | コード（`andoon/workflows.py`、`andoon/config.py`、`andoon/engine.py` の `TIMEOUT`） | README の生成部分、仕様書の表 |
| シナリオとテストの件数、CI が使う Python の版 | `features/`、`tests/`、`.github/workflows/ci.yml`（`scripts/docdata.py` の `checks`、`ci_pythons` が数える） | 仕様書の「検証状況」 |
| 使い方、理由、注意、画面の説明 | README（`README.md`）と仕様書（`docs/spec/build.py`）の文章 | — |
| 開発の決まりと手順 | `.claude/`、`docs/automation.md` | — |

## 生成部分は手で書き換えない

- README の、次の2行で囲んだ部分は `scripts/sync-docs.py` がコードから作る。手で書き換えても、次の生成で元に戻る。内容を変えたいときは、元のコードか、`scripts/sync-docs.py`（表の形）を変える。

      <!-- 生成: 名前 ここから（手で書き換えない。python3 scripts/sync-docs.py で作り直す） -->
      <!-- 生成: ここまで -->

- 生成部分にある内容（種類の一覧、初期値の数字）を、目印の外の文章にもう一度書かない。「設定の初期値の表」のように指す。
- 仕様書のきっかけ・やること・ひな形・権限・設定項目の表も、`docs/spec/build.py` が同じ元（`scripts/docdata.py`）から作る。build.py に書くのは、コードにない説明だけ（`EVENT_NOTE`、`STEP_NOTE`、`ACCESS_NOTE`、`SETTINGS` など、キーごとの辞書）。コードに種類や設定を足して説明がないと、仕様書の生成が例外で止まり、`bash scripts/check.sh` が失敗する。
- 生成部分のずれは、自動マージの直前に CI が直して PR に積む（コミット「ドキュメントをコードに合わせる（自動）」）。`bash scripts/check.sh` はずれを表示するだけで、失敗にはしない。
- 自動の直しが動いたあとは、実行の一覧に、`github-actions[bot]` が起こしたジョブ 0 本の failure の実行が1本残ることがある（直しの push でできた `pull_request` の実行。ジョブは動いていない）。CI が落ちたのではないので、直さなくてよい。やり直しも要らない。
- 直しの push の直後は、マージの1回目が失敗してやり直すことがある（10秒おきに6回まで）。ログに失敗の行が出ていても、ジョブが success ならマージできている。
- `reviewed` がない間と `hold` が付いている間は自動マージしないので、この直しも動かない（`automerge` のジョブごと動かない）。自動マージを通さずに本人がマージする PR では、手元で `python3 scripts/sync-docs.py` を実行し、書き換わった README をコミットに含める。

## 文章は、変更と同じ PR で直す

機械的に作れない文章は、実装する人（Claude）が直す。振る舞い・画面・設定・手順を変えたら、下の表で直す場所を確かめる。

| 変えたもの | 直す場所 |
|---|---|
| きっかけ・やること・絞り込める種類・権限を足した、変えた | `docs/spec/build.py` の説明の辞書（`EVENT_NOTE`、`STEP_NOTE`、`ACCESS_NOTE`）、README の「3. ワークフローを組む」と関係する節の文章、`.claude/CLAUDE.md` の構成（ファイルを足したとき） |
| ひな形を足した、変えた | 表は生成される。仕様書の `TEMPLATE_NOTE`（補足が要るとき） |
| 設定の項目や初期値を足した、変えた | `scripts/sync-docs.py` の `SETTINGS`（README に載せるか）、`docs/spec/build.py` の `SETTINGS`（範囲・形式）、README の「2. つなぐ」など設定に触れる文章 |
| 実行・確認・歯止めの振る舞いを変えた | 仕様書の「実行と確認」「受信」「異常時」の章、README の「勝手に動きすぎないための仕組み」「データの扱い」 |
| 画面を変えた | 仕様書の「画面」の章、README の手順のうち画面の言葉を引いている所 |
| 外のサービスとのつなぎ方や必要な権限を変えた | README の「2. つなぐ」、仕様書の「連携と権限」の章 |
| ファイルを足した、役割を変えた | `.claude/CLAUDE.md` の構成、README の「中身」 |
| CI、チェック、開発の手順を変えた | `.claude/rules/`、`.claude/skills/`、`docs/automation.md`、`.github/pull_request_template.md`、README の「開発の進め方」 |

## PR を出す前に

1. `python3 scripts/sync-docs.py` を実行し、書き換わった README をコミットに含める。
2. 上の表で、文章の直し漏れがないかを確かめる。
3. `bash scripts/check.sh` を通す。

変更と関係なく全体のずれを洗い出すときは、スキル `/sync-docs` を使う。
