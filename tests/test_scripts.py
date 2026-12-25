"""scripts/ に置いた、開発用の小さなスクリプトのテスト。"""
import contextlib
import importlib.util
import io
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "scripts")
sys.path.insert(0, SCRIPTS)

import automerge  # noqa: E402
import docdata  # noqa: E402
import pr_screens  # noqa: E402
from closing_issues import closing_issues  # noqa: E402


class ClosingIssuesTest(unittest.TestCase):
    def test_本文の先頭の_Closes_を拾う(self):
        self.assertEqual(closing_issues("Closes #14\n\n## 何を変えたか\n- いろいろ"), [14])

    def test_複数あれば_出てきた順にすべて拾う(self):
        self.assertEqual(closing_issues("Closes #14\nFixes #3 と Resolves #21 も。"), [14, 3, 21])

    def test_使える言葉は9つ(self):
        for word in ["Close", "Closes", "Closed", "Fix", "Fixes", "Fixed", "Resolve", "Resolves", "Resolved"]:
            with self.subTest(word=word):
                self.assertEqual(closing_issues("%s #5" % word), [5])

    def test_大文字小文字は問わない(self):
        self.assertEqual(closing_issues("closes #1\nCLOSES #2\nfIxEd #3"), [1, 2, 3])

    def test_言葉のあとのコロンと_日本語の続きを許す(self):
        self.assertEqual(closing_issues("Closes: #7\nこの PR は Fixes #8を直します。"), [7, 8])

    def test_同じ番号は1回だけ(self):
        self.assertEqual(closing_issues("Closes #14\n...\ncloses #14"), [14])

    def test_該当がなければ空(self):
        self.assertEqual(closing_issues("#14 に関連する変更。Issue 15 も参照。"), [])
        self.assertEqual(closing_issues(""), [])
        self.assertEqual(closing_issues(None), [])  # 本文のない PR は、API が null を返す

    def test_シャープのない数字は拾わない(self):
        self.assertEqual(closing_issues("Closes 14\nFixes issue 15\nResolves # 16"), [])

    def test_ほかの単語の一部や_言葉のない番号は拾わない(self):
        self.assertEqual(closing_issues("encloses #3\nprefix #4\nunresolved #5\nCloses #6, #7"), [6])

    def test_言葉と番号の間は_同じ行の空白だけを許す(self):
        self.assertEqual(closing_issues("Closes#3\nFixes:#4\nResolves \t #5"), [5])
        self.assertEqual(closing_issues("Closes\n#3\n\nFixes:\r\n#4\n\nResolves \n #5"), [])

    def test_ハイフンやアンダースコアに続く言葉は拾わない(self):
        self.assertEqual(closing_issues("auto-closes #3\npre-fix #4"), [])
        self.assertEqual(closing_issues("_Closes #3 の例_\nauto_fix #4"), [])

    def test_桁の多すぎる番号は_落ちずに無視して_ほかは拾う(self):
        # Python は 4300 桁を超える数字を整数にできず、例外で落ちる。落ちると、同じ本文のほかの Issue も閉じられない
        for digits in ["9" * 11, "9" * 5000]:
            with self.subTest(digits=len(digits)):
                self.assertEqual(closing_issues("Closes #%s\nCloses #14" % digits), [14])
        self.assertEqual(closing_issues("Closes #" + "9" * 10), [9999999999])
        self.assertEqual(closing_issues("Closes #0014\nFixes #%s3\nResolves #%s" % ("0" * 5000, "0" * 5000)), [14, 3])

    def test_よそのリポジトリの指定や_番号に続く文字があるものは拾わない(self):
        self.assertEqual(closing_issues("Closes someone/else#9\nFixes #10abc\nCloses #0"), [])

    def test_本文に記号が入っていても_番号だけを返す(self):
        body = "Closes #14\n`$(rm -rf /)` \"; echo 'x' && fixes #2; exit 1 #\n"
        self.assertEqual(closing_issues(body), [14, 2])

    def test_インラインコードの中の言葉は拾わない(self):
        # PR #15 で起きた形: 説明の例として書いた言葉で、関係のない Issue が閉じた
        body = "Closes #14\n\n## 確かめられなかったこと\n- `Closes #6, #7` のような書き方は、1つめだけを拾う。"
        self.assertEqual(closing_issues(body), [14])

    def test_バッククォートを重ねたインラインコードの中も拾わない(self):
        self.assertEqual(closing_issues("例: `` ` の入った Fixes #6 の例`` です。"), [])

    def test_コードブロックの中の言葉は拾わない(self):
        for fence in ["```", "~~~", "````", "```text"]:
            with self.subTest(fence=fence):
                close = fence.rstrip("tex")
                body = "Closes #14\n\n%s\nCloses #6\nfixes #7\n%s\n" % (fence, close)
                self.assertEqual(closing_issues(body), [14])

    def test_コードブロックは_字下げや空行や別の記号の行があっても_閉じる行まで続く(self):
        body = "  ```\n  Closes #6\n\n  ~~~\n  Fixes #7 `\n  ```\nResolves #8\n"
        self.assertEqual(closing_issues(body), [8])

    def test_コードブロックは_開く行より短い記号の行では閉じない(self):
        self.assertEqual(closing_issues("````\n```\nCloses #6\n```\nFixes #7\n````\nResolves #8\n"), [8])

    def test_コードブロックは_4文字以上深い字下げの記号の行では閉じない(self):
        self.assertEqual(closing_issues("```\n    ```\nCloses #6\n```\nResolves #8\n"), [8])

    def test_コードブロックは_記号のあとに文字が続く行では閉じない(self):
        self.assertEqual(closing_issues("```\nCloses #6\n```text\nFixes #7\n```\nResolves #8\n"), [8])

    def test_1行に収まる_3つ重ねのバッククォートは_インラインコードとして扱う(self):
        # コードブロックの始まりと取り違えると、そのあとの地の文の言葉まで拾わなくなる
        self.assertEqual(closing_issues("```Closes #6``` は例。\n\nFixes #7\n\n```\nx\n"), [7])

    def test_箇条書きや引用の中のコードブロックも_中は拾わず_後ろは拾う(self):
        for body in [
            "- ```sh\n  Closes #6\n  ```\n\n## 次の見出し\n\nCloses #14\n",
            "1. ```\n   Closes #6\n   ```\n\nCloses #14\n",
            "- 項目\n  - ```\n    Closes #6\n    ```\n\nCloses #14\n",
            "- 項目\n\n    ```\n    Closes #6\n    ```\n\nCloses #14\n",
            "> ```\n> Closes #6\n> ```\n\nCloses #14\n",
        ]:
            with self.subTest(body=body):
                self.assertEqual(closing_issues(body), [14])

    def test_囲みの行がそろっていなければ_コードブロックとして除かない(self):
        # どこがコードか決められないときに除くと、閉じるはずの Issue が残り、気づきにくい
        for body in [
            "```\nCloses #14\n",
            "```\nx\n```\n\nCloses #14\n\n```\nx\n",
            "- ```\n  x\n\nCloses #14\n\n  ```\nx\n",
            "> ```\n> x\n\nCloses #14\n\n```\nx\n",
            "<pre>\n```\n</pre>\n\nCloses #14\n\n```\nx\n```\n",
            "   ```\nx\n```\n\nCloses #14\n\n```\nx\n```\n",
        ]:
            with self.subTest(body=body):
                self.assertEqual(closing_issues(body), [14])

    def test_HTML_コメントの中の囲みの行は_コードブロックの始まりにしない(self):
        self.assertEqual(closing_issues("<!--\n```\n-->\n\nCloses #14\n"), [14])
        self.assertEqual(closing_issues("<!--\n```\n-->\n\nCloses #14\n\n```sh\nFixes #6\n```\n"), [14])

    def test_別の行のバッククォートとは対にしない(self):
        for body in [
            "- 片方だけの ` がある\n- Closes #14 と ` がある\n",
            "## 見出しに `\nCloses #14 と ` がある\n",
            "| ` | x |\n| Closes #14 | ` |\n",
        ]:
            with self.subTest(body=body):
                self.assertEqual(closing_issues(body), [14])

    def test_前の行から続くインラインコードの後ろの言葉を拾う(self):
        # 2行目だけを見ると「` Closes #14 `」が囲まれているように見える
        self.assertEqual(closing_issues("例は `a\nb` で、Closes #14 と `c` がある\n"), [14])
        self.assertEqual(closing_issues("例は `a\nb` で、Closes #14 と `c\nd` がある\n"), [14])

    def test_打ち消したバッククォートは_インラインコードを始めない(self):
        self.assertEqual(closing_issues("記号の \\` と Closes #14 と ` がある"), [14])
        self.assertEqual(closing_issues("`\\` と `Fixes #6` と Closes #14"), [14])

    def test_記号が大量に並ぶ本文でも_すぐに終わる(self):
        # だれでも PR を書けるので、本文の作りしだいで自動マージが止まらないようにする。
        # 65536 は GitHub の本文の長さの上限。ふつうは1秒もかからないが、CI の遅い機械のために余裕を持たせる
        size = 65536
        growing = "".join("`" * n + " " for n in range(1, 360))
        unmatched = "".join("`" * n + " " for n in range(2, 120)) + "`x\n" * 20000
        for name, unit in [
            ("長さの違う並び", growing), ("相手のない並びのあとに短い並び", unmatched), ("短い並び", "` "), ("長短の繰り返し", "` `` ``` "),
            ("行ごと", "`\n"), ("打ち消し", "\\` "), ("囲みの行", "```\n"), ("チルダ", "~"), ("引用", ">"),
            ("箇条書き", "- "), ("空白", " "), ("コードと言葉", "`a` fix #1 "), ("コメント", "<!--\n"),
        ]:
            with self.subTest(name=name):
                body = (unit * (size // len(unit) + 1))[:size]
                code = "import sys; sys.path.insert(0, %r); import closing_issues as c; c.closing_issues(sys.stdin.read())"
                subprocess.run([sys.executable, "-c", code % SCRIPTS], input=body.encode(), check=True, timeout=20)

    def test_打ち消した円記号のあとのバッククォートは_インラインコードを始める(self):
        self.assertEqual(closing_issues("\\\\`Fixes #6` と Closes #14"), [14])

    def test_対にならないバッククォートの影響は_次の項目や見出しやコードブロックの後ろに及ばない(self):
        for body in [
            "- 片方だけの ` がある\n- `Fixes #6` は例\n- Closes #14\n",
            "片方だけの ` がある\n## `Fixes #6` の例\nCloses #14\n",
            "片方だけの ` がある\n```\nx\n```\n`Fixes #6` は例。Closes #14\n",
        ]:
            with self.subTest(body=body):
                self.assertEqual(closing_issues(body), [14])

    def test_コードを除いた前後の文字をつなげて_言葉にしない(self):
        self.assertEqual(closing_issues("Clo`x`ses #6\nFixes `x`#7\nCloses #14"), [14])

    def test_タブの字下げは_4文字と数える(self):
        self.assertEqual(closing_issues("```\n\t```\nCloses #6\n```\nResolves #8\n"), [8])

    def test_改行が_CRLF_でも_コードの書式の中は拾わない(self):
        body = "Closes #14\r\n\r\n```\r\nCloses #6\r\n```\r\n`Fixes #7` と Resolves #8\r\n"
        self.assertEqual(closing_issues(body), [14, 8])

    def test_コードの書式の前後にある地の文の言葉は_これまでどおり拾う(self):
        body = (
            "Closes #14\n`scripts/check.sh` を直した。Fixes #3 も。\n\n"
            "```\nbash scripts/check.sh\n```\nResolves: #21\n\n"
            "~~~\npython3 -m unittest\n~~~\nclosed #9 と `x` の後ろの fix #10\n"
        )
        self.assertEqual(closing_issues(body), [14, 3, 21, 9, 10])

    def test_対にならないバッククォートは_コードの書式にしない(self):
        # 片方だけのバッククォートで、そのあとの言葉がすべて無視されると、閉じるはずの Issue が残る
        self.assertEqual(closing_issues("ここに ` が1つ。Closes #14"), [14])
        self.assertEqual(closing_issues("`` と ` は数が合わない。Closes #14"), [14])
        self.assertEqual(closing_issues("`` と Closes #14 と ` は数が合わない。"), [14])
        self.assertEqual(closing_issues("段落1に ` が1つ。\n\nCloses #14 と ` がもう1つ。"), [14])
        self.assertEqual(closing_issues("ここに ` が1つ。\n\n`Closes #6` は例。Fixes #14"), [14])

    def test_コマンドとして_標準入力の本文から1行に1つずつ出す(self):
        done = subprocess.run(
            [sys.executable, os.path.join(SCRIPTS, "closing_issues.py")],
            input="Closes #14\r\n日本語の説明。Fixes #3\r\n".encode("utf-8"),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True,
        )
        self.assertEqual(done.stdout.decode().split(), ["14", "3"])
        self.assertEqual(done.stderr, b"")

    def test_コマンドとして_UTF_8_でないバイトがあっても_落ちずに拾う(self):
        done = subprocess.run([sys.executable, os.path.join(SCRIPTS, "closing_issues.py")], input=b"\xff\xe3\x81 Closes #14\n", stdout=subprocess.PIPE, check=True)
        self.assertEqual(done.stdout.split(), [b"14"])


def _tree(logs=None, **files):
    """GitHub の git/trees の応答の形。名前=中身の印（同じ印なら同じ画像）。logs は起動の記録（.log）がある画面。"""
    names = [name.replace("_", "-") for name in files]
    return {"tree": [{"path": name.replace("_", "-") + ".png", "type": "blob", "sha": mark * 40} for name, mark in files.items()]
            + [{"path": name + ".log", "type": "blob", "sha": "9" * 40} for name in (names if logs is None else logs)]}


class FakeGh:
    """gh の代役。呼ばれ方を覚え、決めた応答を返す。fail に入れた種類の呼び出しは、その (終了コード, 標準出力, 標準エラー) にする。"""

    BEFORE = "b" * 40
    AFTER = "a" * 40

    def __init__(self, body="Closes #64\n\n## 何を変えたか\n大事な本文\n", changed="macos/App.swift\n", before=None, after=None, fail=None):
        self.pr = {"number": 66, "body": body}
        self.changed = changed
        self.before = _tree(notices="1", flows="2") if before is None else before
        self.after = _tree(notices="3", flows="4") if after is None else after
        self.fail = fail or {}
        self.calls = []
        self.patched = []

    SERVER_ERROR = (1, '{"message":"Server Error","documentation_url":"https://docs.github.com/rest"}', "gh: Server Error (HTTP 500)\n")
    NOT_FOUND = (1, '{"message":"Not Found","status":"404"}', "gh: Not Found (HTTP 404)\n")

    def kind(self, args):
        path = [a for a in args if a.startswith("repos/")][0]
        if "PATCH" in args:
            return "patch"
        if path.endswith("/files"):
            return "files"
        if "/git/ref/" in path:
            return "ref"
        if "/git/trees/" in path:
            return "before-tree" if path.endswith(self.BEFORE) else "after-tree"
        return "pr"

    def __call__(self, args, stdin=None):
        kind = self.kind(args)
        self.calls.append(kind)
        if kind in self.fail:
            return self.fail[kind]
        if kind == "patch":
            self.patched.append(json.loads(stdin))
            return 0, "", ""
        if kind == "files":
            return 0, self.changed, ""
        if kind == "ref":
            return 0, json.dumps({"ref": "refs/heads/screens/main", "object": {"sha": self.BEFORE}}), ""
        if kind == "pr":
            return 0, json.dumps(self.pr), ""
        return 0, json.dumps(self.before if kind == "before-tree" else self.after), ""


class PrScreensTest(unittest.TestCase):
    """PR の説明に、画面の before / after を入れる（scripts/pr_screens.py）。"""

    REPO = "someone/app"
    BEFORE = "b" * 40
    AFTER = "a" * 40
    START = pr_screens.START
    END = pr_screens.END

    def block(self, before=None, after=None, changed=("macos/App.swift",), before_sha=BEFORE, after_sha=AFTER):
        before = _tree(notices="1", flows="2") if before is None else before
        after = _tree(notices="3", flows="4") if after is None else after
        return pr_screens.build_block(self.REPO, before_sha, before, after_sha, after, list(changed))

    # --- 貼る中身

    def test_画像は_ブランチ名ではなくコミットを指す(self):
        text, ok = self.block()
        self.assertTrue(ok)
        self.assertIn('src="https://github.com/someone/app/blob/%s/notices.png?raw=true"' % self.BEFORE, text)
        self.assertIn('src="https://github.com/someone/app/blob/%s/notices.png?raw=true"' % self.AFTER, text)
        self.assertNotIn("screens/pr-", text)
        self.assertNotIn("blob/screens", text)

    def test_画面ごとに_before_と_after_が同じ行に並ぶ(self):
        text, _ = self.block()
        rows = [line for line in text.splitlines() if line.startswith("<tr><td>")]
        self.assertEqual(len(rows), 2)
        for row, name in zip(rows, ["notices", "flows"]):  # アプリの画面の並び順
            self.assertLess(row.index("%s/%s.png" % (self.BEFORE, name)), row.index("%s/%s.png" % (self.AFTER, name)))

    def test_画面のファイルを変えた_PR_では_開いた状態で見せる(self):
        text, _ = self.block(changed=["README.md", "macos/App.swift"])
        self.assertIn("<details open>", text)
        self.assertNotIn("画面の変更なし", text)

    def test_画面のファイルを変えていない_PR_では_変更なしと書いて折りたたむ(self):
        text, ok = self.block(changed=["andoon/core.py", "docs/macos/x.md"])
        self.assertTrue(ok)
        self.assertIn("画面の変更なし", text)
        self.assertIn("<details>", text)
        self.assertNotIn("<details open>", text)

    def test_名前を変えて_macos_から出したファイルも_画面の変更に数える(self):
        text, _ = self.block(changed=["tools/Old.swift", "macos/Old.swift"])
        self.assertIn("<details open>", text)

    def test_新しい画面は_before_なしと書く(self):
        text, _ = self.block(after=_tree(notices="3", flows="4", editor_slack="5"))
        row = [line for line in text.splitlines() if "editor-slack.png" in line]
        self.assertEqual(len(row), 1)
        self.assertIn("新しい画面", row[0])
        self.assertNotIn(self.BEFORE, row[0])
        self.assertIn(self.AFTER, row[0])

    def test_なくなった画面は_after_なしと書く(self):
        text, _ = self.block(after=_tree(notices="3"))
        row = [line for line in text.splitlines() if "flows.png" in line]
        self.assertEqual(len(row), 1)
        self.assertIn("なくなった画面", row[0])
        self.assertIn(self.BEFORE, row[0])
        self.assertNotIn(self.AFTER, row[0])

    def test_中身がまったく同じ画像は_並べずに名前だけ挙げる(self):
        text, _ = self.block(before=_tree(notices="1", flows="2"), after=_tree(notices="1", flows="4"))
        self.assertNotIn("notices.png", text)
        self.assertIn("flows.png", text)
        self.assertRegex(text, "変わっていない画面.*知らせ")

    def test_main_の画像がまだないときは_すべて新しい画面にする(self):
        text, ok = self.block(before={}, before_sha="")
        self.assertTrue(ok)
        self.assertEqual(text.count("新しい画面"), 2)

    def test_画面を変えたのに撮れていなければ_そう書いて_失敗にする(self):
        text, ok = self.block(after={}, after_sha="")
        self.assertFalse(ok)
        self.assertIn("撮れませんでした", text)
        self.assertNotIn("<img", text)

    def test_画面を変えていなければ_撮れていなくても失敗にしない(self):
        text, ok = self.block(after={}, after_sha="", changed=["README.md"])
        self.assertTrue(ok)
        self.assertIn("撮れませんでした", text)

    def test_png_以外と_フォルダの中と_変わった名前のファイルは載せない(self):
        after = {"tree": [
            {"path": "notices.png", "type": "blob", "sha": "3" * 40},
            {"path": "notices.log", "type": "blob", "sha": "4" * 40},
            {"path": "sub", "type": "tree", "sha": "5" * 40},
            {"path": 'x"><script>.png', "type": "blob", "sha": "6" * 40},
            {"path": "Closes #1.png", "type": "blob", "sha": "7" * 40},
        ]}
        text, _ = self.block(before={}, before_sha="", after=after)
        self.assertEqual(text.count("<img"), 1)
        self.assertNotIn("script", text)
        self.assertEqual(closing_issues(text), [])

    def test_貼る中身に_閉じる言葉と番号も_目印も入らない(self):
        for kwargs in [{}, {"changed": ["README.md"]}, {"after": {}, "after_sha": ""}, {"before": {}, "before_sha": ""}]:
            text, _ = self.block(**kwargs)
            self.assertEqual(closing_issues(text), [])
            self.assertNotIn("#", text)
            self.assertEqual(pr_screens.find_markers("x\n" + text + "\n"), ([], []))

    # --- 説明の書き換え

    def fill(self, body, block="新しい中身\n2行め"):
        return pr_screens.fill(body, block)

    def test_目印の間だけを置き換え_ほかは1文字も変えない(self):
        head = "Closes #64\n\n## 何を変えたか\n- いろいろ  \n\n## 画面の変更（before / after）\n\n見てほしいのは設定画面です。\n"
        tail = "\n## 確かめられなかったこと\n\tなし\n\n\n"
        body = head + self.START + "\n古い中身\n" + self.END + "\n" + tail
        got = self.fill(body)
        self.assertEqual(got, head + self.START + "\n新しい中身\n2行め\n" + self.END + "\n" + tail)
        self.assertEqual(closing_issues(got), closing_issues(body))

    def test_2回実行しても同じ(self):
        for body in ["", "Closes #64\n\n説明", "説明\n", "説明\n\n", "a\n" + self.START + "\n" + self.END, "a\r\nb\r\n"]:
            with self.subTest(body=body):
                once = self.fill(body)
                self.assertEqual(self.fill(once), once)

    def test_中身が変われば_前の中身は残らない(self):
        once = self.fill("説明\n", "1回め")
        twice = self.fill(once, "2回め")
        self.assertNotIn("1回め", twice)
        self.assertEqual(twice, once.replace("1回め", "2回め"))

    def test_目印がなければ_本文をそのまま残して_末尾に見出しと目印つきで足す(self):
        for body in ["Closes #64\n\n説明", "説明\n", "説明\n\n\n", "説明  "]:
            with self.subTest(body=body):
                got = self.fill(body)
                self.assertTrue(got.startswith(body))
                added = got[len(body):]
                self.assertEqual(added.strip("\n"), "## 画面の変更（before / after）\n\n" + self.START + "\n新しい中身\n2行め\n" + self.END)
                self.assertTrue((body + added).split("## 画面")[0].endswith("\n\n"))  # 見出しの前は空行

    def test_本文が空でも_ないときも_足せる(self):
        want = "## 画面の変更（before / after）\n\n" + self.START + "\n新しい中身\n2行め\n" + self.END + "\n"
        self.assertEqual(self.fill(""), want)
        self.assertEqual(self.fill(None), want)  # 本文のない PR は、API が null を返す

    def test_改行が_CRLF_の本文でも_ほかを変えずに置き換える(self):
        body = "説明\r\n" + self.START + "\r\n古い\r\n" + self.END + "\r\nあと\r\n"
        self.assertEqual(self.fill(body), "説明\r\n" + self.START + "\r\n新しい中身\r\n2行め\r\n" + self.END + "\r\nあと\r\n")
        self.assertTrue(self.fill("説明\r\n続き").startswith("説明\r\n続き\r\n\r\n## 画面"))

    def test_目印のかっこの中の言葉が違っていても_同じ目印として扱う(self):
        body = "<!-- 画面: ここから（前の版の言い方） -->\n古い\n<!-- 画面: ここまで -->\n"
        self.assertEqual(self.fill(body), "<!-- 画面: ここから（前の版の言い方） -->\n新しい中身\n2行め\n<!-- 画面: ここまで -->\n")

    def test_目印が片方だけなら_書き換えずに止まる(self):
        for body in ["説明\n" + self.START + "\n中身\n", "説明\n" + self.END + "\n"]:
            with self.subTest(body=body):
                with self.assertRaises(pr_screens.FillError):
                    self.fill(body)

    def test_目印が2組あるか_順番が逆なら_書き換えずに止まる(self):
        pair = self.START + "\n中身\n" + self.END + "\n"
        for body in [pair + "間\n" + pair, self.END + "\n中身\n" + self.START + "\n", self.START + "\n" + pair]:
            with self.subTest(body=body):
                with self.assertRaises(pr_screens.FillError):
                    self.fill(body)

    def test_文の途中やコードの書式の中に書いた目印は_目印として扱わない(self):
        body = ("目印は `%s` と `%s` です。\n\n```\n%s\n%s\n```\n\n    %s\n" % (self.START, self.END, self.START, self.END, self.START))
        got = self.fill(body)
        self.assertTrue(got.startswith(body))
        self.assertEqual(got.count("新しい中身"), 1)
        self.assertEqual(self.fill(got), got)

    def test_説明が長さの上限を超えるなら_書き換えずに止まる(self):
        with self.assertRaises(pr_screens.FillError):
            self.fill("あ" * 65530)

    # --- 画面を撮れなかったとき、画面を消したとき

    def test_起動の記録はあるのに画像がない画面は_撮れなかったと書いて_画面を変えた_PR_では失敗にする(self):
        text, ok = self.block(after=_tree(logs=["notices", "flows"], notices="3"))
        self.assertFalse(ok)
        row = [line for line in text.splitlines() if "flows.png" in line]
        self.assertEqual(len(row), 1)
        self.assertIn("撮れませんでした", row[0])
        self.assertNotIn("なくなった画面", text)
        self.assertRegex(text, "撮れなかった画面.*ワークフロー")

    def test_画面を変えていない_PR_では_撮れなかった画面があっても_そう書くだけで失敗にしない(self):
        text, ok = self.block(after=_tree(logs=["notices", "flows"], notices="3"), changed=["README.md"])
        self.assertTrue(ok)
        self.assertIn("撮れませんでした", text)

    def test_撮るのをやめた画面_記録も画像もない_は_なくなった画面と書いて通す(self):
        text, ok = self.block(after=_tree(logs=["notices"], notices="3"))
        self.assertTrue(ok)
        self.assertIn("なくなった画面", text)
        self.assertNotIn("撮れませんでした", text)

    def test_新しく足した画面が撮れていなくても_撮れなかったと書く(self):
        text, ok = self.block(after=_tree(logs=["notices", "flows", "editor"], notices="3", flows="4"))
        self.assertFalse(ok)
        row = [line for line in text.splitlines() if "<code>editor</code>" in line]
        self.assertEqual(len(row), 1)
        self.assertIn("撮れませんでした", row[0])

    # --- 閉じていないコードの囲みのある説明

    def test_閉じていないコードの囲みがあっても_足すのは1回だけ(self):
        for body in ["説明\n```\nコード\n", "説明\n~~~~\nコード", "```\r\nコード\r\n"]:
            with self.subTest(body=body):
                once = self.fill(body, "1回め")
                self.assertTrue(once.startswith(body))
                self.assertEqual(pr_screens.find_markers(once)[0].__len__(), 1)  # 足した目印が、囲みの外にある
                twice = self.fill(once, "2回め")
                self.assertEqual(twice.count(pr_screens.HEADING), 1)
                self.assertEqual(twice, once.replace("1回め", "2回め"))
                self.assertEqual(self.fill(twice, "2回め"), twice)

    # --- GitHub とのやりとり（gh は代役）

    def run_with(self, gh, after=FakeGh.AFTER):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = pr_screens.run("someone/app", 66, after, gh)
        return code, err.getvalue()

    def test_説明を取り_目印の間だけを書き換えて_書き戻す(self):
        gh = FakeGh()
        code, _ = self.run_with(gh)
        self.assertEqual(code, 0)
        self.assertEqual(len(gh.patched), 1)
        self.assertEqual(list(gh.patched[0]), ["body"])
        self.assertTrue(gh.patched[0]["body"].startswith(gh.pr["body"]))
        self.assertIn("%s/notices.png" % gh.AFTER, gh.patched[0]["body"])
        self.assertIn("%s/notices.png" % gh.BEFORE, gh.patched[0]["body"])
        self.assertEqual(gh.calls[-1], "patch")

    def test_本文のない_PR_も扱える(self):
        gh = FakeGh(body=None)
        self.assertEqual(self.run_with(gh)[0], 0)
        self.assertTrue(gh.patched[0]["body"].startswith("## 画面の変更"))

    def test_閉じていないコードの囲みのある説明でも_足すのは1回で_次からは置き換える(self):
        gh = FakeGh(body="説明\n```\nコード\n")
        self.assertEqual(self.run_with(gh)[0], 0)
        once = gh.patched[0]["body"]
        self.assertTrue(once.startswith("説明\n```\nコード\n```\n\n## 画面の変更"))
        again = FakeGh(body=once.replace(gh.AFTER, "c" * 40))  # 前の実行の画像が入っている説明
        self.assertEqual(self.run_with(again)[0], 0)
        self.assertEqual(again.patched[0]["body"], once)

    def test_書き換えても同じなら_書き戻さない(self):
        gh = FakeGh()
        self.run_with(gh)
        again = FakeGh(body=gh.patched[0]["body"])
        self.assertEqual(self.run_with(again)[0], 0)
        self.assertEqual(again.patched, [])

    def test_PR_の取得に失敗したら_説明を書き戻さずに止まる(self):
        # gh api は、HTTP のエラーでもエラーの JSON を標準出力に出す。それを「説明が空の PR」と読むと、説明が丸ごと消える
        gh = FakeGh(fail={"pr": FakeGh.SERVER_ERROR})
        code, err = self.run_with(gh)
        self.assertEqual(code, 2)
        self.assertEqual(gh.patched, [])
        self.assertIn("PR", err)

    def test_取得したものが_PR_の形でなければ_説明を書き戻さずに止まる(self):
        for answer in ['{"message":"Server Error"}', '{"number":66}', '{"number":67,"body":"別の PR"}', '{"number":66,"body":5}', "[]", "", "<html>"]:
            with self.subTest(answer=answer):
                gh = FakeGh(fail={"pr": (0, answer, "")})
                self.assertEqual(self.run_with(gh)[0], 2)
                self.assertEqual(gh.patched, [])

    def test_main_の画像のブランチがないとき_404_だけは_before_なしで進める(self):
        gh = FakeGh(fail={"ref": FakeGh.NOT_FOUND})
        self.assertEqual(self.run_with(gh)[0], 0)
        self.assertIn("main の画像がまだない", gh.patched[0]["body"])
        self.assertNotIn("before-tree", gh.calls)

    def test_main_の画像を一時的に読めないときは_before_なしにせず_止まる(self):
        for name, fail in [("ref", FakeGh.SERVER_ERROR), ("ref", (0, '{"object":{}}', "")), ("ref", (0, "", "")), ("before-tree", FakeGh.SERVER_ERROR),
                           ("before-tree", FakeGh.NOT_FOUND), ("before-tree", (0, '{"message":"x"}', ""))]:
            with self.subTest(name=name, fail=fail):
                gh = FakeGh(fail={name: fail})
                self.assertEqual(self.run_with(gh)[0], 2)
                self.assertEqual(gh.patched, [])

    def test_この_PR_の画像や_変えたファイルの一覧を読めないときも_止まる(self):
        for name in ["after-tree", "files"]:
            with self.subTest(name=name):
                gh = FakeGh(fail={name: FakeGh.SERVER_ERROR})
                self.assertEqual(self.run_with(gh)[0], 2)
                self.assertEqual(gh.patched, [])

    def test_書き戻しに失敗したら_失敗にする(self):
        gh = FakeGh(fail={"patch": FakeGh.SERVER_ERROR})
        self.assertEqual(self.run_with(gh)[0], 2)

    def test_画面を変えたのに撮れていなければ_そう書き戻してから_終了コード_3(self):
        gh = FakeGh()
        code, err = self.run_with(gh, after="")
        self.assertEqual(code, 3)  # 1 は Python が例外で落ちたときの番号なので、使わない
        self.assertIn("撮れませんでした", gh.patched[0]["body"])
        self.assertTrue(gh.patched[0]["body"].startswith(gh.pr["body"]))
        self.assertNotIn("after-tree", gh.calls)

    def test_一部の画面だけ撮れたときも_書き戻してから_終了コード_3(self):
        gh = FakeGh(after=_tree(logs=["notices", "flows"], notices="3"))
        self.assertEqual(self.run_with(gh)[0], 3)
        self.assertIn("撮れませんでした", gh.patched[0]["body"])

    def test_目印が壊れていれば_書き戻さずに_終了コード_2(self):
        gh = FakeGh(body="説明\n" + self.START + "\n")
        code, err = self.run_with(gh)
        self.assertEqual(code, 2)
        self.assertEqual(gh.patched, [])
        self.assertIn("目印", err)

    def test_リポジトリやコミットの形がおかしければ_何も呼ばずに止まる(self):
        for repo, after in [("a/b/c?x", FakeGh.AFTER), ("someone/app", "screens/pr-66"), ("someone/app", "main")]:
            with self.subTest(repo=repo, after=after):
                gh = FakeGh()
                with contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(pr_screens.run(repo, 66, after, gh), 2)
                self.assertEqual(gh.calls, [])

    def test_歯止め_目印の外が変わる本文は_書き戻さない(self):
        pair = self.START + "\n古い\n" + self.END + "\n"
        pr_screens.check_outside("前\n" + pair + "後\n", "前\n" + self.START + "\n新しい\n" + self.END + "\n後\n")
        pr_screens.check_outside("前\n", "前\n\n" + pr_screens.HEADING + "\n\n" + pair)
        pr_screens.check_outside(None, pr_screens.HEADING + "\n\n" + pair)
        for old, new in [
            ("Closes #64\n\n大事な本文\n", pr_screens.HEADING + "\n\n" + pair),  # 本文が消える
            ("前\n" + pair + "後\n", "前\n" + pair),  # 目印のうしろが消える
            ("前\n" + pair + "後\n", "まえ\n" + pair + "後\n"),  # 目印の前が変わる
            ("前\n" + pair + "後\n", "前\n後\n"),  # 目印ごと消える
            ("前\n", "前\n"[:1]),  # 短くなる
            ("前\n", "前\n目印のない書き足し\n"),  # 次の実行で置き換えられないものを足す
            ("前\n", "前\n" + pair + pr_screens.HEADING + "\n\n" + pair),  # 目印を2組足す
        ]:
            with self.subTest(new=new):
                with self.assertRaises(pr_screens.FillError):
                    pr_screens.check_outside(old, new)

    def test_歯止めは_書き換えの作りが壊れても効く(self):
        gh = FakeGh()
        with mock.patch.object(pr_screens, "fill", lambda body, block: pr_screens.HEADING + "\n\n" + block):
            code, _ = self.run_with(gh)
        self.assertEqual(code, 2)
        self.assertEqual(gh.patched, [])

    # --- コマンドとして（gh は PATH に置いた代役）

    def run_command(self, fail_pull=False, extra=()):
        with tempfile.TemporaryDirectory() as tmp:
            fake = os.path.join(tmp, "gh")
            with open(fake, "w", encoding="utf-8") as f:
                f.write(_FAKE_GH_COMMAND)
            os.chmod(fake, 0o755)
            env = dict(os.environ, PATH=tmp + os.pathsep + os.environ["PATH"], FAKE_GH_OUT=os.path.join(tmp, "patched.json"),
                       FAKE_GH_FAIL_PULL="1" if fail_pull else "")
            done = subprocess.run(
                [sys.executable, os.path.join(SCRIPTS, "pr_screens.py"), "--repo", "someone/app", "--number", "66", "--after", FakeGh.AFTER] + list(extra),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
            patched = None
            if os.path.exists(env["FAKE_GH_OUT"]):
                with open(env["FAKE_GH_OUT"], encoding="utf-8") as f:
                    patched = json.load(f)
            return done, patched

    def test_コマンドとして_説明を取って書き戻す(self):
        done, patched = self.run_command()
        self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8"))
        self.assertTrue(patched["body"].startswith("Closes #64\r\n\r\n説明 \"引用\" と $(記号)\r\n"))
        self.assertIn("%s/notices.png" % FakeGh.AFTER, patched["body"])

    def test_コマンドとして_PR_の取得だけが失敗しても_元の説明は消えない(self):
        done, patched = self.run_command(fail_pull=True)
        self.assertEqual(done.returncode, 2)
        self.assertIsNone(patched)
        self.assertIn("書き換えませんでした", done.stderr.decode("utf-8"))

    def test_コマンドとして_番号が数字でなければ止まる(self):
        done, patched = self.run_command(extra=["--number", "66; echo x"])
        self.assertEqual(done.returncode, 2)
        self.assertIsNone(patched)

    # --- テンプレートと CI

    def test_PR_のテンプレートに_項目と目印が1組ある(self):
        with open(os.path.join(HERE, "..", ".github", "pull_request_template.md"), encoding="utf-8") as f:
            template = f.read()
        self.assertIn(pr_screens.HEADING + "\n", template)
        starts, ends = pr_screens.find_markers(template)
        self.assertEqual((len(starts), len(ends)), (1, 1))
        self.assertIn(self.START + "\n", template)
        got = self.fill(template, "中身")
        self.assertEqual(got.count(pr_screens.HEADING), 1)  # 末尾に足すのではなく、用意した項目に入る
        self.assertLess(template.index(pr_screens.HEADING), template.index(self.START))

    def test_CI_は_説明の書き換えではやり直しにならない(self):
        # 説明を書き換えると pull_request の edited が起きる。これで CI が動くと、撮影 → 書き換え → 撮影 … と回り続ける
        with open(os.path.join(HERE, "..", ".github", "workflows", "ci.yml"), encoding="utf-8") as f:
            ci = f.read()
        types = re.search(r"^  pull_request:\n    types: \[([^\]]*)\]", ci, re.MULTILINE)
        self.assertIsNotNone(types)
        self.assertNotIn("edited", types.group(1))

    def test_CI_で_説明を書き換えるジョブだけが_そのための権限を持ち_自動マージはその成功を待つ(self):
        with open(os.path.join(HERE, "..", ".github", "workflows", "ci.yml"), encoding="utf-8") as f:
            ci = f.read()
        jobs = dict(re.findall(r"^  ([a-z-]+):\n((?:    .*\n|\n)+)", ci.split("\njobs:\n")[1], re.MULTILINE))
        self.assertIn("scripts/pr_screens.py", jobs["screens-note"])
        # 説明の読み書きは、テストのあるスクリプトの中だけで行う。シェルに gh の呼び出しや終了コードの読み替えを書かない
        run = jobs["screens-note"].split("run: |\n")[1].split("        env:")[0]
        self.assertNotIn("gh ", run)
        self.assertNotIn("||", run)
        self.assertNotIn("status", run)
        self.assertEqual(len([line for line in run.splitlines() if line.strip() and not line.strip().startswith("#")]), 1)
        self.assertRegex(jobs["screens-note"], r"permissions:\n      contents: read\n      pull-requests: write[^\n]*\n    steps:")
        self.assertIn("head.repo.full_name == github.repository", jobs["screens-note"])  # よそのリポジトリからの PR では動かさない
        self.assertNotIn("pull-requests", jobs["mac"])
        self.assertNotIn("pull-requests", jobs["python"])
        self.assertRegex(jobs["automerge"], r"needs: \[[^\]]*\bscreens-note\b[^\]]*\]")


    def test_CI_は_main_の画像を上書きせず_前の画像に届く形で積む(self):
        # PR の説明に貼った画像はコミットを指す。screens/main を付け替えたり上書きしたりすると、前の画像に届かなくなる
        with open(os.path.join(HERE, "..", ".github", "workflows", "ci.yml"), encoding="utf-8") as f:
            ci = f.read()
        jobs = dict(re.findall(r"^  ([a-z-]+):\n((?:    .*\n|\n)+)", ci.split("\njobs:\n")[1], re.MULTILINE))
        pushes = [line.strip() for line in jobs["mac"].splitlines() if line.strip().startswith("git push")]
        self.assertEqual(pushes, ['git push "$url" "$sha:refs/heads/$name"', 'git push -f "$url" "$sha:refs/heads/$name"'])
        self.assertRegex(jobs["mac"], r'if \[ "\$name" = screens/main \]; then\n +git push "\$url"')
        self.assertIn("parent=(-p FETCH_HEAD)", jobs["mac"])
        # 自動マージのほうは、スクリプト（keep）に任せる。そのふるまいは KeepScreensTest が見る
        self.assertNotIn("git/refs", jobs["automerge"])
        self.assertIn('src/scripts/pr_screens.py --repo "$GITHUB_REPOSITORY" --number "$NUMBER" --keep ||', jobs["automerge"])
        self.assertLess(jobs["automerge"].index("gh pr merge"), jobs["automerge"].index("--keep"))


_FAKE_GH_COMMAND = r'''#!/usr/bin/env python3
"""テスト用の gh の代役。PR の取得だけ、FAKE_GH_FAIL_PULL=1 で 500 のふりをする（本物の gh と同じく、エラーの JSON を標準出力に出す）。"""
import json
import os
import sys

args = sys.argv[1:]
path = [a for a in args if a.startswith("repos/")][0]
if "PATCH" in args:
    with open(os.environ["FAKE_GH_OUT"], "wb") as f:
        f.write(sys.stdin.buffer.read())
elif path.endswith("/files"):
    print("macos/App.swift")
elif "/git/ref/" in path:
    print(json.dumps({"object": {"sha": "b" * 40}}))
elif "/git/trees/" in path:
    print(json.dumps({"tree": [{"path": "notices.png", "type": "blob", "sha": path[-1] * 40}, {"path": "notices.log", "type": "blob", "sha": "9" * 40}]}))
elif os.environ.get("FAKE_GH_FAIL_PULL"):
    print(json.dumps({"message": "Server Error", "documentation_url": "https://docs.github.com/rest"}))
    sys.stderr.write("gh: Server Error (HTTP 500)\n")
    sys.exit(1)
else:
    print(json.dumps({"number": 66, "body": "Closes #64\r\n\r\n説明 \"引用\" と $(記号)\r\n"}))
'''



class FakeScreensRepo:
    """screens/ のブランチとコミットだけを持つ GitHub の代役。"""

    def __init__(self, main=None, pr=None):
        self.commits, self.trees, self.refs, self.fail, self.count = {}, {}, {}, {}, 0
        self.messages = {}
        for ref, files in [("screens/main", main), ("screens/pr-9", pr)]:
            if files is not None:
                self.refs[ref] = self.commit(self.tree(files), [])

    def sha(self):
        self.count += 1
        return "%040x" % self.count

    def tree(self, files):
        sha = self.sha()
        self.trees[sha] = dict(files)
        return sha

    def commit(self, tree, parents, message=""):
        sha = self.sha()
        self.commits[sha] = (tree, parents)
        self.messages[sha] = message
        return sha

    def files(self, ref):
        return self.trees[self.commits[self.refs[ref]][0]]

    def reachable(self, ref):
        seen, todo = set(), [self.refs[ref]]
        while todo:
            sha = todo.pop()
            if sha not in seen:
                seen.add(sha)
                todo += self.commits[sha][1]
        return seen

    def __call__(self, args, stdin=None):
        method = args[args.index("-X") + 1] if "-X" in args else "GET"
        path = [a for a in args if a.startswith("repos/")][0][len("repos/someone/app/git/"):]
        data = json.loads(stdin) if stdin else {}
        for (m, prefix), answers in self.fail.items():
            if m == method and path.startswith(prefix) and answers:
                answer = answers.pop(0)
                if callable(answer):
                    answer(self)
                else:
                    return answer
        if method == "GET" and path.startswith("ref/heads/"):
            sha = self.refs.get(path[len("ref/heads/"):])
            return (0, json.dumps({"object": {"sha": sha}}), "") if sha else FakeGh.NOT_FOUND
        if method == "GET" and path.startswith("trees/"):
            files = self.trees[self.commits[path[len("trees/"):]][0]]
            return 0, json.dumps({"tree": [{"path": k, "mode": "100644", "type": "blob", "sha": v} for k, v in files.items()]}), ""
        if (method, path) == ("POST", "trees"):
            return 0, json.dumps({"sha": self.tree({x["path"]: x["sha"] for x in data["tree"]})}), ""
        if (method, path) == ("POST", "commits"):
            return 0, json.dumps({"sha": self.commit(data["tree"], data["parents"], data["message"])}), ""
        if (method, path) == ("POST", "refs"):
            self.refs[data["ref"][len("refs/heads/"):]] = data["sha"]
            return 0, "{}", ""
        ref = path[len("refs/heads/"):]
        if method == "PATCH":
            if not data.get("force") and self.refs[ref] not in self.commits[data["sha"]][1]:
                return 1, '{"message":"Update is not a fast forward"}', "gh: Update is not a fast forward (HTTP 422)\n"
            self.refs[ref] = data["sha"]
            return 0, "{}", ""
        if method == "DELETE":
            del self.refs[ref]
            return 0, "", ""
        raise AssertionError(args)


class FakeKeepRepo(FakeScreensRepo):
    """積む（--keep）が読む、コードの側の main と、PR のマージのコミット、祖先かどうかの応答を足した代役。"""

    def __init__(self, main=None, pr=None):
        """pr を渡すと、いまの main をもとに撮った PR 9 の画面として置き、マージ済みにする。"""
        super().__init__(main=main)
        self.codes, self.prs, self.shots = {}, {}, {}
        self.code_head = self.code([])
        if pr is not None:
            self.shoot(9, pr)
            self.merge(9)

    def code(self, parents):
        sha = self.sha()
        self.codes[sha] = parents
        return sha

    def shoot(self, number, files, parents=None):
        """PR の CI が、いまの main と PR を合わせたコミットで画面を撮り、そのコミットを説明に書いて置く（ci.yml の mac と同じ形）。"""
        code = self.code(parents or [self.code_head, self.code([])])
        self.shots[number] = self.refs["screens/pr-%d" % number] = self.commit(self.tree(files), [], "画面: " + code)

    def merge(self, number):
        self.prs[number] = self.code_head = self.code([self.code_head])

    def __call__(self, args, stdin=None):
        path = [a for a in args if a.startswith("repos/")][0][len("repos/someone/app/"):]
        method = args[args.index("-X") + 1] if "-X" in args else "GET"
        for (m, prefix), answers in self.fail.items():
            if (m, prefix.startswith("/")) == (method, True) and path.startswith(prefix[1:]) and answers:
                return answers.pop(0)
        if path.startswith("pulls/"):
            number = int(path[len("pulls/"):])
            merged = self.prs.get(number)
            return 0, json.dumps({"number": number, "state": "closed" if merged else "open", "merged": bool(merged), "merge_commit_sha": merged}), ""
        if path == "git/ref/heads/main":
            return 0, json.dumps({"object": {"sha": self.code_head}}), ""
        if method == "GET" and path.startswith("git/commits/"):
            sha = path[len("git/commits/"):]
            if sha in self.codes:
                return 0, json.dumps({"sha": sha, "message": "x", "tree": {"sha": "0" * 40}, "parents": [{"sha": x} for x in self.codes[sha]]}), ""
            tree, parents = self.commits[sha]
            return 0, json.dumps({"sha": sha, "message": self.messages[sha], "tree": {"sha": tree}, "parents": [{"sha": x} for x in parents]}), ""
        if path.startswith("compare/"):
            base, head = path[len("compare/"):].split("...")
            if head not in self.codes:
                return FakeGh.NOT_FOUND
            seen, todo = set(), [head]
            while todo:
                sha = todo.pop()
                seen.add(sha)
                todo += self.codes[sha]
            return 0, json.dumps({"status": "identical" if base == head else "ahead" if base in seen else "diverged"}), ""
        return super().__call__(args, stdin)


class KeepScreensTest(unittest.TestCase):
    """自動マージのあと、PR の画面を screens/main に積む（scripts/pr_screens.py --keep）。"""

    def keep(self, repo, number=9):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = pr_screens.keep("someone/app", number, repo, wait=lambda seconds: None)
        self.err = err.getvalue()
        return code

    def test_前の画面と_PR_の画面の_どちらのコミットにも届く(self):
        repo = FakeKeepRepo(main={"notices.png": "old"}, pr={"notices.png": "new"})
        before, after = repo.refs["screens/main"], repo.refs["screens/pr-9"]
        self.assertEqual(self.keep(repo), 0)
        self.assertEqual(repo.files("screens/main"), {"notices.png": "new"})
        self.assertLessEqual({before, after}, repo.reachable("screens/main"))
        self.assertNotIn("screens/pr-9", repo.refs)

    def test_PR_の画像にない画面は_前の_main_から引き継ぐ(self):
        # PR の CI のあとで main に入った画面は、その PR の画像にはない。消さずに残す
        repo = FakeKeepRepo(main={"notices.png": "old", "editor.png": "e", "editor.log": "l"}, pr={"notices.png": "new", "added.png": "a"})
        self.assertEqual(self.keep(repo), 0)
        self.assertEqual(repo.files("screens/main"), {"notices.png": "new", "added.png": "a", "editor.png": "e", "editor.log": "l"})

    def test_main_の画面がまだなければ_PR_の画面をそのまま置く(self):
        repo = FakeKeepRepo(pr={"notices.png": "new"})
        self.assertEqual(self.keep(repo), 0)
        self.assertEqual(repo.files("screens/main"), {"notices.png": "new"})
        self.assertNotIn("screens/pr-9", repo.refs)

    def test_PR_の画面がなければ_何もしない(self):
        repo = FakeKeepRepo(main={"notices.png": "old"})
        before = dict(repo.refs)
        self.assertEqual(self.keep(repo), 0)
        self.assertEqual(repo.refs, before)

    def test_ほかのマージと重なったら_取り直してやり直す(self):
        repo = FakeKeepRepo(main={"notices.png": "old"}, pr={"notices.png": "new"})

        def other_merge(r):
            r.refs["screens/main"] = r.commit(r.tree({"notices.png": "old", "other.png": "o"}), [r.refs["screens/main"]])
        repo.fail[("PATCH", "refs/")] = [other_merge]
        self.assertEqual(self.keep(repo), 0)
        self.assertEqual(repo.files("screens/main"), {"notices.png": "new", "other.png": "o"})

    def test_積めなければ_失敗と知らせ_main_も_PR_の画面も消さない(self):
        # 撮ったコードと main を比べるための読み取りの失敗も同じ。読めないまま、画像を進めも、画面のブランチを消しもしない
        for step in [("GET", "ref/heads/screens/main"), ("GET", "ref/heads/screens/pr-9"), ("GET", "trees/"), ("POST", "trees"), ("POST", "commits"), ("PATCH", "refs/"),
                     ("GET", "/pulls/9"), ("GET", "/git/ref/heads/main"), ("GET", "/git/commits/"), ("GET", "/compare/")]:
            with self.subTest(step=step):
                repo = FakeKeepRepo(main={"notices.png": "old"}, pr={"notices.png": "new"})
                before = dict(repo.refs)
                repo.fail[step] = [FakeGh.SERVER_ERROR] * 9
                self.assertEqual(self.keep(repo), 2)
                self.assertEqual(repo.refs, before)

    def assert_history_only(self, repo, before):
        """main の画像はそのままで、PR の画像のコミットには履歴から届く。"""
        after = repo.shots[9]
        self.assertEqual(repo.files("screens/main"), repo.trees[repo.commits[before][0]])
        self.assertLessEqual({before, after}, repo.reachable("screens/main"))
        self.assertNotIn("screens/pr-9", repo.refs)
        self.assertIn("進めません", self.err)

    def test_古い_main_をもとに撮った_PR_があとからマージされても_先に入った_PR_の画面は戻らない(self):
        # PR 72 が変えた編集画面が、その前の main をもとに撮った PR 115 のマージで、古い見た目に戻った（Issue 77）
        repo = FakeKeepRepo(main={"notices.png": "1", "editor.png": "古い"})
        repo.shoot(72, {"notices.png": "2", "editor.png": "新しい", "added.png": "足した"})
        repo.shoot(115, {"notices.png": "3", "editor.png": "古い"})
        shots = dict(repo.shots)
        for number in [72, 115]:
            repo.merge(number)
            self.assertEqual(self.keep(repo, number), 0)
            self.assertEqual(repo.files("screens/main"), {"notices.png": "2", "editor.png": "新しい", "added.png": "足した"})
            self.assertNotIn("screens/pr-%d" % number, repo.refs)
        # 説明に貼った画像の URL は、進めなかった PR の分も切れない
        self.assertLessEqual(set(shots.values()), repo.reachable("screens/main"))
        # そのあと、いまの main をもとに撮った PR が入れば、画像はまた進む
        repo.shoot(118, {"notices.png": "4", "editor.png": "もっと新しい"})
        repo.merge(118)
        self.assertEqual(self.keep(repo, 118), 0)
        self.assertEqual(repo.files("screens/main"), {"notices.png": "4", "editor.png": "もっと新しい", "added.png": "足した"})

    def test_PR_のブランチが_main_を取り込んでいれば_進める(self):
        # 撮ったコードの親が古い main でも、ブランチの側にいまの main が入っていれば、いまの main を含む
        repo = FakeKeepRepo(main={"notices.png": "old"})
        first = repo.code_head
        repo.merge(8)
        repo.shoot(9, {"notices.png": "new"}, parents=[first, repo.code([repo.code_head])])
        repo.merge(9)
        self.assertEqual(self.keep(repo), 0)
        self.assertEqual(repo.files("screens/main"), {"notices.png": "new"})

    def test_マージのあとで_main_がさらに進んでいたら_画像は進めない(self):
        # 自動マージの実行をあとからやり直すと、古いコードで撮り直した画像が置かれる。もうそれより新しい画像があるかもしれない
        repo = FakeKeepRepo(main={"notices.png": "old"}, pr={"notices.png": "new"})
        repo.merge(10)
        before = repo.refs["screens/main"]
        self.assertEqual(self.keep(repo), 0)
        self.assert_history_only(repo, before)

    def test_どのコードで撮ったか分からなければ_画像は進めず_履歴にだけ積む(self):
        for message in ["", "画面: ", "画面: main", "画面: " + "f" * 40, "画面: %s 追記"]:
            with self.subTest(message=message):
                repo = FakeKeepRepo(main={"notices.png": "old"}, pr={"notices.png": "new"})
                shot, before = repo.shots[9], repo.refs["screens/main"]
                repo.messages[shot] = message.replace("%s", repo.messages[shot][-40:])
                self.assertEqual(self.keep(repo), 0)
                self.assert_history_only(repo, before)

    def test_CI_が画像のコミットに書く説明を_そのまま読み取れる(self):
        # 書く側（ci.yml）と読む側の形がずれると、どの PR の画像も「どのコードで撮ったか分からない」になり、黙って進まなくなる
        with open(os.path.join(HERE, "..", ".github", "workflows", "ci.yml"), encoding="utf-8") as f:
            written = re.findall(r'commit-tree .* -m "([^"]*)"\)$', f.read(), re.M)
        self.assertEqual(len(written), 1)
        self.assertEqual(re.findall(r"\$\{\{ (.*?) \}\}", written[0]), ["github.sha"])
        repo = FakeKeepRepo(main={"notices.png": "old"}, pr={"notices.png": "new"})
        code = repo.messages[repo.shots[9]][-40:]
        repo.messages[repo.shots[9]] = written[0].replace("${{ github.sha }}", code) + "\n"  # git は、説明の終わりに改行を足す
        self.assertEqual(self.keep(repo), 0)
        self.assertEqual(repo.files("screens/main"), {"notices.png": "new"}, self.err)

    def test_祖先かどうかを読めなかったとき_何を比べていたかが分かる(self):
        for answer in [FakeGh.SERVER_ERROR, (0, "{}", "")]:
            with self.subTest(answer=answer):
                repo = FakeKeepRepo(main={"notices.png": "old"}, pr={"notices.png": "new"})
                repo.fail[("GET", "/compare/")] = [answer] * 3
                self.assertEqual(self.keep(repo), 2)
                self.assertIn("マージ直前の main（%s）が、撮ったコードに入っているか" % repo.codes[repo.prs[9]][0][:7], self.err)
                self.assertNotIn("積んであるか", self.err)

    def test_マージの直後で_main_がまだ前のままに見えたら_読み直してから決める(self):
        repo = FakeKeepRepo(main={"notices.png": "old"}, pr={"notices.png": "new"})
        merged = repo.prs[9]
        stale = (0, json.dumps({"object": {"sha": repo.codes[merged][0]}}), "")
        repo.fail[("GET", "/git/ref/heads/main")] = [stale]
        repo.fail[("GET", "/pulls/9")] = [(0, json.dumps({"number": 9, "state": "open", "merged": False, "merge_commit_sha": "e" * 40}), "")]
        self.assertEqual(self.keep(repo), 0)
        self.assertEqual(repo.files("screens/main"), {"notices.png": "new"})

    def test_マージのコミットを読み取れなければ_積まない(self):
        good = {"number": 9, "state": "closed", "merged": True}
        for pr in [dict(good, merge_commit_sha=None), dict(good, merge_commit_sha="main"), [], {}]:
            with self.subTest(pr=pr):
                repo = FakeKeepRepo(main={"notices.png": "old"}, pr={"notices.png": "new"})
                before = dict(repo.refs)
                repo.fail[("GET", "/pulls/9")] = [(0, json.dumps(pr), "")] * 3
                self.assertEqual(self.keep(repo), 2)
                self.assertEqual(repo.refs, before)
        repo = FakeKeepRepo(main={"notices.png": "old"}, pr={"notices.png": "new"})
        repo.fail[("GET", "/pulls/9")] = [(0, json.dumps(dict(good, number=8, merge_commit_sha=repo.prs[9])), "")] * 3
        self.assertEqual(self.keep(repo), 2)

    def test_マージされていない_PR_の画面は_積まない(self):
        repo = FakeKeepRepo(main={"notices.png": "old"})
        repo.shoot(9, {"notices.png": "new"})
        before = dict(repo.refs)
        self.assertEqual(self.keep(repo), 2)
        self.assertEqual(repo.refs, before)


class FakeCleanRepo(FakeScreensRepo):
    """片づけ（--clean）が読む、PR・ブランチの一覧・祖先かどうかの応答を足した代役。"""

    def __init__(self, prs, extra=()):
        """prs: {番号: "merged" / "closed" / "open"}。それぞれに screens/pr-番号 を作る。extra は、ほかに置くブランチの名前。"""
        super().__init__(main={"notices.png": "main"})
        self.prs, self.deleted = dict(prs), []
        for name in ["screens/pr-%d" % n for n in prs] + list(extra):
            self.refs[name] = self.commit(self.tree({"notices.png": name}), [])

    def __call__(self, args, stdin=None):
        full = [a for a in args if a.startswith("repos/")][0]
        path = full[len("repos/someone/app/"):]
        method = args[args.index("-X") + 1] if "-X" in args else "GET"
        if method == "DELETE":
            self.deleted.append(path[len("git/refs/heads/"):])
        for (m, prefix), answers in self.fail.items():
            if (m, prefix.startswith("/")) == (method, True) and path.startswith(prefix[1:]) and answers:
                return answers.pop(0)
        if path.startswith("pulls/"):
            number = int(path[len("pulls/"):])
            state = self.prs.get(number)
            if not state:
                return FakeGh.NOT_FOUND
            return 0, json.dumps({"number": number, "state": "open" if state == "open" else "closed", "merged": state == "merged"}), ""
        if path.startswith("git/matching-refs/heads/screens/pr-"):
            return 0, "".join("refs/heads/%s\t%s\n" % (k, v) for k, v in sorted(self.refs.items()) if k.startswith("screens/pr-")), ""
        if path.startswith("compare/"):
            base, head = path[len("compare/"):].split("...")
            if base == head:
                return 0, '{"status": "identical"}', ""
            seen, todo = set(), [head]
            while todo:
                sha = todo.pop()
                seen.add(sha)
                todo += self.commits[sha][1]
            return (0, '{"status": "ahead"}', "") if base in seen else FakeGh.NOT_FOUND  # 履歴がつながっていないと 404
        if method == "GET" and path.startswith("git/commits/"):
            found = self.commits.get(path[len("git/commits/"):])
            return (0, json.dumps({"tree": {"sha": found[0]}}), "") if found else FakeGh.NOT_FOUND
        return super().__call__(args, stdin)


class CleanScreensTest(unittest.TestCase):
    """main への push の CI で、マージ済みの PR の画面のブランチを片づける（scripts/pr_screens.py --clean）。"""

    def clean(self, repo, rescue=()):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = pr_screens.clean("someone/app", repo, wait=lambda seconds: None, rescue=rescue)
        self.err = err.getvalue()
        return code

    def test_マージ済みの_PR_の画面は_履歴に積んでから消し_main_の画像は変えない(self):
        repo = FakeCleanRepo({9: "merged", 12: "merged"})
        shas = {repo.refs[x] for x in ["screens/main", "screens/pr-9", "screens/pr-12"]}
        self.assertEqual(self.clean(repo), 0)
        self.assertEqual(sorted(repo.deleted), ["screens/pr-12", "screens/pr-9"])
        self.assertEqual(list(repo.refs), ["screens/main"])
        self.assertLessEqual(shas, repo.reachable("screens/main"))
        self.assertEqual(repo.files("screens/main"), {"notices.png": "main"})

    def test_開いている_PR_と_マージせずに閉じた_PR_の画面には触れない(self):
        repo = FakeCleanRepo({9: "open", 12: "closed"})
        before = dict(repo.refs)
        self.assertEqual(self.clean(repo), 0)
        self.assertEqual((repo.refs, repo.deleted), (before, []))

    def test_名前の形が違うブランチは_消さない(self):
        names = ["screens/pr-9-old", "screens/pr-", "screens/pr-09", "screens/pr-9/x", "screens/pr-９", "screens/pr-1９", "screens/pr-x"]
        repo = FakeCleanRepo({}, extra=names)
        repo.prs[9] = "merged"  # 数字の所だけを読むと、マージ済みの PR に見える
        before = dict(repo.refs)
        self.assertEqual(self.clean(repo), 0)
        self.assertEqual((repo.refs, repo.deleted), (before, []))

    def test_消す関数は_名前の形が違えば_何も呼ばずに止まる(self):
        for name in ["main", "screens/main", "claude/issue-1-x", "screens/pr-9-old", "screens/pr-09", "screens/pr-９", "screens/pr-1９", "screens/pr-9\n", "screens/pr-9/../main", ""]:
            with self.subTest(name=name):
                calls = []
                with self.assertRaises(pr_screens.FillError):
                    pr_screens._delete_branch(lambda *a: calls.append(a), "someone/app", name)
                self.assertEqual(calls, [])

    def test_マージ済みかどうかを読めなければ_消さずに知らせる_ほかの_PR_は片づける(self):
        for answer in [FakeGh.SERVER_ERROR, FakeGh.NOT_FOUND, (0, '{"message":"x"}', ""), (0, "", ""), (0, '{"number":12,"state":"closed","merged":true}', ""),
                       (0, '{"number":9,"state":"closed","merged":"true"}', ""), (0, '{"number":9,"state":"open","merged":true}', ""), (0, "[]", "")]:
            with self.subTest(answer=answer):
                repo = FakeCleanRepo({9: "merged", 12: "merged"})
                repo.fail[("GET", "/pulls/9")] = [answer] * 9
                self.assertEqual(self.clean(repo), 2)
                self.assertEqual(repo.deleted, ["screens/pr-12"])
                self.assertIn("screens/pr-9", repo.refs)

    def test_積めなければ_1つも消さない(self):
        for step in [("GET", "/git/matching-refs/"), ("GET", "ref/heads/screens/main"), ("GET", "/compare/"), ("GET", "/git/commits/"), ("POST", "commits"), ("PATCH", "refs/")]:
            with self.subTest(step=step):
                repo = FakeCleanRepo({9: "merged"})
                before = dict(repo.refs)
                repo.fail[step] = [FakeGh.SERVER_ERROR] * 9
                self.assertEqual(self.clean(repo), 2)
                self.assertEqual((repo.refs, repo.deleted), (before, []))

    def test_積んだあとの_main_に届かなければ_消さない(self):
        # 進めた応答は成功でも、直後にほかの何かが screens/main を付け替えていたら、消すと画像を失う
        repo = FakeCleanRepo({9: "merged"})
        original = repo.__class__.__call__

        def overwritten(args, stdin=None):
            answer = original(repo, args, stdin)
            if "PATCH" in args:
                repo.refs["screens/main"] = repo.commit(repo.tree({}), [])
            return answer
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(pr_screens.clean("someone/app", overwritten, wait=lambda seconds: None, rescue=()), 2)
        self.assertEqual(repo.deleted, [])

    def test_調べたあとで画面が撮り直されていたら_消さない(self):
        repo = FakeCleanRepo({9: "merged"})
        original = repo.__class__.__call__

        def pushed(args, stdin=None):
            answer = original(repo, args, stdin)
            if "PATCH" in args:
                repo.refs["screens/pr-9"] = repo.commit(repo.tree({"notices.png": "again"}), [])
            return answer
        with contextlib.redirect_stderr(io.StringIO()):
            pr_screens.clean("someone/app", pushed, wait=lambda seconds: None, rescue=())
        self.assertEqual(repo.deleted, [])

    def test_もう積んである画面は_積み直さずに消す(self):
        repo = FakeCleanRepo({9: "merged"})
        repo.refs["screens/main"] = repo.commit(repo.tree({"notices.png": "main"}), [repo.refs["screens/main"], repo.refs["screens/pr-9"]])
        main = repo.refs["screens/main"]
        self.assertEqual(self.clean(repo), 0)
        self.assertEqual((repo.refs, repo.deleted), ({"screens/main": main}, ["screens/pr-9"]))

    def test_ほかのマージと重なったら_取り直して_両方に届く(self):
        repo = FakeCleanRepo({9: "merged"})

        def other(r):
            r.refs["screens/main"] = r.commit(r.tree({"notices.png": "newer"}), [r.refs["screens/main"]])
        repo.fail[("PATCH", "refs/")] = [other]
        self.assertEqual(self.clean(repo), 0)
        self.assertEqual(repo.files("screens/main"), {"notices.png": "newer"})
        self.assertEqual(repo.deleted, ["screens/pr-9"])

    def test_main_の画面のブランチがなければ_何も消さない(self):
        repo = FakeCleanRepo({9: "merged"})
        del repo.refs["screens/main"]
        self.assertEqual(self.clean(repo), 2)
        self.assertEqual(repo.deleted, [])

    def test_届かなくなった画像のコミットを_履歴に積み直す_2回目は何もしない(self):
        repo = FakeCleanRepo({})
        lost = repo.commit(repo.tree({"notices.png": "lost"}), [])
        gone = "f" * 40  # GitHub がもう片づけたコミット。これがあっても、ほかは積む
        self.assertEqual(self.clean(repo, rescue=(lost, gone)), 0)
        self.assertIn(lost, repo.reachable("screens/main"))
        self.assertEqual(repo.files("screens/main"), {"notices.png": "main"})
        main = repo.refs["screens/main"]
        self.assertEqual(self.clean(repo, rescue=(lost, gone)), 0)
        self.assertEqual(repo.refs["screens/main"], main)

    def test_積み直すコミットの一覧は_40桁のコミットだけ(self):
        for sha in pr_screens.RESCUE:
            self.assertRegex(sha, r"\A[0-9a-f]{40}\Z")


class AutomergeStepsTest(unittest.TestCase):
    """自動マージの「レビューを確かめる」「マージする」「Issue を閉じる」の手順を、ci.yml から取り出し、代役の gh で端から端まで動かす。"""

    # 状態（PR と Issue）をファイルに持ち、呼ばれた順に覚える。fail に種類ごとの失敗を並べると、呼ばれるたびに先頭から1つずつ使う（空なら成功）
    GH = r'''#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
where = os.environ["FAKE_STATE"]
with open(where, encoding="utf-8") as f:
    state = json.load(f)
path = ([a for a in args if a.startswith("repos/")] or [""])[0]
number = path.split("/")[4] if path.count("/") >= 4 else ""
if args[:2] == ["pr", "merge"]:
    kind = "merge"
elif path.endswith("/comments"):
    kind = "comment"
elif path.endswith("/reviews?per_page=100"):
    kind = "reviews"
elif "/labels/" in path:
    kind = "unlabel"
elif "/issues/" in path:
    kind = "close" if "PATCH" in args else "issue"
else:
    kind = "pr"
state["calls"].append([kind, number, args])
error = (state["fail"].get(kind) or [""]).pop(0)
out = ""
if kind == "merge" and error in ("", "merged"):
    state["pr"]["merged"] = True
elif kind == "merge" and error == "nothing":
    error = ""
elif kind == "pr":
    out = json.dumps(state["pr"])
elif kind == "reviews":
    out = "\n".join(json.dumps(x) for x in state["reviews"])
elif kind == "unlabel" and not error:
    state["pr"]["labels"] = [x for x in state["pr"]["labels"] if x["name"] != path.split("/")[-1]]
elif kind == "issue" and number not in state["issues"]:
    error = error or "gh: Not Found (HTTP 404)"
elif kind == "issue":
    out = json.dumps(dict(state["issues"][number], number=int(number)))
elif kind == "close" and error in ("", "closed"):
    state["issues"][number]["state"] = "closed"
with open(where, "w", encoding="utf-8") as f:
    json.dump(state, f)
if error:
    sys.exit(error)
print(out)
'''
    SERVER_ERROR = "gh: Server Error (HTTP 502)"
    HEAD = "c" * 40  # マージするコミット（ドキュメントの直しを積んだあと）
    REVIEWED = "d" * 40  # CI が確かめた、PR の先頭のコミット
    OK = {"user": "someone", "commit_id": REVIEWED, "state": "COMMENTED", "body": "レビュー結果: 通す\n\n確かめたこと"}

    def steps(self):
        """自動マージのジョブから、レビューを確かめる手順、マージする手順、Issue を閉じる手順の (id, env, シェル) を取り出す。"""
        with open(os.path.join(HERE, "..", ".github", "workflows", "ci.yml"), encoding="utf-8") as f:
            job = f.read().split("\n  automerge:\n")[1].split("\n  screens-clean:\n")[0]
        found = []
        for step in re.split(r"^      - ", job, flags=re.M)[1:]:
            runs = CiWorkflowTest.scripts("      - " + step)
            if runs and re.search(r"automerge\.py", runs[0]):
                self.assertNotRegex(step, r"(?m)^        (if|continue-on-error):")  # 黙って飛ばされる・見逃される道を作らない
                env = re.findall(r"^          (\w+): (.*)$", step.split("\n        env:\n")[1], re.M)
                name = re.search(r"^        id: (\S+)$", step, re.M)
                found.append((name.group(1) if name else "", dict(env), runs[0]))
        self.assertEqual(len(found), 3)
        return found

    def run_steps(self, state, output=None):
        """3つの手順を順に動かす。(それぞれの終了コード, 表示, 動かしたあとの状態) を返す。output は、前の手順の出力を差し替えるとき。"""
        state = dict({"issues": {"5": {"state": "open"}}, "fail": {}, "calls": [], "reviews": [self.OK]}, **state)
        state["pr"] = dict({"number": 9, "merged": False, "body": "Closes #5", "draft": False, "labels": [{"name": "reviewed"}],
                            "head": {"sha": self.REVIEWED}}, **state.get("pr", {}))
        with tempfile.TemporaryDirectory() as tmp:
            # sitecustomize は、Python が始まるときに読む。やり直しの待ちを、本物のスクリプトを変えずに飛ばす
            for name, body in [("gh", self.GH), ("git", "#!/bin/sh\necho %s\n" % self.HEAD), ("sleep", "#!/bin/sh\n"),
                               ("sitecustomize.py", "import time\ntime.sleep = lambda seconds: None\n")]:
                with open(os.path.join(tmp, name), "w", encoding="utf-8") as f:
                    f.write(body)
                os.chmod(os.path.join(tmp, name), 0o755)
            os.symlink(os.path.abspath(os.path.join(HERE, "..")), os.path.join(tmp, "src"))
            where = os.path.join(tmp, "state.json")
            with open(where, "w", encoding="utf-8") as f:
                json.dump(state, f)
            values = {"github.token": "t", "github.repository": "someone/app", "github.event.pull_request.number": "9",
                      "github.event.pull_request.head.sha": self.REVIEWED}

            def fill(text):
                return re.sub(r"\$\{\{ (.*?) \}\}", lambda m: values[m.group(1)], text)

            codes, shown = [], ""
            for i, (name, env, script) in enumerate(self.steps()):
                outputs = os.path.join(tmp, "output-%d" % i)
                open(outputs, "w").close()
                env = dict(os.environ, PATH=tmp + os.pathsep + os.environ["PATH"], PYTHONPATH=tmp, PYTHONIOENCODING="utf-8", FAKE_STATE=where,
                           GITHUB_REPOSITORY="someone/app", GITHUB_OUTPUT=outputs, **{k: fill(v) for k, v in env.items()})
                done = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", fill(script)], cwd=tmp, env=env,
                                      stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                codes.append(done.returncode)
                shown += done.stdout.decode("utf-8")
                if done.returncode:
                    break
                with open(outputs, encoding="utf-8") as f:
                    got = dict(line.rstrip("\n").split("=", 1) for line in f)
                values["steps.%s.outputs.merged" % name] = got.get("merged", "") if output is None else output
            with open(where, encoding="utf-8") as f:
                return codes, shown, json.load(f)

    @staticmethod
    def kinds(state, *names):
        return [kind for kind, _, _ in state["calls"] if kind in names]

    def test_この実行でマージしたら_Issue_を閉じてから_コメントを書く(self):
        codes, shown, state = self.run_steps({})
        self.assertEqual(codes, [0, 0, 0], shown)
        self.assertEqual(state["issues"]["5"]["state"], "closed")
        self.assertEqual(self.kinds(state, "merge", "close", "comment"), ["merge", "close", "comment"])
        merge = [args for kind, _, args in state["calls"] if kind == "merge"][0]
        self.assertIn("--squash", merge)
        self.assertIn("--delete-branch", merge)
        # マージするのは、CI が確かめたコミットに限る
        self.assertEqual(merge[merge.index("--match-head-commit") + 1], self.HEAD)
        self.assertIn("https://github.com/someone/app/pull/9", merge)
        close, comment = [args for kind, _, args in state["calls"] if kind in ("close", "comment")]
        self.assertIn("state_reason=completed", close)
        self.assertIn("body=#9 のマージで閉じました", comment)
        # レビューは古い順に30件ずつ返る。続きを読まないと、あとから「戻す」と書いたことを見落とす
        for args in [args for kind, _, args in state["calls"] if kind == "reviews"]:
            self.assertIn("--paginate", args)

    def test_ブランチを_GitHub_が先に消していても_マージのあとの手順が失敗しない(self):
        # リポジトリの設定「Automatically delete head branches」がオンだと、--delete-branch より先に消えることがある。
        # gh はそれを成功として扱うが、もしブランチの片づけだけで失敗しても、マージ済みなら先へ進む
        codes, shown, state = self.run_steps({"fail": {"merge": ["merged"]}})
        self.assertEqual(codes, [0, 0, 0], shown)
        self.assertEqual(self.kinds(state, "merge"), ["merge"])  # マージ済みの PR を、もう一度マージしようとしない
        self.assertEqual(state["issues"]["5"]["state"], "closed")

    def test_マージの1回目が失敗しても_やり直して_Issue_を閉じる(self):
        codes, shown, state = self.run_steps({"fail": {"merge": ["Base branch was modified"]}})
        self.assertEqual(codes, [0, 0, 0], shown)
        self.assertEqual(self.kinds(state, "merge"), ["merge", "merge"])
        self.assertEqual(state["issues"]["5"]["state"], "closed")

    def assert_stopped(self, state, **where):
        """最初の確認で止まり、ドキュメントの直しを push する手順まで進まない。"""
        codes, shown, state = self.run_steps(state)
        self.assertEqual(codes, [1], shown)
        self.assertIn("::error::", shown)
        self.assertEqual(self.kinds(state, "merge", "close", "comment"), [])

    def test_先頭のコミットを通したレビューの記録がなければ_ラベルが付いていてもマージしない(self):
        # ラベルを外すジョブが失敗した・遅れたときも、レビューしていない変更が入らないようにする
        no = dict(self.OK, body="レビュー結果: 戻す\n\n直してほしいこと")
        for name, reviews in [
            ("記録がない", []),
            ("前のコミットのレビュー", [dict(self.OK, commit_id="e" * 40)]),
            ("通したあとで戻した", [self.OK, no]),
            ("前のコミットを、あとから通した", [self.OK, dict(self.OK, commit_id="e" * 40)]),
            ("ほかの人の記録", [dict(self.OK, user="stranger")]),
            ("消えたアカウント", [dict(self.OK, user=None)]),
            ("結果の行がない", [dict(self.OK, body="よいと思います")]),
            ("途中の行に引用しただけ", [dict(self.OK, body="前の記録:\nレビュー結果: 通す")]),
            ("本文がない", [dict(self.OK, body=None)]),
            ("最後の1文字だけ違うコミット", [dict(self.OK, commit_id=self.REVIEWED[:-1] + "e")]),
            ("送っていない下書き", [dict(self.OK, state="PENDING")]),
            ("下書きのまま置いて、あとから戻した", [dict(no, submitted_at="2"), dict(self.OK, submitted_at="1")]),
            ("直しを求めた", [self.OK, dict(self.OK, state="CHANGES_REQUESTED", body="")]),
            ("取り消した", [dict(self.OK, state="DISMISSED")]),
        ]:
            with self.subTest(name):
                self.assert_stopped({"reviews": reviews})

    def test_決まった形の_通す_だけを数え_形の違う結果があれば止まる(self):
        # 形の違う「戻す」を読み飛ばすと、その前の「通す」でマージされてしまう。迷ったら止まる
        for line in ["レビュー結果: 戻す。", "## レビュー結果: 戻す", "レビュー結果: 戻す（理由）", "**レビュー結果**: 戻す", "レビュー結果 戻す", "レビュー結果：戻す", "レビューの結果: 戻す",
                     "ﾚﾋﾞｭｰ結果: 保留", "戻す", "差し戻します", "\n\nレビュー結果: 戻す", "確かめました。\n\nレビュー結果: 戻す", "レビュー結果: 保留",
                     "レビュー結果: 通す。", "レビュー結果: 通すのは待つ", "レビュー結果: 通す（条件つき）", "## レビュー結果: 通す", "レビュー結果：通す", " レビュー結果: 通す", "\nレビュー結果: 通す"]:
            with self.subTest(line=line):
                self.assert_stopped({"reviews": [self.OK, dict(self.OK, body=line)]})

    def test_本文にどんな区切り文字があっても_レビューを読める(self):
        # 本文はだれでも書ける。1件読めないだけで全部が読めなくなると、その PR はずっとマージできない
        odd = "".join(c for c in map(chr, range(0x3000)) if len(("a%sb" % c).splitlines()) > 1)
        self.assertTrue(odd)
        reviews = [dict(self.OK, user="stranger", body="x%sy" % odd), dict(self.OK, body="レビュー結果: 通す\n%s" % odd)]
        gh = lambda args: (0, "\n".join(json.dumps(x, ensure_ascii=False) for x in reviews) + "\n", "")
        self.assertEqual(automerge._why_unreviewed(gh, "someone/app", 9, self.REVIEWED, lambda seconds: None), "")

    def test_戻したあとで通せば_マージする_ほかの書き込みには左右されない(self):
        no = dict(self.OK, body="レビュー結果: 戻す")
        for reviews in [[no, self.OK], [dict(no, commit_id="e" * 40), self.OK], [self.OK, dict(no, user="stranger")], [self.OK, dict(self.OK, body="補足です")],
                        [dict(self.OK, body="レビュー結果: 通す \r\n\r\n前のレビュー結果: 戻す")], [self.OK, dict(no, state="PENDING")],
                        [dict(self.OK, submitted_at="2"), dict(no, submitted_at="1")]]:
            with self.subTest(reviews=reviews):
                codes, shown, _ = self.run_steps({"reviews": reviews})
                self.assertEqual(codes, [0, 0, 0], shown)

    def test_いまのラベルと下書きを_マージの前に見直す(self):
        # 実行が始まってからマージまで、Mac のジョブを待つ間に変わることがある
        for pr in [{"labels": []}, {"labels": [{"name": "reviewed"}, {"name": "hold"}]}, {"draft": True}]:
            with self.subTest(pr=pr):
                self.assert_stopped({"pr": pr})

    def test_レビューの記録を読めなければ_マージしない_一時的な失敗ならやり直す(self):
        self.assert_stopped({"fail": {"reviews": [self.SERVER_ERROR] * 99}})
        codes, shown, _ = self.run_steps({"fail": {"reviews": [self.SERVER_ERROR]}})
        self.assertEqual(codes, [0, 0, 0], shown)

    def test_マージの直前にも_レビューの記録とラベルを見直す(self):
        # 最初の確認のあと、直しを積んでいる間や、マージをやり直している間に変わったら止まる
        for late in [{"labels": [{"name": "reviewed"}, {"name": "hold"}]}, {"labels": []}, {"draft": True}]:
            for calls in [[], ["Base branch was modified"]]:
                with self.subTest(late=late, calls=calls), contextlib.redirect_stderr(io.StringIO()):
                    pr = {"number": 9, "merged": False, "body": "", "draft": False, "labels": [{"name": "reviewed"}], "head": {"sha": self.REVIEWED}}
                    tried, failures = [], list(calls)

                    def gh(args, pr=pr, late=late, tried=tried, failures=failures):
                        if args[:2] == ["pr", "merge"]:
                            tried.append(args)
                            pr.update(late)
                            return (1, "", failures.pop(0)) if failures else (0, "", "")
                        return 0, json.dumps(self.OK if args[-2] == "--jq" else pr), ""
                    if not calls:
                        pr.update(late)
                    self.assertEqual(automerge.merge("someone/app", 9, self.HEAD, self.REVIEWED, gh=gh, wait=lambda seconds: None), 1)
                    self.assertEqual(len(tried), len(calls))
        for reviews in [[], [dict(self.OK, commit_id=self.HEAD)]]:
            with self.subTest(reviews=reviews), contextlib.redirect_stderr(io.StringIO()):
                calls = []

                def gh_reviews(args, reviews=reviews, calls=calls):
                    calls.append(args)
                    return 0, "\n".join(map(json.dumps, reviews)) if args[-2] == "--jq" else json.dumps(pr_ok), ""
                pr_ok = {"number": 9, "merged": False, "body": "", "draft": False, "labels": [{"name": "reviewed"}], "head": {"sha": self.REVIEWED}}
                self.assertEqual(automerge.merge("someone/app", 9, self.HEAD, self.REVIEWED, gh=gh_reviews, wait=lambda seconds: None), 1)
                self.assertFalse([x for x in calls if x[0] == "pr"])

    def unreview(self, state):
        """ci.yml の「reviewed を外す」ジョブの手順を動かす。"""
        with open(os.path.join(HERE, "..", ".github", "workflows", "ci.yml"), encoding="utf-8") as f:
            job = f.read().split("\n  unreview:\n")[1].split("\n  automerge:\n")[0]
        script = CiWorkflowTest.scripts(job)
        self.assertEqual(len(script), 1)
        self.assertIn("persist-credentials: false", job)
        with mock.patch.object(self, "steps", lambda: [("", {"NUMBER": "9"}, script[0].replace("scripts/", "src/scripts/"))]):
            return self.run_steps(state)

    def test_新しいコミットが積まれたら_reviewed_を外す(self):
        codes, shown, state = self.unreview({"pr": {"head": {"sha": "e" * 40}, "labels": [{"name": "reviewed"}, {"name": "mac"}]}})
        self.assertEqual(codes, [0], shown)
        self.assertEqual(state["pr"]["labels"], [{"name": "mac"}])

    def test_先頭のコミットを通した記録があれば_reviewed_を残す(self):
        codes, shown, state = self.unreview({"pr": {"labels": [{"name": "reviewed"}, {"name": "hold"}]}})
        self.assertEqual(codes, [0], shown)
        self.assertEqual(self.kinds(state, "unlabel"), [])

    def test_記録を読めないか_外せなければ_失敗にして知らせる(self):
        for kind in ["pr", "reviews", "unlabel"]:
            with self.subTest(kind=kind):
                codes, shown, state = self.unreview({"reviews": [], "fail": {kind: [self.SERVER_ERROR] * 99}})
                self.assertEqual(codes, [1])
                self.assertIn("::error::", shown)
                self.assertEqual(state["pr"]["labels"], [{"name": "reviewed"}])

    def test_もう外れているラベルは_失敗にしない(self):
        self.assertEqual(self.unreview({"pr": {"labels": []}})[0], [0])
        self.assertEqual(self.unreview({"reviews": [], "fail": {"unlabel": ["gh: Label does not exist (HTTP 404)"]}})[0], [0])
        codes, _, state = self.unreview({"pr": {"merged": True, "head": {"sha": "e" * 40}}})
        self.assertEqual((codes, self.kinds(state, "unlabel")), ([0], []))  # マージ済みの PR のラベルは、レビューした記録として残す

    def test_マージできていなければ_失敗にして_Issue_は閉じない(self):
        codes, shown, state = self.run_steps({"fail": {"merge": ["not mergeable"] * 9}})
        self.assertEqual(codes, [0, 1])
        self.assertIn("::error::", shown)
        self.assertEqual(self.kinds(state, "merge", "close", "comment"), ["merge"] * 6)

    def test_マージ済みの_PR_で動かし直しても_開き直した_Issue_に触らない(self):
        codes, shown, state = self.run_steps({"pr": {"number": 9, "merged": True, "body": "Closes #5"}})
        self.assertEqual(codes, [0, 0, 0], shown)
        self.assertEqual(self.kinds(state, "merge", "close", "comment"), [])
        self.assertEqual(state["issues"]["5"]["state"], "open")
        self.assertIn("::warning::", shown)  # 前の実行が途中で止まっていたときに、閉じ残しに気づけるようにする

    def test_マージする前の状態を読めなければ_マージも_Issue_を閉じることもしない(self):
        # 読めないままマージすると、この実行がマージしたのかを決められない
        for before in [0, 1]:  # 最初の確認で読めないときと、マージの直前で読めないとき
            with self.subTest(before=before):
                codes, shown, state = self.run_steps({"fail": {"pr": [""] * before + [self.SERVER_ERROR] * 99}})
                self.assertEqual(codes, [0] * before + [1])
                self.assertIn("::error::", shown)
                self.assertEqual(self.kinds(state, "merge", "close", "comment"), [])

    def test_閉じられなければ_コメントを残さず_失敗にする(self):
        codes, shown, state = self.run_steps({"fail": {"close": [self.SERVER_ERROR] * 99}})
        self.assertEqual(codes, [0, 0, 1])
        self.assertIn("::error::#5 ", shown)
        self.assertEqual(self.kinds(state, "comment"), [])

    def test_閉じる操作の応答だけが失敗でも_閉じていればコメントを書いて成功にする(self):
        codes, shown, state = self.run_steps({"fail": {"close": ["closed"]}})
        self.assertEqual(codes, [0, 0, 0], shown)
        self.assertEqual(self.kinds(state, "close", "comment"), ["close", "comment"])

    def test_閉じる操作と_Issue_の読み取りが一時的に失敗しても_やり直して閉じる(self):
        codes, shown, state = self.run_steps({"fail": {"issue": [self.SERVER_ERROR], "close": [self.SERVER_ERROR]}})
        self.assertEqual(codes, [0, 0, 0], shown)
        self.assertEqual(self.kinds(state, "close", "comment"), ["close", "close", "comment"])
        self.assertEqual(state["issues"]["5"]["state"], "closed")

    def test_コメントだけが書けなければ_警告にして_やり直さない(self):
        # Issue は閉じているので失敗にはしない。届いていることもあるので、やり直すと同じコメントが並ぶ
        codes, shown, state = self.run_steps({"fail": {"comment": [self.SERVER_ERROR]}})
        self.assertEqual(codes, [0, 0, 0], shown)
        self.assertIn("::warning::#5 ", shown)
        self.assertEqual(self.kinds(state, "close", "comment"), ["close", "comment"])

    def test_1つを閉じられなくても_残りの_Issue_は閉じる(self):
        issues = {"5": {"state": "open"}, "6": {"state": "open"}}
        for kind in ["issue", "close"]:
            with self.subTest(kind=kind):
                codes, shown, state = self.run_steps({"pr": {"number": 9, "merged": False, "body": "Closes #5\nCloses #6"}, "issues": issues,
                                                      "fail": {kind: [self.SERVER_ERROR] * automerge.READS}})
                self.assertEqual(codes, [0, 0, 1])
                self.assertIn("::error::#5 ", shown)
                self.assertEqual([x["state"] for x in state["issues"].values()], ["open", "closed"])

    def test_ない番号と_PR_と_閉じている_Issue_には触らず_ほかは閉じる(self):
        issues = {"6": {"state": "open", "pull_request": {}}, "7": {"state": "closed"}, "8": {"state": "open"}}
        for gone in ["gh: Not Found (HTTP 404)", "gh: This issue was deleted (HTTP 410)"]:
            with self.subTest(gone=gone):
                body = "Closes #5\nCloses #6\nCloses #7\nCloses #8"
                codes, shown, state = self.run_steps({"pr": {"number": 9, "merged": False, "body": body}, "issues": issues, "fail": {"issue": [gone]}})
                self.assertEqual(codes, [0, 0, 0], shown)
                self.assertEqual([(kind, n) for kind, n, _ in state["calls"] if kind in ("close", "comment")], [("close", "8"), ("comment", "8")])
                self.assertEqual(self.kinds(state, "issue"), ["issue"] * 4)  # ないと分かった番号は、読み直さない

    def test_本文がなければ_何も閉じずに成功にする(self):
        codes, shown, state = self.run_steps({"pr": {"number": 9, "merged": False, "body": None}})
        self.assertEqual(codes, [0, 0, 0], shown)
        self.assertEqual(self.kinds(state, "issue", "close"), [])

    def test_コミットが_40桁でなければ_何も呼ばずに止まる(self):
        # 空のまま渡ると、どのコミットでもマージしてしまうおそれがある
        for head in ["", "main", "c" * 39]:
            with self.subTest(head=head), mock.patch.object(automerge, "merge") as merge, contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(automerge.main(["--repo", "someone/app", "--number", "9", "--merge", head, "--reviewed", self.REVIEWED]), 1)
                self.assertEqual(automerge.main(["--repo", "someone/app", "--number", "9", "--merge", self.HEAD, "--reviewed", head]), 1)
                merge.assert_not_called()

    def test_応答が_PR_の形でなければ_マージも閉じることもしない(self):
        for out in ["", "[]", "{}", '{"number": 9}', '{"number": 9, "merged": "true", "body": ""}',
                    '{"number": 8, "merged": true, "body": "Closes #5"}']:
            for name, args in [("merge", (self.HEAD, self.REVIEWED)), ("check", (self.REVIEWED,)), ("unreview", ()), ("close", ("true",))]:
                with self.subTest(out=out, name=name), contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()) as shown:
                    calls = []
                    gh = lambda a, calls=calls, out=out: (calls.append(a), (0, out, ""))[1]
                    self.assertEqual(getattr(automerge, name)("someone/app", 9, *args, gh=gh, wait=lambda seconds: None), 1)
                    self.assertEqual({tuple(x) for x in calls}, {("api", "repos/someone/app/pulls/9")})
                    self.assertEqual(shown.getvalue(), "")

    def test_マージ済みの確認が一時的に失敗しても_やり直して閉じる(self):
        # 2回目まではマージの前の確認、3回目からがマージのあとの確認
        codes, shown, state = self.run_steps({"fail": {"pr": ["", "", self.SERVER_ERROR, self.SERVER_ERROR]}})
        self.assertEqual(codes, [0, 0, 0], shown)
        self.assertEqual(state["issues"]["5"]["state"], "closed")

    def test_マージ済みを最後まで確かめられなければ_閉じずに_理由を出して失敗にする(self):
        codes, shown, state = self.run_steps({"fail": {"pr": ["", ""] + [self.SERVER_ERROR] * 99}})
        self.assertEqual(codes, [0, 0, 1])
        self.assertRegex(shown, r"::error::.*HTTP 502")
        self.assertEqual(self.kinds(state, "close", "comment"), [])

    def test_マージが成功と返っても_マージ済みになっていなければ_閉じない(self):
        codes, shown, state = self.run_steps({"fail": {"merge": ["nothing"]}})
        self.assertEqual(codes, [0, 0, 1])
        self.assertIn("::error::", shown)
        self.assertEqual(self.kinds(state, "close", "comment"), [])

    def test_マージしたかどうかが前の手順から届かなければ_黙って飛ばさず失敗にする(self):
        for output in ["", "True", "yes"]:
            with self.subTest(output=output):
                codes, shown, state = self.run_steps({}, output=output)
                self.assertEqual(codes, [0, 0, 1])
                self.assertIn("::error::", shown)
                self.assertEqual(self.kinds(state, "close", "comment"), [])


def _load_sync_docs():
    # ファイル名にハイフンがあり import 文では読めないので、場所を指定して読む
    spec = importlib.util.spec_from_file_location("sync_docs", os.path.join(SCRIPTS, "sync-docs.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sync_docs = _load_sync_docs()


def _load_lock_ci():
    spec = importlib.util.spec_from_file_location("lock_ci", os.path.join(SCRIPTS, "lock-ci.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


lock_ci = _load_lock_ci()


class CiWorkflowTest(unittest.TestCase):
    """Mac のジョブを節約しても、「マージされるコミットは Mac で確かめてある」を崩さない。"""

    def setUp(self):
        with open(os.path.join(HERE, "..", ".github", "workflows", "ci.yml"), encoding="utf-8") as f:
            self.text = f.read()

    def job(self, name):
        """jobs の下の1つのジョブの文を、次のジョブの手前まで取り出す。"""
        lines = self.text.split("\n")
        start = lines.index("  %s:" % name)
        end = next((i for i in range(start + 1, len(lines))
                    if lines[i].startswith("  ") and not lines[i].startswith("   ") and lines[i].strip()),
                   len(lines))
        return "\n".join(lines[start:end])

    def condition(self, name):
        """ジョブの if を、コメントと改行を除いた1行にする。"""
        body = [x for x in self.job(name).split("\n") if not x.strip().startswith("#")]
        start = next(i for i, x in enumerate(body) if x.startswith("    if:"))
        out = [body[start].split("if:", 1)[1].replace(">-", "").strip()]
        for x in body[start + 1:]:
            if not x.startswith("      "):
                break
            out.append(x.strip())
        return " ".join(x for x in out if x)

    def step(self, job, name):
        """ジョブの中の、名前のついた1つのステップの文を取り出す。"""
        lines = self.job(job).split("\n")
        start = lines.index("      - name: %s" % name)
        end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("      - ")), len(lines))
        return "\n".join(lines[start:end])

    def checkouts(self, job):
        """ジョブの中の actions/checkout のステップを、それぞれ次のステップの手前まで取り出す。"""
        lines = self.job(job).split("\n")
        out = []
        for i, x in enumerate(lines):
            if x.strip().startswith("- uses: actions/checkout@"):
                end = next((j for j in range(i + 1, len(lines)) if lines[j].startswith("      - ")), len(lines))
                out.append("\n".join(y for y in lines[i:end] if not y.strip().startswith("#")))
        return out

    @staticmethod
    def scripts(text):
        """ワークフローの文から、シェルやスクリプトとして実行される部分（run: と script:）を取り出す。"""
        lines = text.split("\n")
        out, i = [], 0
        while i < len(lines):
            m = re.match(r"^(\s*)(?:- )?(?:run|script):\s*(.*)$", lines[i])
            if not m:
                i += 1
                continue
            indent = len(lines[i]) - len(lines[i].lstrip(" "))
            if lines[i].lstrip().startswith("- "):
                indent += 2
            value = m.group(2)
            i += 1
            if re.match(r"^[|>][+-]?\d*\s*(#.*)?$", value):
                block = []
                while i < len(lines) and (not lines[i].strip() or len(lines[i]) - len(lines[i].lstrip(" ")) > indent):
                    block.append(lines[i])
                    i += 1
                out.append("\n".join(block))
            else:
                out.append(value)
        return out

    def test_Macのジョブは_holdのないPRとmainでは必ず動く(self):
        self.assertEqual(
            self.condition("mac"),
            "github.event_name == 'push' || "
            "!contains(github.event.pull_request.labels.*.name, 'hold') || "
            "contains(github.event.pull_request.labels.*.name, 'mac')")

    def test_reviewed_を外すジョブは_ラベルの付いた自分のPRでだけ動き_ほかのジョブを待たせない(self):
        self.assertEqual(
            self.condition("unreview"),
            "github.event_name == 'pull_request' && contains(github.event.pull_request.labels.*.name, 'reviewed') && "
            "github.event.pull_request.head.repo.full_name == github.repository && github.actor != 'dependabot[bot]'")
        job = self.job("unreview")
        self.assertRegex(job, r"permissions:\n      contents: read\n      pull-requests: write[^\n]*\n    steps:")
        self.assertNotIn("    needs:", job)
        self.assertNotIn("continue-on-error", job)
        types = next(x for x in self.text.split("\n") if x.strip().startswith("types:"))
        for word in ["synchronize", "reopened", "labeled"]:  # push、閉じている間に積んで開き直す、記録なしにラベルだけ付ける
            self.assertRegex(types, r"\b%s\b" % word)

    def test_自動マージの権限は_決まったものだけ(self):
        block = self.job("automerge").split("    permissions:\n")[1].split("    steps:\n")[0]
        self.assertEqual([x.split("#")[0].strip() for x in block.splitlines()], ["contents: write", "pull-requests: write", "issues: write"])

    def test_レビューの確認は_ドキュメントの直しを積む前にする(self):
        # あとにすると、レビューしていない PR のブランチにも push してしまう
        auto = self.job("automerge")
        self.assertLess(auto.index("--check"), auto.index("- name: ドキュメントの生成部分をコードに合わせる"))

    def test_自動マージは_PythonとMacのジョブの成功を待つ(self):
        auto = self.job("automerge")
        self.assertIn("    needs: [python, mac, screens-note]", auto.split("\n"))
        # always() や !cancelled() を足すと、飛ばした・落ちたジョブのあとでも動いてしまう
        self.assertNotIn("always()", auto)
        self.assertNotIn("cancelled()", auto)
        self.assertNotIn("continue-on-error", self.job("mac"))
        self.assertNotIn("continue-on-error", self.job("python"))
        self.assertNotIn("continue-on-error", self.job("screens-note"))

    def test_自動マージは_reviewedのないPRと_holdと下書きとフォークと持ち主以外のPRでは動かない(self):
        # Dependabot の PR（CI の道具を差し替える）も、作者が持ち主でないので対象にならない
        self.assertEqual(
            self.condition("automerge"),
            "github.event_name == 'pull_request' && !github.event.pull_request.draft && "
            "github.event.pull_request.head.repo.full_name == github.repository && "
            "github.event.pull_request.user.login == github.repository_owner && "
            "contains(github.event.pull_request.labels.*.name, 'reviewed') && "
            "!contains(github.event.pull_request.labels.*.name, 'hold')")

    def test_説明に画面を入れるジョブは_フォークとDependabotと_Macのジョブを飛ばしたときは動かない(self):
        self.assertEqual(
            self.condition("screens-note"),
            "!cancelled() && github.event_name == 'pull_request' && "
            "github.event.pull_request.head.repo.full_name == github.repository && github.actor != 'dependabot[bot]' && "
            "needs.mac.result != 'skipped'")
        self.assertIn("    needs: mac", self.job("screens-note").split("\n"))

    def simulate(self, event="pull_request", labels=(), draft=False, fork=False, author="me", actor="me", **outcomes):
        """ci.yml に書いてある if と needs を読み、どのジョブが動くかを求める。outcomes は、動いたジョブの結果（既定は success）。"""
        results = {}
        for name in ["python", "mac", "screens-note", "unreview", "automerge", "screens-clean"]:
            text = self.job(name)
            found = re.search(r"^    needs: \[?([^\]\n]*)", text, re.M)
            needs = [x.strip() for x in found.group(1).split(",")] if found else []
            success = all(results[x] == "success" for x in needs)
            cond = self.condition(name) if re.search(r"^    if:", text, re.M) else "true"
            # GitHub は、条件に状態の関数がなければ「needs がすべて成功」を足す（飛ばされた needs も、成功ではない）
            run = success or bool(re.search(r"\b(always|cancelled|failure|success)\(\)", cond))
            code = re.sub(r"contains\(github\.event\.pull_request\.labels\.\*\.name, ('[^']*')\)", r"(\1 in labels)", cond)
            for old, new in [("github.event_name", "event"), ("github.event.pull_request.head.repo.full_name", "head"), ("github.repository_owner", "'me'"),
                             ("github.repository", "'me/app'"), ("github.event.pull_request.user.login", "author"), ("github.actor", "actor"),
                             ("github.event.pull_request.draft", "draft"), ("cancelled()", "False"), ("true", "True"), ("&&", " and "), ("||", " or ")]:
                code = code.replace(old, new)
            code = re.sub(r"needs\.([a-z-]+)\.result", r"results['\1']", code)
            code = re.sub(r"!(?!=)", " not ", code)
            values = {"event": event, "labels": labels, "draft": draft, "head": "other/app" if fork else "me/app", "results": results,
                      "author": author, "actor": actor}
            run = run and bool(eval(code.strip(), {"__builtins__": {}}, values))
            results[name] = outcomes.get(name.replace("-", "_"), "success") if run else "skipped"
        return results

    def test_どのジョブが動くか_イベントとラベルの組み合わせの表(self):
        ok, skip, bot = "success", "skipped", "dependabot[bot]"
        table = [
            # きっかけと PR の状態                                              Mac   説明  自動マージ
            (dict(event="push"), ok, skip, skip),
            (dict(), ok, ok, skip),
            (dict(labels=["mac"]), ok, ok, skip),
            (dict(labels=["reviewed"]), ok, ok, ok),
            (dict(labels=["reviewed", "mac"]), ok, ok, ok),
            (dict(labels=["reviewed", "hold"]), skip, skip, skip),
            (dict(labels=["reviewed", "hold", "mac"]), ok, ok, skip),
            (dict(labels=["hold"]), skip, skip, skip),
            (dict(labels=["hold", "mac"]), ok, ok, skip),
            (dict(draft=True), ok, ok, skip),
            (dict(draft=True, labels=["reviewed"]), ok, ok, skip),
            (dict(draft=True, labels=["hold"]), skip, skip, skip),
            (dict(fork=True), ok, skip, skip),
            (dict(fork=True, labels=["hold"]), skip, skip, skip),
            (dict(fork=True, labels=["hold", "mac"]), ok, skip, skip),
            (dict(author=bot, actor=bot), ok, skip, skip),
            (dict(author=bot, actor=bot, labels=["hold"]), skip, skip, skip),
            (dict(author=bot), ok, ok, skip),  # 本人が Dependabot の PR の hold を外した
            (dict(author="other"), ok, ok, skip),
            (dict(labels=["reviewed"], mac="failure"), "failure", ok, skip),
            (dict(labels=["reviewed"], mac="cancelled"), "cancelled", ok, skip),
            (dict(labels=["reviewed"], screens_note="failure"), ok, "failure", skip),
            (dict(labels=["hold", "mac"], screens_note="failure"), ok, "failure", skip),
            (dict(labels=["reviewed"], python="failure"), ok, ok, skip),
        ]
        for case, mac, note, auto in table:
            with self.subTest(**case):
                got = self.simulate(**case)
                self.assertEqual((got["mac"], got["screens-note"], got["automerge"]), (mac, note, auto))

    def test_自動マージは_要る条件がそろったときに必ず動き_それ以外では動かない(self):
        yes, bot = [False, True], "dependabot[bot]"
        people = [("me", "me"), (bot, bot), (bot, "me"), ("other", "other")]  # (PR の作者, 実行を起こした人)
        for event, reviewed, hold, mac, draft, fork, (author, actor) in itertools.product(["push", "pull_request"], yes, yes, yes, yes, yes, people):
            labels = ["reviewed"] * reviewed + ["hold"] * hold + ["mac"] * mac
            for results in itertools.product(["success", "failure"], repeat=3):
                outcomes = dict(zip(["python", "mac", "screens_note"], results))
                with self.subTest(event=event, labels=labels, draft=draft, fork=fork, author=author, actor=actor, **outcomes):
                    got = self.simulate(event, labels, draft, fork, author, actor, **outcomes)
                    want = event == "pull_request" and author == "me" and reviewed and not (hold or draft or fork) and set(results) == {"success"}
                    self.assertEqual(got["automerge"] == "success", want)

    def test_画面のブランチの片づけは_main_への_push_のときだけ動く(self):
        self.assertEqual(self.condition("screens-clean"), "!cancelled() && github.event_name == 'push'")
        self.assertIn("  push:\n    branches: [main]\n", self.text)  # push で動くのは main だけ。なので、動くスクリプトも main のもの
        for case in [dict(), dict(labels=["mac"]), dict(fork=True), dict(labels=["hold"]), dict(author="dependabot[bot]", actor="dependabot[bot]")]:
            with self.subTest(**case):
                self.assertEqual(self.simulate(**case)["screens-clean"], "skipped")
        for mac in ["success", "failure"]:  # Mac のジョブが screens/main を進めたあとで動く。落ちていても片づける
            self.assertEqual(self.simulate(event="push", mac=mac)["screens-clean"], "success")
        job = self.job("screens-clean")
        self.assertIn("    needs: mac", job.split("\n"))
        self.assertNotIn("ref:", job)
        run = self.scripts(job)
        self.assertEqual(len(run), 1)
        self.assertRegex(" ".join(run[0].split()), r'^python3 scripts/pr_screens\.py --repo "\$GITHUB_REPOSITORY" --clean \|\| echo "::warning::[^"]+"$')

    def test_リポジトリに書き込めるジョブは_決まったものだけ(self):
        jobs = re.findall(r"^  ([a-z-]+):\n", self.text.split("\njobs:\n")[1], re.M)
        self.assertEqual([x for x in jobs if "contents: write" in self.job(x)], ["mac", "automerge", "screens-clean"])
        self.assertRegex(self.job("screens-clean"), r"permissions:\n      contents: write[^\n]*\n      pull-requests: read[^\n]*\n    steps:")

    def test_画面を積めなかったときは_警告を出して_次へ進む(self):
        # 警告がないと、screens/main が古いままになったことに気づけない。失敗にすると、次の「Issue を閉じる」が動かない
        run = self.scripts(self.step("automerge", "マージした PR の画面を、main の画面として残す"))
        self.assertEqual(len(run), 1)
        self.assertRegex(" ".join(run[0].split()), r'^python3 src/scripts/pr_screens\.py .* --keep \|\| echo "::warning::[^"]+"$')

    def test_画面を置くステップは_フォークとDependabotのPRでは動かない(self):
        # フォークと Dependabot の実行のトークンは読み取りだけになりうるので、push すると CI が赤になる。main への push では動かす
        step = [x.strip() for x in self.step("mac", "画面を screens/ ブランチにも置く（git だけで見られるようにする）").split("\n")]
        self.assertIn(
            "if: always() && (github.event_name == 'push' || "
            "(github.event.pull_request.head.repo.full_name == github.repository && "
            "github.actor != 'dependabot[bot]'))", step)

    def test_チェックのジョブは_取り出しのあとにトークンを残さない(self):
        # PR のコード（テスト、ビルド、スクリプト）を動かすジョブでは、.git/config にトークンを置かない
        for job in ["python", "mac", "screens-note", "screens-clean"]:
            found = self.checkouts(job)
            self.assertTrue(found, job)
            for text in found:
                self.assertIn("persist-credentials: false", [x.strip() for x in text.split("\n")], job)

    # run: の中に ${{ }} で直接書いてよいのは、外の人が中身を決められない値だけ。
    # ブランチ名・題名・本文・ラベル名・作者名などは env: に入れ、シェルの変数として読む（文字列がそのまま命令になるのを防ぐ）
    SAFE_IN_RUN = {
        "github.sha",
        "github.token",
        "github.repository",
        "github.run_id",
        "github.event.pull_request.number",
        "matrix.python",
    }

    def unsafe_in_run(self, text):
        found = []
        for script in self.scripts(text):
            for inner in re.findall(r"\$\{\{(.*?)\}\}", script, re.S):
                if inner.strip() not in self.SAFE_IN_RUN:
                    found.append(inner.strip())
        return found

    def workflows(self):
        folder = os.path.join(HERE, "..", ".github", "workflows")
        for name in sorted(os.listdir(folder)):
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                yield name, f.read()

    def test_run_の中に直接書く値は_決まった安全なものだけ(self):
        seen = 0
        for name, text in self.workflows():
            seen += len(self.scripts(text))
            self.assertEqual(self.unsafe_in_run(text), [], "%s: env: 経由にしてください" % name)
        self.assertTrue(seen)

    def test_run_の中の値の検査は_外の人が決められる値を見つける(self):
        # 検査そのものが働いていることを、書いてはいけない例で確かめる
        for bad in ["github.head_ref", "github.base_ref", "github.event.pull_request.title",
                    "github.event.pull_request.body", "github.event.pull_request.head.ref",
                    "github.event.pull_request.user.login",
                    "join(github.event.pull_request.labels.*.name, ',')",
                    "github.event.pull_request.number && github.head_ref"]:
            for form in ["      - run: echo \"${{ %s }}\"\n",
                         "      - name: x\n        run: |\n          echo ok\n\n          echo \"${{%s}}\"\n        env:\n          A: b\n",
                         "        run: >-\n          echo ${{ %s }}\n",
                         "      - uses: actions/github-script@v7\n        with:\n          script: |\n            core.info('${{ %s }}')\n"]:
                with self.subTest(bad=bad, form=form):
                    self.assertEqual(self.unsafe_in_run(form % bad), [bad])
        ok = ("      - run: echo ${{ github.sha }} ${{matrix.python}}\n"
              "        env:\n          REF: ${{ github.head_ref }}\n"
              "      - name: y\n        if: github.head_ref == 'x'\n        run: |\n          echo \"$REF\"\n"
              "        env:\n          TITLE: ${{ github.event.pull_request.title }}\n")
        self.assertEqual(self.unsafe_in_run(ok), [])

    def test_権限の強いきっかけは使わない(self):
        # pull_request_target と workflow_run は、フォークの PR でも書き込みのトークンとシークレットを持って動く
        for name, text in self.workflows():
            code = "\n".join(x.split("#", 1)[0] for x in text.split("\n"))
            for word in ["pull_request_target", "workflow_run"]:
                self.assertNotIn(word, code, name)

    def test_pip_で入れるのは_ロックファイルにあるものだけ(self):
        # 版とハッシュを決めずに入れると、差し替えられた配布物や新しい版が、だれも見ないまま CI で動く
        seen = 0
        for _, text in self.workflows():
            for script in self.scripts(text):
                for command in re.split(r"\|\||&&|;|\n", script):
                    words = command.split()
                    if "pip" not in words and "pip3" not in words:
                        continue
                    self.assertIn("install", words, command)
                    seen += 1
                    rest = words[words.index("install") + 1:]
                    self.assertIn("--require-hashes", rest, command)
                    self.assertIn("--only-binary", rest, command)
                    args = [w for i, w in enumerate(rest)
                            if not w.startswith("-") and rest[i - 1] not in ("-r", "--only-binary")]
                    self.assertEqual(args, [], "名前を直接書かず、requirements-ci.txt に足します: %s" % command)
                    self.assertEqual([rest[i + 1] for i, w in enumerate(rest) if w in ("-r", "--requirement")],
                                     ["requirements-ci.txt"], command)
                    self.assertFalse([w for w in rest if w.startswith(("-r", "--requirement")) and w not in ("-r", "--requirement")], command)
        self.assertGreaterEqual(seen, 3)  # Python のジョブと、Mac のジョブ（|| の両側）

    def test_アクションは_コミットのSHAで固定する(self):
        # タグ（@v4）は持ち主が付け替えられる。コミットの SHA なら、中身が変わらない。版は行末の注記に残す
        seen = 0
        for name, text in self.workflows():
            for line in text.split("\n"):
                if re.match(r"^\s*(- )?uses:", line):
                    seen += 1
                    self.assertRegex(line, r"uses: [\w.-]+/[\w./-]+@[0-9a-f]{40}  # v\d+\.\d+\.\d+$", name)
        self.assertGreaterEqual(seen, 5)

    def test_ランナーは_標準のものだけを使う(self):
        # 大きいランナーは public でも課金され、セルフホストは外の人の PR のコードを本人の機械で動かす
        allowed = {"ubuntu-latest", "macos-15"}
        folder = os.path.join(HERE, "..", ".github", "workflows")
        found = []
        for name in sorted(os.listdir(folder)):
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                for line in f:
                    if line.split("#", 1)[0].strip().startswith("runs-on:"):
                        found.append(line.split("#", 1)[0].split("runs-on:", 1)[1].strip())
        self.assertTrue(found)
        self.assertEqual(set(found) - allowed, set(), "標準でないランナーがあります（.claude/rules/issues.md）")

    def test_holdを外したときに_CIが動く(self):
        # reviewed を付ける（labeled）か hold を外す（unlabeled）と実行が始まり、そこで Mac のジョブが動いてからマージされる
        types = next(x for x in self.text.split("\n") if x.strip().startswith("types:"))
        self.assertRegex(types, r"\blabeled\b")
        self.assertIn("unlabeled", types)


class IssueTemplateTest(unittest.TestCase):
    """外の人が立てた Issue に、Claude が進めてよい印（claude ラベル）が自動で付かない。"""

    def test_テンプレートは_ラベルを自動で付けない(self):
        folder = os.path.join(HERE, "..", ".github", "ISSUE_TEMPLATE")
        names = sorted(os.listdir(folder))
        self.assertTrue(names)
        for name in names:
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                for line in f:
                    with self.subTest(name=name):
                        self.assertFalse(re.match(r"^labels\s*:", line), line)
                        if name.endswith(".md"):
                            self.assertFalse(re.match(r"^\s*labels\s*:", line), line)


class DependabotTest(unittest.TestCase):
    """更新の PR は出るが、人の目を通らずには入らない。"""

    def setUp(self):
        with open(os.path.join(HERE, "..", ".github", "dependabot.yml"), encoding="utf-8") as f:
            self.text = f.read()

    def blocks(self):
        parts = re.split(r"\n  - package-ecosystem:", self.text)
        return {p.split("\n", 1)[0].strip().strip('"'): p for p in parts[1:]}

    def test_pip_と_アクションの更新を見る(self):
        self.assertEqual(sorted(self.blocks()), ["github-actions", "pip"])
        for name, block in self.blocks().items():
            self.assertIn('    directory: "/"', block.split("\n"), name)

    def test_更新のPRには_holdが付く(self):
        for name, block in self.blocks().items():
            self.assertIn('    labels: ["hold"]', block.split("\n"), name)


class LockCiTest(unittest.TestCase):
    """CI の道具のロックファイル（requirements-ci.txt）と、それを作るスクリプト。PyPI には接続しない。"""

    A, B, C, D = "a" * 64, "b" * 64, "c" * 64, "d" * 64

    def setUp(self):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(d))
        self.path = os.path.join(d, "requirements-ci.txt")
        self.asked = []

    def pypi(self, name, version, requires=None, drop=(), yanked=(), extra=()):
        files = [("%s-%s-py3-none-manylinux_2_17_x86_64.manylinux2014_x86_64.whl" % (name, version), self.A, "bdist_wheel"),
                 ("%s-%s-py3-none-macosx_11_0_arm64.whl" % (name, version), self.B, "bdist_wheel"),
                 ("%s-%s-py3-none-win_amd64.whl" % (name, version), self.C, "bdist_wheel"),
                 ("%s-%s-py3-none-musllinux_1_2_x86_64.whl" % (name, version), self.C, "bdist_wheel"),
                 ("%s-%s-py3-none-manylinux_2_17_aarch64.whl" % (name, version), self.C, "bdist_wheel"),
                 ("%s-%s-py3-none-macosx_10_12_x86_64.whl" % (name, version), self.C, "bdist_wheel"),
                 ("%s-%s.tar.gz" % (name, version), self.D, "sdist")] + list(extra)
        return {"info": {"requires_dist": requires},
                "urls": [{"filename": f, "packagetype": t, "digests": {"sha256": h}, "yanked": any(y in f for y in yanked)}
                         for f, h, t in files if not any(x in f for x in drop)]}

    def opener(self, answers):
        @contextlib.contextmanager
        def fake(url, timeout=None):
            self.asked.append(url)
            if url not in answers:
                raise OSError("HTTP 404")
            yield io.BytesIO(json.dumps(answers[url]).encode("utf-8"))
        return fake

    def run_main(self, argv, answers=None, version_of=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = lock_ci.main(argv, self.path, self.opener(answers or {}), version_of or (lambda name: None))
        return code, out.getvalue() + err.getvalue()

    def url(self, name, version):
        return "https://pypi.org/pypi/%s/%s/json" % (name, version)

    def locked(self):
        with open(self.path, encoding="utf-8") as f:
            return lock_ci.parse(f.read())

    # --- リポジトリのロックファイル

    def test_ロックファイルは_どの行にも版とハッシュがある(self):
        with open(lock_ci.LOCK, encoding="utf-8") as f:
            entries = lock_ci.parse(f.read())
        self.assertIn("ruff", [name for name, _, _ in entries])
        for name, version, hashes in entries:
            self.assertRegex(version, r"^\d+\.\d+\.\d+$", name)
            # CI が使う環境（Linux x86_64 と macOS arm64）の分
            self.assertGreaterEqual(len(hashes), len(lock_ci.PLATFORMS), name)
            self.assertEqual(len(set(hashes)), len(hashes), name)

    def test_ロックファイルは_スクリプトが書く形のまま(self):
        # 手で書き足した行（ハッシュのない行、-r や --index-url など）がないこと
        with open(lock_ci.LOCK, encoding="utf-8") as f:
            text = f.read()
        self.assertTrue(text.startswith(lock_ci.HEADER))
        for line in text.split("\n"):
            self.assertRegex(line, r"^(#.*|[A-Za-z0-9._-]+==[0-9.]+ \\|    --hash=sha256:[0-9a-f]{64}( \\)?|)$")

    # --- 読む

    def test_版のない行_ハッシュのない行_ほかの指定は_読まない(self):
        for bad in ["ruff\n", "ruff>=0.17\n", "ruff==0.17.8\n", "ruff==0.17.8 --hash=md5:abc\n",
                    "ruff==0.17.8 --hash=sha256:%s\nruff==0.17.9 --hash=sha256:%s\n" % (self.A, self.B),
                    "ruff==0.17.8 --hash=sha256:%s \\\n" % self.A,
                    "-r other.txt\n", "--index-url https://example.com/simple\n",
                    "ruff==0.17.8 --hash=sha256:%s --index-url=https://example.com\n" % self.A,
                    "ruff @ https://example.com/ruff.whl --hash=sha256:%s\n" % self.A,
                    "ruff==0.17.8 --hash=sha256:%s\n" % self.A[:63]]:
            with self.subTest(bad=bad):
                with self.assertRaises(lock_ci.LockError):
                    lock_ci.parse(bad)

    def test_行の続きと注記を読む(self):
        text = "# 注記\nruff==0.17.8 \\\n    --hash=sha256:%s \\\n    --hash=sha256:%s\n\nother==1.2 --hash=sha256:%s\n" % (
            self.A, self.B, self.C)
        self.assertEqual(lock_ci.parse(text), [("ruff", "0.17.8", [self.A, self.B]), ("other", "1.2", [self.C])])

    # --- 作る

    def test_版を指定すると_CIの環境の配布物のハッシュだけを書く(self):
        code, out = self.run_main(["ruff==0.17.8"], {self.url("ruff", "0.17.8"): self.pypi("ruff", "0.17.8")})
        self.assertEqual(code, 0, out)
        # Windows、musl、ほかの CPU、ソース（sdist）のハッシュは入れない
        self.assertEqual(self.locked(), [("ruff", "0.17.8", sorted([self.A, self.B], reverse=True))])
        with open(self.path, encoding="utf-8") as f:
            text = f.read()
        self.assertTrue(text.startswith(lock_ci.HEADER))
        self.assertIn("ruff-0.17.8-py3-none-macosx_11_0_arm64.whl", text)

    def test_引数なしなら_いまの版のままハッシュを取り直す(self):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("ruff==0.17.8 --hash=sha256:%s\n" % self.D)
        code, out = self.run_main([], {self.url("ruff", "0.17.8"): self.pypi("ruff", "0.17.8")})
        self.assertEqual(code, 0, out)
        self.assertEqual(self.asked, [self.url("ruff", "0.17.8")])
        self.assertEqual(sorted(self.locked()[0][2]), [self.A, self.B])

    def test_版を上げると_その道具だけが変わり_ほかは残る(self):
        answers = {self.url("ruff", "0.17.8"): self.pypi("ruff", "0.17.8"),
                   self.url("ruff", "0.18.0"): self.pypi("ruff", "0.18.0"),
                   self.url("other", "1.0"): self.pypi("other", "1.0")}
        self.assertEqual(self.run_main(["ruff==0.17.8", "other==1.0"], answers)[0], 0)
        self.assertEqual(self.run_main(["ruff==0.18.0"], answers)[0], 0)
        self.assertEqual([(n, v) for n, v, _ in self.locked()], [("other", "1.0"), ("ruff", "0.18.0")])

    def test_作れないときは_ロックファイルを書き換えない(self):
        before = "ruff==0.17.8 --hash=sha256:%s\n" % self.D
        cases = {
            "PyPI に届かない": {},
            "Mac の配布物がない": {self.url("ruff", "0.18.0"): self.pypi("ruff", "0.18.0", drop=["macosx_11_0_arm64"])},
            "Linux の配布物がない": {self.url("ruff", "0.18.0"): self.pypi("ruff", "0.18.0", drop=["manylinux_2_17_x86_64"])},
            "取り下げられている": {self.url("ruff", "0.18.0"): self.pypi("ruff", "0.18.0", yanked=["macosx_11_0_arm64"])},
            "ロックにない依存がある": {self.url("ruff", "0.18.0"): self.pypi("ruff", "0.18.0", requires=["other>=1.0"])},
            "Python の版ごとの配布物": {self.url("ruff", "0.18.0"): self.pypi(
                "ruff", "0.18.0", extra=[("ruff-0.18.0-cp39-cp39-macosx_11_0_arm64.whl", self.C, "bdist_wheel")])},
        }
        for label, answers in cases.items():
            with self.subTest(label):
                with open(self.path, "w", encoding="utf-8") as f:
                    f.write(before)
                code, out = self.run_main(["ruff==0.18.0"], answers)
                self.assertEqual(code, 2, out)
                self.assertIn("NG:", out)
                with open(self.path, encoding="utf-8") as f:
                    self.assertEqual(f.read(), before)

    def test_追加の機能のためだけの依存は_求めない(self):
        data = self.pypi("ruff", "0.18.0", requires=['other>=1.0; extra == "dev"'])
        self.assertEqual(self.run_main(["ruff==0.18.0"], {self.url("ruff", "0.18.0"): data})[0], 0)

    def test_依存も一緒に指定すれば_作れる(self):
        answers = {self.url("ruff", "0.18.0"): self.pypi("ruff", "0.18.0", requires=["other>=1.0"]),
                   self.url("other", "1.0"): self.pypi("other", "1.0")}
        self.assertEqual(self.run_main(["ruff==0.18.0", "other==1.0"], answers)[0], 0)

    def test_名前と版の形でない指定は_PyPIに聞かずに断る(self):
        for bad in ["ruff", "ruff>=0.17", "ruff==0.17.8/../../x", "../x==1.0", "ruff==latest", "--force"]:
            with self.subTest(bad=bad):
                code, out = self.run_main([bad])
                self.assertEqual(code, 2, out)
        self.assertEqual(self.asked, [])
        self.assertFalse(os.path.exists(self.path))

    # --- 手元の版

    def test_手元の版が同じなら_何も言わない(self):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("ruff==0.17.8 --hash=sha256:%s\n" % self.A)
        self.assertEqual(self.run_main(["--installed"], version_of=lambda name: "0.17.8"), (0, ""))
        self.assertEqual(self.asked, [])

    def test_手元の版が違うか_入っていなければ_知らせる(self):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("ruff==0.17.8 --hash=sha256:%s\n" % self.A)
        code, out = self.run_main(["--installed"], version_of=lambda name: "0.16.9")
        self.assertEqual(code, 1)
        self.assertIn("手元 0.16.9、CI 0.17.8", out)
        code, out = self.run_main(["--installed"], version_of=lambda name: None)
        self.assertEqual(code, 1)
        self.assertIn("ruff が入っていません", out)

    def test_check_sh_は_版が違っても止めずに_最後にも知らせる(self):
        with open(os.path.join(SCRIPTS, "check.sh"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn('scripts/lock-ci.py --installed', text)
        self.assertLess(text.index("scripts/lock-ci.py --installed"), text.index("-m ruff check ."))
        self.assertIn("lint の結果が CI と違うことがあります", text.split("すべて通りました")[1])


# 初期値をどれも違う値に変えたもの。生成の関数どうしを比べると、関数の中身の誤り（別の設定を読む、値を直接書く）に
# 気づけないので、変えた値が、決まった行に現れるかを見る
CHANGED = {
    "watch_seconds": 90, "gather_seconds": 25, "work_hours": ["00:30", "18:05"], "workdays": [1, 2, 3], "notify": False,
    "retention_days": 30, "keep_awake": True,
    "budget": {"daily_usd": 11.5, "monthly_usd": 170.0, "call_usd": 0.25, "tool_call_usd": 6.0},
    "atlassian": dict(docdata.config.DEFAULTS["atlassian"], due_within_days=5),
}
CHANGED_MAX_PER_HOUR = 23
# 60で割り切れない秒と、いまと違う「初期値」の権限
CHANGED_TIMEOUT = {"text": 75, "read": 120, "edit": 1830}
CHANGED_ACCESS = "read"


class DocDataTest(unittest.TestCase):
    """README と仕様書が一緒に使う、値の書き方。"""

    def test_時刻は_頭の0を1つだけ取る(self):
        for hours, want in [(["00:30", "19:00"], "0:30〜19:00"), (["09:00", "10:05"], "9:00〜10:05"),
                            (["00:00", "00:01"], "0:00〜0:01"), (["9:00", "23:59"], "9:00〜23:59")]:
            with self.subTest(hours=hours), mock.patch.dict(docdata.config.DEFAULTS, {"work_hours": hours}):
                self.assertEqual(docdata.hours(), want)

    def test_時間切れは_60で割り切れない秒を切り捨てない(self):
        for seconds, want in [(240, "4分"), (3600, "60分"), (90, "1分30秒"), (601, "10分1秒"), (45, "45秒")]:
            with self.subTest(seconds=seconds):
                self.assertEqual(docdata.duration(seconds), want)

    def test_変えた初期値は_どれもいまの初期値と違う(self):
        # 同じ値が混ざると、その値を直接書いてしまっても、下のテストが通る
        now = docdata.config.DEFAULTS
        for k, v in CHANGED.items():
            for key, new, old in ([(k + "." + x, v[x], now[k][x]) for x in v] if isinstance(v, dict) else [(k, v, now[k])]):
                if not key.startswith("atlassian.") or key == "atlassian.due_within_days":
                    with self.subTest(key=key):
                        self.assertNotEqual(new, old)
        self.assertNotEqual(CHANGED_MAX_PER_HOUR, docdata.wf.WORKFLOW["max_per_hour"])
        self.assertNotEqual(CHANGED_ACCESS, docdata.wf.STEP["access"])
        for k, v in docdata.engine.TIMEOUT.items():
            self.assertNotEqual(CHANGED_TIMEOUT[k], v)


class SyncDocsTest(unittest.TestCase):
    """README の生成部分。リポジトリの README がずれていても、自動マージが直すので、ここでは失敗にしない。"""

    def setUp(self):
        with open(sync_docs.README, encoding="utf-8") as f:
            self.readme = f.read()
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(d))
        self.path = os.path.join(d, "README.md")

    def run_main(self, text, *argv):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(text)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = sync_docs.main(list(argv), self.path)
        with open(self.path, encoding="utf-8") as f:
            return code, out.getvalue() + err.getvalue(), f.read()

    def rows(self, name):
        """作り直した README の、その生成部分にある表の行（見出しを含む）。"""
        part = sync_docs._pattern(name).search(sync_docs.render(self.readme)).group(0)
        return [[c.strip() for c in x.strip("|").split("|")] for x in part.splitlines() if x.startswith("| ")]

    def outside(self, text):
        """目印の外だけを残した文章。"""
        for name in sync_docs.BLOCKS:
            text = sync_docs._pattern(name).sub("", text)
        return text

    def test_README_に_すべての生成部分の目印がある(self):
        for name in sync_docs.BLOCKS:
            with self.subTest(name=name):
                self.assertEqual(len(sync_docs._pattern(name).findall(self.readme)), 1)

    def test_作り直した生成部分は_コードと一致する(self):
        code, _, written = self.run_main(self.readme)
        self.assertEqual(code, 0)
        for name, make in sync_docs.BLOCKS.items():
            with self.subTest(name=name):
                self.assertIn((sync_docs.BEGIN % name) + "\n" + make() + "\n" + sync_docs.END, written)
        for label in list(docdata.wf.STEPS.values()) + [v[0] for v in docdata.wf.EVENTS.values()]:
            self.assertIn(label, written)
        for t in docdata.wf.TEMPLATES:
            self.assertIn(t["name"], written)
        for k in docdata.wf.VARS:
            self.assertIn("`{{%s}}`" % k, written)
        self.assertEqual(self.run_main(written, "--check")[0], 0)

    def test_check_は_ずれを見つけて_書き換えない(self):
        synced = sync_docs.render(self.readme)
        broken = synced.replace("| 知らせる | いいえ |", "| 知らせる | はい |")
        self.assertNotEqual(broken, synced)
        code, out, after = self.run_main(broken, "--check")
        self.assertEqual(code, 1)
        self.assertIn("ずれています: きっかけとやること", out)
        self.assertIn("-| 知らせる | はい |", out)
        self.assertIn("+| 知らせる | いいえ |", out)
        self.assertNotIn("ずれています: 差し込める言葉", out)
        self.assertEqual(after, broken)

    def test_引数なしなら_ずれを直す(self):
        synced = sync_docs.render(self.readme)
        code, out, after = self.run_main(synced.replace("| 知らせる | いいえ |", "| 知らせる | はい |"))
        self.assertEqual(code, 0)
        self.assertIn("きっかけとやること", out)
        self.assertEqual(after, synced)

    def test_目印の外は変えない(self):
        text = "前書き  \n\t行末の空白や | 表の記号 | も、そのまま。\n" + self.readme.replace(
            "## 3. ワークフローを組む", "## 3. ワークフローを組む（手で書いた見出し）") + "\n末尾に足した行"
        broken = sync_docs._pattern("設定の初期値").sub(lambda m: m.group(1) + "古い中身\n" + m.group(2), text)
        code, _, after = self.run_main(broken)
        self.assertEqual(code, 0)
        self.assertNotIn("古い中身", after)
        self.assertEqual(self.outside(after), self.outside(text))
        self.assertTrue(after.startswith("前書き  \n\t行末の空白や | 表の記号 | も、そのまま。\n"))
        self.assertTrue(after.endswith("\n末尾に足した行"))

    def test_コードに種類を足すと_生成結果に現れる(self):
        wf = docdata.wf
        with mock.patch.dict(wf.EVENTS, {"mail.received": ("メールが届いた", {"vip": "大事な相手から"})}), \
                mock.patch.dict(wf.STEPS, {"mail_send": "メールを送る"}), \
                mock.patch.object(wf, "WRITES", wf.WRITES + ("mail_send",)), \
                mock.patch.dict(wf.VARS, {"subject": "件名"}), \
                mock.patch.object(wf, "catalog", self._catalog_with(wf.catalog, "mail.received")):
            out = sync_docs.render(self.readme)
        self.assertIn("| メールが届いた | 大事な相手から | ", out)
        self.assertIn("| メールを送る | はい（実行前に確認するかを選べる） |", out)
        self.assertIn("| `{{subject}}` | 件名 |", out)
        self.assertNotIn("メールが届いた", sync_docs.render(self.readme))

    @staticmethod
    def _catalog_with(original, event):
        # catalog は、きっかけごとの「場所」の選択肢を自前の表で持つ。足した種類の分を補ってから呼ぶ
        def catalog(conf):
            try:
                return original(conf)
            except KeyError:
                pass
            wf = docdata.wf
            events = dict(wf.EVENTS)
            extra = events.pop(event)
            with mock.patch.object(wf, "EVENTS", events):
                cat = original(conf)
            cat["events"].append({"key": event, "label": extra[0], "places": [], "steps": list(wf.STEPS),
                                  "when": [{"key": k, "value": v} for k, v in extra[1].items()]})
            return cat
        return catalog

    def test_ひな形を足すと_生成結果に現れる(self):
        wf = docdata.wf
        new = wf._w("t-new", "新しいひな形", "jira.due", [wf._s("jira_transition", status="対応中", confirm=False)], enabled=False)
        with mock.patch.object(wf, "TEMPLATES", wf.TEMPLATES + [new]):
            out = sync_docs.render(self.readme)
        self.assertIn("| 新しいひな形 | Jira の期限が近づいた | Jira の状態を変える（自動） | ひな形から作る |", out)

    def test_設定の初期値を変えると_生成結果に現れる(self):
        with mock.patch.dict(docdata.config.DEFAULTS, CHANGED), \
                mock.patch.dict(docdata.wf.WORKFLOW, {"max_per_hour": CHANGED_MAX_PER_HOUR}):
            rows = self.rows("設定の初期値")
        self.assertEqual(rows, [
            ["項目", "初期値"],
            ["1日・1か月の費用の上限", "$11.5 / $170"],
            ["Claude 1回の費用の上限", "$0.25（文字を読むだけ）、$6（フォルダやコネクタを使う）"],
            ["勤務時間・曜日", "0:30〜18:05、火〜木"],
            ["Mac に残す本文の保存日数", "30日"],
            ["GitHub・Jira・Confluence を確認する間隔", "90秒"],
            ["Slack の連投をまとめるために待つ時間", "25秒"],
            ["Jira の期限の何日前から知らせるか", "5日"],
            ["Mac の通知", "オフ"],
            ["電源につないでいる間は、Mac をスリープさせない", "オン"],
            ["ワークフローごとの1時間の実行回数の上限", "23回"]])

    def test_権限の時間切れと初期値の印を変えると_生成結果に現れる(self):
        with mock.patch.dict(docdata.engine.TIMEOUT, CHANGED_TIMEOUT), \
                mock.patch.dict(docdata.wf.STEP, {"access": CHANGED_ACCESS}):
            rows = self.rows("Claude の権限")
        label = docdata.wf.ACCESS
        self.assertEqual(rows[1:], [
            [label["text"], "1分15秒"],
            [label["read"] + "（「Claude を呼ぶ」を足したときの初期値）", "2分"],
            [label["edit"], "30分30秒"]])

    def test_書き込みかどうかと返信できるかを変えると_生成結果に現れる(self):
        wf = docdata.wf
        with mock.patch.object(wf, "WRITES", ("notify",)), mock.patch.object(wf, "REPLY_EVENTS", ("schedule",)):
            rows = self.rows("きっかけとやること")
        for k, label in wf.STEPS.items():
            self.assertIn([label, "はい（実行前に確認するかを選べる）" if k == "notify" else "いいえ"], rows)
        can_reply = [r[0] for r in rows if len(r) == 3 and wf.STEPS["reply"] in r[2].split("、")]
        self.assertEqual(can_reply, [wf.EVENTS["schedule"][0]])

    def test_設定に項目を足したのに扱いを決めていなければ_止まる(self):
        with mock.patch.dict(docdata.config.DEFAULTS, {"new_option": 1}):
            with self.assertRaisesRegex(docdata.DocError, "new_option"):
                sync_docs.render(self.readme)
            self.assertEqual(self.run_main(self.readme, "--check")[0], 2)

    def test_目印がなければ_作れないと知らせる(self):
        code, out, after = self.run_main(self.readme.replace(sync_docs.END, "", 1))
        self.assertEqual(code, 2)
        self.assertIn("目印", out)
        self.assertEqual(after, self.readme.replace(sync_docs.END, "", 1))

    def test_コマンドとして_check_が動く(self):
        done = subprocess.run([sys.executable, os.path.join(SCRIPTS, "sync-docs.py"), "--check"],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertIn(done.returncode, (0, 1), done.stderr.decode())


class CheckShTest(unittest.TestCase):
    """scripts/check.sh の、README の生成部分を確かめる行。

    本物の check.sh を、何もしない代役の Python（PYTHON）で動かす。lint もテストも仕様書の生成も素通りするので、
    結果を決めるのは sync-docs.py --check の終了コードを受ける行だけになる（先に走るテストが落ちるから止まる、に頼らない）。
    """

    DONE = "すべて通りました"
    GUIDE = "ずれていますが"

    def run_check(self, code):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(d))
        fake = os.path.join(d, "python")
        with open(fake, "w", encoding="utf-8") as f:
            f.write('#!/bin/bash\ncase "$*" in *"sync-docs.py --check"*) exit %d;; esac\nexit 0\n' % code)
        os.chmod(fake, 0o755)
        done = subprocess.run(["bash", os.path.join(SCRIPTS, "check.sh")], env=dict(os.environ, PYTHON=fake),
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        return done.returncode, done.stdout.decode()

    def test_ずれがなければ_案内を出さずに通す(self):
        code, out = self.run_check(0)
        self.assertEqual(code, 0, out)
        self.assertIn(self.DONE, out)
        self.assertNotIn(self.GUIDE, out)

    def test_ずれ_終了コード1_は_案内を出して通す(self):
        code, out = self.run_check(1)
        self.assertEqual(code, 0, out)
        self.assertIn(self.GUIDE, out)
        self.assertIn(self.DONE, out)

    def test_作れない_終了コード2_ときは_同じ終了コードで止まる(self):
        code, out = self.run_check(2)
        self.assertEqual(code, 2, out)
        self.assertNotIn(self.DONE, out)
        self.assertNotIn(self.GUIDE, out)

    def test_それ以外の_0でない終了コードでも止まる(self):
        for rc in (3, 127, 139):
            with self.subTest(rc=rc):
                code, out = self.run_check(rc)
                self.assertEqual(code, rc, out)
                self.assertNotIn(self.DONE, out)
                self.assertNotIn(self.GUIDE, out)


class SpecBuildTest(unittest.TestCase):
    """機能仕様書。表はコードから作り、説明のない種類があれば止まる。"""

    BUILD = os.path.join(HERE, "..", "docs", "spec", "build.py")

    def build(self, patch=""):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(d))
        out = os.path.join(d, "spec.html")
        code = "import runpy, sys\nsys.path.insert(0, %r)\nfrom andoon import workflows as wf, config\n%s\nsys.argv = ['build.py', %r]\nrunpy.run_path(%r, run_name='__main__')" % (
            os.path.join(HERE, ".."), patch, out, self.BUILD)
        done = subprocess.run([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        html = ""
        if os.path.exists(out):
            with open(out, encoding="utf-8") as f:
                html = f.read()
        return done.returncode, done.stderr.decode(), html

    def test_表は_コードの種類をすべて載せる(self):
        code, err, html = self.build()
        self.assertEqual(code, 0, err)
        wf = docdata.wf
        self.assertEqual(html.count("<td>T-"), len(wf.EVENTS))
        self.assertEqual(html.count("<td>A-"), len(wf.STEPS))
        for t in wf.TEMPLATES:
            self.assertIn("<td>%s</td>" % t["name"].replace("Slack で", "Slackで").replace("GitHub の", "GitHubの").replace("Jira の", "Jiraの"), html)
        for k in wf.VARS:
            self.assertIn("<code>{{%s}}</code>" % k, html)
        self.assertIn(["本文の保存日数", "%d日" % docdata.config.DEFAULTS["retention_days"], "1〜90日"], self.rows(html))

    @staticmethod
    def rows(html):
        """仕様書のすべての表の行。飾りの目印（<code> など）は外す。"""
        return [[re.sub(r"<[^>]+>", "", c) for c in re.findall(r"<td>(.*?)</td>", r, re.S)]
                for r in re.findall(r"<tr>(.*?)</tr>", html, re.S)]

    def test_初期値を変えると_仕様書に現れる(self):
        code, err, html = self.build("config.DEFAULTS.update(%r); wf.WORKFLOW['max_per_hour'] = %d" % (CHANGED, CHANGED_MAX_PER_HOUR))
        self.assertEqual(code, 0, err)
        got = {r[0]: r[1] for r in self.rows(html) if len(r) == 3}
        for label, want in [("期限の何日前から出来事にするか", "5日"), ("勤務時間・曜日", "0:30〜18:05、火〜木"),
                            ("電源接続中はスリープさせない", "オン"), ("Macの通知", "オフ"), ("本文の保存日数", "30日"),
                            ("1日・1か月の上限", "$11.5 / $170"),
                            ("Claude 1回の上限", "$0.25（文字を読むだけ）、$6（フォルダやコネクタを使う）")]:
            with self.subTest(label=label):
                self.assertEqual(got[label], want)
        self.assertEqual({r[0]: r[2] for r in self.rows(html) if len(r) == 3}["費用の上限"], "1日$11.5、1か月$170（変更可）")
        self.assertIn("（初期値23回、1〜120回）", html)
        self.assertIn("Slackは25秒待って連投をまとめる", html)
        self.assertIn("連投を待つ秒数（25秒）、GitHub・Jira・Confluenceの確認間隔（90秒、これより短くできない）", html)

    def test_確認する間隔を変えると_受信の章に現れる(self):
        code, err, html = self.build("config.DEFAULTS['watch_seconds'] = 90")
        self.assertEqual(code, 0, err)
        self.assertIn("ほかは90秒おきに受け取る", html)
        got = {r[0]: r[1] for r in self.rows(html) if len(r) == 3}
        self.assertEqual(got["GitHub"], "通知のAPIを、リポジトリごとに90秒おきに読む")
        self.assertEqual(got["Jira"], "90秒おきに検索する")
        self.assertEqual(got["Confluence"], "90秒おきに検索する")
        self.assertNotIn("60秒", html.split('id="events"')[1].split("</section>")[0])

    def test_権限の時間切れを変えると_仕様書に現れる(self):
        code, err, html = self.build("from andoon import engine; engine.TIMEOUT.update(%r)" % CHANGED_TIMEOUT)
        self.assertEqual(code, 0, err)
        got = {r[0]: r[2] for r in self.rows(html) if len(r) == 3}
        for k, want in [("text", "1分15秒"), ("read", "2分"), ("edit", "30分30秒")]:
            with self.subTest(access=k):
                self.assertEqual(got[docdata.wf.ACCESS[k]], want)

    def test_返信できるかと_書き込みかどうかを変えると_仕様書に現れる(self):
        wf = docdata.wf
        code, err, html = self.build("wf.REPLY_EVENTS = ('schedule',); wf.WRITES = ('notify',)")
        self.assertEqual(code, 0, err)
        last = {r[0]: r[-1] for r in self.rows(html) if r}
        self.assertEqual([last["T-%02d" % n] for n in range(1, len(wf.EVENTS) + 1)],
                         ["できる" if e == "schedule" else "できない" for e in wf.EVENTS])
        self.assertEqual([last["A-%02d" % n] for n in range(1, len(wf.STEPS) + 1)],
                         ["選べる" if k == "notify" else "—" for k in wf.STEPS])

    def test_ひな形の時刻は_頭の0を1つだけ取る(self):
        code, err, html = self.build("[t for t in wf.TEMPLATES if t['id'] == 't-morning'][0]['trigger']['time'] = '00:30'")
        self.assertEqual(code, 0, err)
        flow = {r[0]: r[1] for r in self.rows(html) if len(r) == 3}["朝のまとめ"]
        self.assertTrue(flow.startswith("0:30 → "), flow)

    def test_説明のない種類があれば_止まる(self):
        for patch, word in [("wf.STEPS['mail_send'] = 'メールを送る'", "mail_send"),
                            ("wf.ACCESS['admin'] = '何でも'; __import__('andoon.engine').engine.TIMEOUT['admin'] = 60", "admin"),
                            ("config.DEFAULTS['new_option'] = 1", "new_option")]:
            with self.subTest(patch=patch):
                code, err, html = self.build(patch)
                self.assertNotEqual(code, 0)
                self.assertIn("DocError", err)
                self.assertIn(word, err)
                self.assertEqual(html, "")

    def test_検証状況の件数は_数えた結果から作る(self):
        real = docdata.checks()
        # いまの件数だけで見ると、たまたま同じ数を手で書いてあっても通る。数えた結果を差し替えた場合も見る
        for c in [real, {"scenarios": 133, "tests": 233, "mac": 33}, {"scenarios": 33, "tests": 1133, "mac": 3}]:
            with self.subTest(checks=c):
                patch = "" if c is real else "sys.path.insert(0, %r); import docdata; docdata.checks = lambda: %r" % (SCRIPTS, c)
                code, err, html = self.build(patch)
                self.assertEqual(code, 0, err)
                part = html.split("<h3>検証状況</h3>")[1].split("<h3>")[0]
                # 「133件」の中の「33件」を取り違えないよう、文字列を探さず、数字の全体を取り出して比べる
                self.assertEqual([int(n) for n in re.findall(r"([0-9]+)件", part)],
                                 [c["scenarios"], c["tests"], c["mac"], c["mac"]])
                self.assertIn("シナリオ%d件とテスト%d件" % (c["scenarios"], c["tests"]), part)

    def test_検証状況の_Python_の版は_CI_の設定から作る(self):
        code, err, html = self.build()
        self.assertEqual(code, 0, err)
        self.assertIn("（Python %sと、Mac" % "、".join(docdata.ci_pythons()), html)  # 前後まで見て、版の過不足に気づく


class ChecksCountTest(unittest.TestCase):
    """仕様書に載せるシナリオとテストの件数。手で書かず、数えたものを載せる。"""

    def test_数えた件数は_実際に実行した件数と同じ(self):
        # 下で同じテスト一式をもう一度動かす。その中でさらに動かして終わらなくなるのを防ぐ
        if os.environ.get("ANDOON_COUNTING"):
            self.skipTest("件数を確かめるための実行の中なので、重ねて動かしません")
        env = dict(os.environ, ANDOON_COUNTING="1")
        env.pop("ANDOON_APP", None)  # @mac のシナリオが飛ばされる数も確かめるため、どこでも同じ条件にする
        done = subprocess.run([sys.executable, "-m", "unittest", "discover", "-v", "-s", HERE],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        out = done.stderr.decode()
        ran = re.search(r"Ran (\d+) tests", out)
        self.assertTrue(ran, out)
        c = docdata.checks()
        self.assertEqual(c["scenarios"] + c["tests"], int(ran.group(1)))
        # 飛ばされた数の合計は、環境（claude があるかなど）で変わる。@mac のシナリオは、飛ばした理由の文で数える
        self.assertEqual(c["mac"], out.count("@mac のシナリオは"))

    def test_シナリオの件数は_features_のシナリオの数(self):
        c = docdata.checks()
        n = mac = 0
        for name in os.listdir(os.path.join(HERE, "..", "features")):
            with open(os.path.join(HERE, "..", "features", name), encoding="utf-8") as f:
                lines = [x.strip() for x in f]
            n += sum(x.startswith("シナリオ:") for x in lines)
            mac += sum(x == "@mac" for x in lines)
        self.assertEqual((c["scenarios"], c["mac"]), (n, mac))
        self.assertGreater(c["tests"], 0)

    def test_読み込めないテストがあれば_止まる(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "test_broken.py"), "w", encoding="utf-8") as f:
                f.write("import no_such_module_andoon\n")
            with self.assertRaisesRegex(docdata.DocError, "test_broken"):
                docdata.checks(tests=d)

    def test_CI_の_Python_の版を_設定から読む(self):
        self.assertEqual(docdata.ci_pythons('        python: ["3.10", "3.13"]  # 説明\n'), ["3.10", "3.13"])
        self.assertEqual(docdata.ci_pythons(), docdata.ci_pythons(open(
            os.path.join(HERE, "..", ".github", "workflows", "ci.yml"), encoding="utf-8").read()))
        self.assertTrue(docdata.ci_pythons())

    def test_CI_の設定に版が見つからなければ_止まる(self):
        with self.assertRaisesRegex(docdata.DocError, "Python"):
            docdata.ci_pythons("jobs:\n  python:\n    runs-on: ubuntu-latest\n")


if __name__ == "__main__":
    unittest.main()
