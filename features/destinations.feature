# language: ja
機能: 送り先は決まったサービスだけ
  メールアドレスとトークンを付けて送る相手は、Atlassian なら atlassian.net のサイトだけ。

  シナリオ: Atlassian のサイトは atlassian.net だけで、ほかの宛先を指す値では保存を断る
    もし 設定画面で Atlassian のサイトを「https://example.com/x.atlassian.net」にして保存する
    ならば 保存は断られ、断りの文に「https://会社名.atlassian.net」とある
    かつ 設定ファイルのどこにも「example.com」は書かれていない

  シナリオ: Atlassian のサイトの大文字と末尾の「/」は、そろえて保存する
    もし 設定画面で Atlassian のサイトを「https://Acme.Atlassian.NET/」にして保存する
    ならば 設定画面の Atlassian のサイトは「https://acme.atlassian.net」

  シナリオ: 設定ファイルに atlassian.net 以外のサイトが書かれていたら、どこにも送らず、画面に出す
    前提 設定ファイルに、Atlassian のサイト「https://example.com/x.atlassian.net」と Jira のプロジェクト「PAY」が書かれている
    かつ キーチェーンに「atlassian」のトークンがある
    もし アプリを起動する
    かつ 設定どおりの相手に、新着を見に行き、接続も確認する
    ならば 外への通信は 0 回
    かつ エラー「atlassian.site」が出ている
    かつ 設定画面の Atlassian のサイトは「」
    かつ 「config.json.bak」に「example.com」が残っている
