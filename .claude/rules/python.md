---
paths:
  - "andoon/**"
  - "tests/**"
---

# 裏側（Python）

- Python 3.9 で動くこと。利用者の Mac では `/usr/bin/python3`（3.9）で動かす。`match` 文や `X | Y` の型表記は使わない。
- 標準ライブラリだけを使う。
- 標準ライブラリだけ、はアプリ（`andoon/`）の決まり。CI と手元のチェックで使う道具（いまは lint の `ruff` だけ）は別で、版とハッシュを決めたロックファイル `requirements-ci.txt` に書く。アプリの配布物には入らない。
  - CI は `pip install --require-hashes --only-binary :all: -r requirements-ci.txt` でだけ入れる。`ci.yml` に `pip install 名前` を直接書かない（`tests/test_scripts.py` が落とす）。
  - ロックファイルは手で書き換えない。版を上げる・道具を足すときは `python3 scripts/lock-ci.py 名前==版`（PyPI から、CI が使う環境の配布物のハッシュを取って書き直す。依存があるものは、依存も `名前==版` で一緒に指定する）。そのあと `python3 -m pip install --require-hashes --only-binary :all: -r requirements-ci.txt` で手元にも入れ、`bash scripts/check.sh` を通す。
  - 道具を足すのは、Issue に明記されているときだけ。PR に `hold` を付ける。
  - `bash scripts/check.sh` は、手元の版がロックファイルと違うと知らせる（止めはしない）。知らせが出たら、上のコマンドで合わせてから lint の結果を信じる。
  - Dependabot が版を上げる PR を出すことがある（`.github/dependabot.yml`）。ハッシュが CI の環境の分より多く書かれていたら、そのブランチで `python3 scripts/lock-ci.py` を実行して書き直す。
- 外のサービスを呼ぶのは `sources.py` だけ、Claude を呼ぶのは `engine.py` だけ。テストとシナリオでは、どちらも代役に差し替える。
- 画面との会話（`host.py`）に項目を足したら、`macos/Backend.swift` の型も合わせる。キーは裏側が snake_case、画面が camelCase で、自動で変換される。
- 設定（`config.py` の `DEFAULTS`）に項目を足したら、画面の `Config` と設定画面、README、仕様書も合わせる。
- ワークフローの定義（`workflows.py`）に種類や欄を足したら、検査（`normalize`）、編集画面の選択肢（`catalog`）、画面の `Step`・`Trigger` も合わせる。
- 失敗は `SourceError`・`EngineError`・`BudgetError`・`WorkflowError` で伝え、画面か記録に出す。
