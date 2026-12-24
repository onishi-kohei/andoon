---
paths:
  - "macos/**"
  - "tests/bridge/**"
  - "build.sh"
  - "scripts/screens.sh"
---

# 画面（Swift）

- Mac のない環境では Swift をビルドできない。`macos/` を変えたら、PR の CI（「Mac でのビルドと動作」）の結果を必ず確かめ、失敗していたら直す。
- `Backend.swift` は Foundation だけで書く。`tests/bridge/main.swift` と一緒に、画面なしでコンパイルして動かすため。
- `App.swift` は macOS 13 で使える API だけを使う。`-swift-version 5` でビルドしている。
- 画面の状態は `Model`（`@MainActor`）に置き、裏側への命令は `model.send` を通す。画面から直接ファイルやネットワークに触れない。
- 見た目を変えたら、CI が置くスクリーンショットを取り出して自分の目で確かめる。

      git fetch origin screens/pr-番号 && git --work-tree=/tmp/shots checkout FETCH_HEAD -- . && git reset -q

  撮っているのは見本データでの5画面（知らせ、確認待ち、ワークフロー、実行の記録、設定）。main の最新は `screens/main`。
- CI は、見本での起動時にウィンドウが1つ以上出ていることも確かめる（`scripts/screens.sh`）。
