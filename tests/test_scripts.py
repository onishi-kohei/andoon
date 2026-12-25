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

    def test_自動マージは_PythonとMacのジョブの成功を待つ(self):
        auto = self.job("automerge")
        self.assertIn("    needs: [python, mac]", auto.split("\n"))
        # always() や !cancelled() を足すと、飛ばした・落ちたジョブのあとでも動いてしまう
        self.assertNotIn("always()", auto)
        self.assertNotIn("cancelled()", auto)
        self.assertNotIn("continue-on-error", self.job("mac"))
        self.assertNotIn("continue-on-error", self.job("python"))

    def test_自動マージは_holdと下書きとフォークと持ち主以外のPRでは動かない(self):
        # Dependabot の PR（CI の道具を差し替える）も、作者が持ち主でないので対象にならない
        self.assertEqual(
            self.condition("automerge"),
            "github.event_name == 'pull_request' && !github.event.pull_request.draft && "
            "github.event.pull_request.head.repo.full_name == github.repository && "
            "github.event.pull_request.user.login == github.repository_owner && "
            "!contains(github.event.pull_request.labels.*.name, 'hold')")

    def test_画面を置くステップは_フォークとDependabotのPRでは動かない(self):
        # フォークと Dependabot の実行のトークンは読み取りだけになりうるので、push すると CI が赤になる。main への push では動かす
        step = [x.strip() for x in self.step("mac", "画面を screens/ ブランチにも置く（git だけで見られるようにする）").split("\n")]
        self.assertIn(
            "if: always() && (github.event_name == 'push' || "
            "(github.event.pull_request.head.repo.full_name == github.repository && "
            "github.actor != 'dependabot[bot]'))", step)

    def test_チェックのジョブは_取り出しのあとにトークンを残さない(self):
        # PR のコード（テスト、ビルド）を動かすジョブでは、.git/config にトークンを置かない
        for job in ["python", "mac"]:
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
        # hold を外す（unlabeled）と実行が始まり、そこで Mac のジョブが動いてからマージされる
        types = next(x for x in self.text.split("\n") if x.strip().startswith("types:"))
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
