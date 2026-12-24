"""scripts/ に置いた、開発用の小さなスクリプトのテスト。"""
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "scripts")
sys.path.insert(0, SCRIPTS)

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


if __name__ == "__main__":
    unittest.main()
