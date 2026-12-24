"""scripts/ に置いた、開発用の小さなスクリプトのテスト。"""
import contextlib
import importlib.util
import io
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

    def test_よそのリポジトリの指定や_番号に続く文字があるものは拾わない(self):
        self.assertEqual(closing_issues("Closes someone/else#9\nFixes #10abc\nCloses #0"), [])

    def test_本文に記号が入っていても_番号だけを返す(self):
        body = "Closes #14\n`$(rm -rf /)` \"; echo 'x' && fixes #2; exit 1 #\n"
        self.assertEqual(closing_issues(body), [14, 2])

    def test_コマンドとして_標準入力の本文から1行に1つずつ出す(self):
        done = subprocess.run(
            [sys.executable, os.path.join(SCRIPTS, "closing_issues.py")],
            input="Closes #14\r\n日本語の説明。Fixes #3\r\n".encode("utf-8"),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True,
        )
        self.assertEqual(done.stdout.decode().split(), ["14", "3"])
        self.assertEqual(done.stderr, b"")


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
        self.assertRegex(jobs["screens-note"], r"permissions:\n      contents: read\n      pull-requests: write\n    steps:")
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
        self.assertNotIn("force", jobs["automerge"])
        self.assertIn("parents: [$old, $sha]", jobs["automerge"])
        self.assertRegex(jobs["automerge"], r'PATCH "\$repo/git/refs/heads/screens/main" -f sha="\$new" --silent')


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


def _load_sync_docs():
    # ファイル名にハイフンがあり import 文では読めないので、場所を指定して読む
    spec = importlib.util.spec_from_file_location("sync_docs", os.path.join(SCRIPTS, "sync-docs.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sync_docs = _load_sync_docs()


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
        with mock.patch.dict(docdata.config.DEFAULTS, {"retention_days": 30}):
            self.assertIn("| Mac に残す本文の保存日数 | 30日 |", sync_docs.render(self.readme))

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
        self.assertIn("<td>7日</td>", html)

    def test_初期値を変えると_仕様書に現れる(self):
        code, err, html = self.build("config.DEFAULTS['retention_days'] = 30")
        self.assertEqual(code, 0, err)
        self.assertIn("<td>30日</td>", html)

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


if __name__ == "__main__":
    unittest.main()
