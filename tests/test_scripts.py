"""scripts/ に置いた、開発用の小さなスクリプトのテスト。"""
import contextlib
import importlib.util
import io
import os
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

    def test_インラインコードの中の言葉は拾わない(self):
        # PR #15 で起きた形: 説明の例として書いた言葉で、関係のない Issue が閉じた
        body = "Closes #14\n\n## 確かめられなかったこと\n- `Closes #6, #7` のような書き方は、1つめだけを拾う。"
        self.assertEqual(closing_issues(body), [14])

    def test_バッククォートを重ねたインラインコードや_行をまたぐものの中も拾わない(self):
        self.assertEqual(closing_issues("例: `` ` の入った Fixes #6 の例`` です。"), [])
        self.assertEqual(closing_issues("例: `resolves\n#6 closes #7\nという形` です。"), [])

    def test_コードブロックの中の言葉は拾わない(self):
        for fence in ["```", "~~~", "````", "```text"]:
            with self.subTest(fence=fence):
                close = fence.rstrip("tex")
                body = "Closes #14\n\n%s\nCloses #6\nfixes #7\n%s\n" % (fence, close)
                self.assertEqual(closing_issues(body), [14])

    def test_コードブロックは_字下げや空行や別の記号の行があっても_閉じる行まで続く(self):
        body = "  ```\nCloses #6\n\n~~~\nFixes #7 `\n  ```\nResolves #8\n"
        self.assertEqual(closing_issues(body), [8])

    def test_コードブロックは_開く行より短い記号の行では閉じない(self):
        self.assertEqual(closing_issues("````\n```\nCloses #6\n```\nFixes #7\n````\nResolves #8\n"), [8])

    def test_コードブロックは_記号のあとに文字が続く行では閉じない(self):
        self.assertEqual(closing_issues("```\nCloses #6\n```text\nFixes #7\n```\nResolves #8\n"), [8])

    def test_1行に収まる_3つ重ねのバッククォートは_インラインコードとして扱う(self):
        # コードブロックの始まりと取り違えると、そのあとの地の文の言葉まで拾わなくなる
        self.assertEqual(closing_issues("```Closes #6``` は例。\n\nFixes #7\n"), [7])

    def test_閉じていないコードブロックは_本文の終わりまで拾わない(self):
        self.assertEqual(closing_issues("Closes #14\n\n```\nCloses #6\n"), [14])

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
