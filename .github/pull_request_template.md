Closes #

## 何を変えたか

## 足した・変えたシナリオ

## 画面の変更（before / after）

<!-- 見てほしい所があれば、下の目印より上に書く。目印の2行と、その間は消さない・書き換えない。
     CI が画面を撮ったあと、main の画像（before）とこの PR の画像（after）を、目印の間に入れる。
     画面を変えていない PR では、CI が「画面の変更なし」と書く。 -->

<!-- 画面: ここから（この行から「ここまで」の行までは CI が書き換える。手で書かない） -->
（CI が画面を撮り終えると、ここに before / after の画像が入ります）
<!-- 画面: ここまで -->

## どう確かめたか

- [ ] `bash scripts/check.sh` が通った
- [ ] 先にシナリオを書き、失敗を見てから実装した（振る舞いを変えない変更は `no-behavior-change`）
- [ ] `python3 scripts/sync-docs.py` を実行した（README の生成部分）
- [ ] 振る舞い・画面・設定・手順を変えた場合、README・仕様書・`.claude/` の文章を直した（.claude/rules/docs.md の対応表）
- [ ] 画面を変えた場合、CI が説明に入れた before / after の画像を開いて、自分の目で見た
- [ ] 「安全の約束」（.claude/rules/safety.md）に触れる場合、`hold` を付けた
- [ ] `reviewed` は付けていない（付けるのは、実装とは別のエージェント。.claude/rules/review.md）

## 確かめられなかったこと
