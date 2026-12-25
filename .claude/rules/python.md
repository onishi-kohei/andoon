---
paths:
  - "andoon/**"
  - "tests/**"
---

# 裏側（Python）

- Python 3.9 で動くこと。利用者の Mac では `/usr/bin/python3`（3.9）で動かす。`match` 文や `X | Y` の型表記は使わない。
- 標準ライブラリだけを使う。
- lint の `ruff` は、CI では版を固定して入れている（`.github/workflows/ci.yml` の `ruff==版`。2か所）。版を上げるときは、Issue を立て、2か所を同じ版に書き換え、その版で `python3 -m ruff check .` が通ることを手元で確かめてから PR にする。
- 外のサービスを呼ぶのは `sources.py` だけ、Claude を呼ぶのは `engine.py` だけ。テストとシナリオでは、どちらも代役に差し替える。
- 画面との会話（`host.py`）に項目を足したら、`macos/Backend.swift` の型も合わせる。キーは裏側が snake_case、画面が camelCase で、自動で変換される。
- 設定（`config.py` の `DEFAULTS`）に項目を足したら、画面の `Config` と設定画面、README、仕様書も合わせる。
- ワークフローの定義（`workflows.py`）に種類や欄を足したら、検査（`normalize`）、編集画面の選択肢（`catalog`）、画面の `Step`・`Trigger` も合わせる。
- 失敗は `SourceError`・`EngineError`・`BudgetError`・`WorkflowError` で伝え、画面か記録に出す。
