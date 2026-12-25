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

  PR の説明にも、CI が main の画像（before）と並べて入れる（`.claude/rules/issues.md` の「画面の before / after」）。どこを変えたか・見て分かったことは、説明の目印より上に書く。
  撮っているのは見本データでの5画面（知らせ、確認待ち、ワークフロー、実行の記録、設定）と、編集画面の6枚（`editor-slack-places.png`: Slack のきっかけで場所を1つ選んだ状態、`editor-slack-reply.png`: 「元の場所に返信する」の文面の入力欄、`editor-github-kinds.png`: 種類の多い GitHub のきっかけ、`editor-no-places.png`: 場所の選択肢が1つもないときの案内、`editor-switched.png`: きっかけを切り替えて場所の選択が外れ、「すべて」になったことの表示、`editor-manual.png`: きっかけに「自分で始める」を選んだところ）、設定画面で目のボタンを押してトークンを1つ表示した状態（`settings-secret-shown.png`。写るのは見本用の作りものの値）、設定を読み込めなかったときの設定画面（`settings-load-failed.png`）、一覧の「実行」を開いて文章を入れた状態（`manual-start.png`）、その文章が上限の字数を超えた状態（`manual-start-over.png`）。main の画面は `screens/main`（最新より古いことがある。`.claude/rules/issues.md`）。
- CI は、見本での起動時にウィンドウが1つ以上出ていることも確かめる（`scripts/screens.sh`）。編集画面は、アプリが標準エラーに書く `editor: ok ID … unchanged=true` の行で、実際に出たことと、ワークフローが変わっていないことを確かめる。
- 編集画面を開いた状態で起動する引数は `--demo --edit ワークフローのID [--edit-place 場所のID] [--edit-no-places] [--edit-switch きっかけ]`（`--edit-switch` は、開いたあとに「何が起きたら」のメニューで別のきっかけを選ぶ。`--edit-no-places` は、画面が持つ場所の選択肢を空にして、設定に受け取る場所がないときの見た目にする。設定は変えない）。見本データ（`--demo`）のときだけ効く（`Backend.swift` の `LaunchEdit`。`tests/bridge/main.swift` が確かめる）。開くだけで、保存も削除もしない。撮影のための引数を足すときも、本物のデータでは効かないようにし、裏側に何も送らない。
- Optional の状態を画面に渡すとき、`Binding($optional)`（強制アンラップ）は使わない。nil にした直後の再描画で落ちる。`present($optional, or: 値)` を使う。
- 画面の操作で起きる不具合は、`@mac` のシナリオ（`features/screens.feature`）で確かめる。操作は `App.swift` の `selfTest` に足し、`--demo --selftest 名前` で動かす（`editor-cancel`、`editor-save`、`editor-delete`、`editor-multiline`、`editor-kinds-all`、`editor-kinds-one`、`editor-kinds-keep`、「この言葉を含むときだけ」の欄に実際に文字を入れる `editor-words-return`、`editor-words-typing`、「何が起きたら」のメニューで実際にきっかけを選ぶ `editor-switch-service`、`editor-switch-jira`、「自分で始める」のワークフローを作って一覧の「実行」に文章を入れる `manual-start`（続けて2回押す）、`manual-start-open`（押さずに開いたまま終え、CI が撮る）、`manual-start-over`（上限より長い文章を入れて押し、開いたまま終える）、設定画面の目のボタンの `secret-toggle`、`secret-timeout`、`secret-leave`、設定を読み込めなかったときの `settings-load-failure`、`settings-load-retry`）。`bash scripts/check.sh mac` がビルドのあとに実行する。書き方は `.claude/rules/bdd.md`。
- 自己テスト（`--selftest`）も、見本データ（`--demo`）のときだけ動く。本物のデータで動くと、保存してあるワークフローを本当に消したり足したりするため。`--demo` がなければ何も操作せず、標準エラーに `selftest: ng 名前 理由` を1行書く。確かめるのは2か所: 引数を読む所（`Backend.swift` の `LaunchCheck`。`tests/bridge/main.swift` が確かめる）と、動かす所（`selfTest` が、待ち直しのたびと操作の直前に `model.demo` を見る。「見本を終わる」で本物に切り替わったあとは動かない）。自己テストを足すときは、この入口を通し、`model.demo` の確認より前に裏側へ何も送らない。
- `--selftest` と `--edit` は並べない。同じ編集画面（`model.editing`）を取り合うので、並べるとどちらも動かさず、`selftest: ng 名前 --edit と一緒には使えません` を書く。
- 自己テストは、編集画面が実際に描かれたこと（`model.editorShown`）を待ってから操作する。描かれなければ `ng` にする。
- トークンの値を画面で扱うのは、設定画面の目のボタンだけ。取った値は設定画面の `@State` にだけ持ち、隠すときに捨てる。`Model`・`AppState` に置かない。`print`・`fputs`・エラー文・通知に渡さない。自動チェックと撮影は、見本データ（作りものの値）でだけ行う。
- 設定画面が持つ設定は `Backend.swift` の `LoadedSettings` を通す。読み込みを始めたら前の中身を捨て、読めた設定だけを保存に使う（見本の設定が本当の `config.json` に書かれないように。`tests/bridge/main.swift` が確かめる）。
