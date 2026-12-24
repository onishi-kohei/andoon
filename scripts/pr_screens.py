#!/usr/bin/env python3
"""PR の説明の「画面の変更（before / after）」に、CI が撮った画面の画像を入れる。

    gh api repos/OWNER/REPO/pulls/番号 | python3 scripts/pr_screens.py --repo OWNER/REPO \\
        --before コミット --before-tree before.json --after コミット --after-tree after.json --changed 変えたファイルの一覧.txt

標準入力に PR（API の応答の JSON）を受け取り、書き換えた説明を {"body": ...} の JSON で出す。
CI の「PR の説明に画面の before / after を入れる」ジョブ（.github/workflows/ci.yml）が使う。

- before は main の画像（screens/main）、after はその PR の CI が撮った画像（screens/pr-番号）。
  ブランチはマージで消えたり進んだりするので、画像はコミットを指す URL で貼る。
- 書き換えるのは、説明のうち目印の2行に挟まれた部分だけ。目印がなければ、末尾に見出しと目印つきで足す。
- 終了コード: 0 = 書き換えた説明を出した。1 = 出したが、画面を変えた PR なのに画像を撮れていない。
  2 = 目印が壊れているなどで書き換えられない（何も出さない）。
"""
import argparse
import html
import json
import re
import sys

from closing_issues import closing_issues

HEADING = "## 画面の変更（before / after）"
START = "<!-- 画面: ここから（この行から「ここまで」の行までは CI が書き換える。手で書かない） -->"
END = "<!-- 画面: ここまで -->"
# かっこの中の言い方をあとで変えても、前の言い方で書かれた PR を書き換えられるようにする
_START = re.compile(r"<!--\s*画面:\s*ここから(?:(?!-->).)*-->")
_END = re.compile(r"<!--\s*画面:\s*ここまで\s*-->")
_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")

LIMIT = 65536  # GitHub が受け付ける説明の長さ
UI_PATHS = ("macos/",)  # ここを変えた PR を「画面を変えた PR」とみなす
# アプリの画面の並び順と、画面での呼び名。ここにない画像は、名前の順でうしろに並べる
LABELS = {"notices": "知らせ", "review": "確認待ち", "flows": "ワークフロー", "runs": "実行の記録", "settings": "設定"}
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.png")
_REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
_SHA = re.compile(r"[0-9a-f]{40}")


class FillError(Exception):
    """説明を書き換えられない。本文を壊すより、何もしないで知らせる。"""


def find_markers(body):
    """目印の行の位置を (始まりの目印の一覧, 終わりの目印の一覧) で返す。それぞれ (行の頭, 次の行の頭)。

    目印は、それだけで1行になっているものに限る。文の途中やコードの書式の中のもの（目印の説明を書いた PR）は数えない。
    """
    starts, ends = [], []
    fence = None
    pos = 0
    for line in body.splitlines(keepends=True):
        here, pos = pos, pos + len(line)
        text = line.rstrip("\r\n")
        opened = _FENCE.match(text)
        if fence:
            if opened and opened.group(1)[0] == fence[0] and len(opened.group(1)) >= len(fence) and not text.strip().strip(fence[0]):
                fence = None
            continue
        if opened:
            fence = opened.group(1)
            continue
        if text.startswith("    ") or text.startswith("\t"):
            continue
        text = text.strip()
        if _START.fullmatch(text):
            starts.append((here, pos))
        elif _END.fullmatch(text):
            ends.append((here, pos))
    return starts, ends


def fill(body, block):
    """説明のうち、目印に挟まれた部分を block に置き換えて返す。目印の外は1文字も変えない。"""
    body = body or ""
    newline = "\r\n" if "\r\n" in body else "\n"
    block = newline.join(block.splitlines())
    starts, ends = find_markers(body)
    if not starts and not ends:
        if not body or body.endswith(newline * 2):
            gap = ""
        elif body.endswith(newline):
            gap = newline
        else:
            gap = newline * 2
        new = body + gap + newline.join([HEADING, "", START, block, END, ""])
    elif len(starts) == 1 and len(ends) == 1 and starts[0][1] <= ends[0][0]:
        new = body[:starts[0][1]] + block + newline + body[ends[0][0]:]
    else:
        raise FillError(
            "説明の中の目印（「画面: ここから」と「画面: ここまで」の行）が、1組になっていません"
            "（ここから %d 個、ここまで %d 個）。説明を直してから、このジョブをやり直してください" % (len(starts), len(ends)))
    if len(new) > LIMIT:
        raise FillError("画面の画像を入れると、説明が GitHub の上限（%d 文字）を超えます" % LIMIT)
    return new


def _images(tree):
    """git/trees の応答から、直下の画像を {名前（.png なし）: 中身のハッシュ} で返す。"""
    found = {}
    for entry in (tree or {}).get("tree", []):
        path = entry.get("path", "")
        # 名前はそのまま HTML と URL に入れるので、決まった文字だけのものに限る
        if entry.get("type") == "blob" and _NAME.fullmatch(path):
            found[path[:-len(".png")]] = entry.get("sha")
    return found


def _order(name):
    known = list(LABELS)
    return (known.index(name) if name in known else len(known), name)


def build_block(repo, before_sha, before_tree, after_sha, after_tree, changed):
    """目印の間に入れる文章を作る。(文章, 約束を守れたか) を返す。

    約束: 画面を変えた PR には、after の画像が必ずある。
    """
    before = _images(before_tree) if before_sha else {}
    after = _images(after_tree) if after_sha else {}
    ui = any(path.startswith(UI_PATHS) for path in changed)
    kind = "この PR は画面のファイル（`macos/`）を変えています。" if ui else "画面の変更なし（この PR は `macos/` を変えていません）。"

    def commit(sha):
        return '<a href="https://github.com/%s/tree/%s"><code>%s</code></a>' % (repo, sha, sha[:7])

    def image(sha, name, side):
        url = "https://github.com/%s/blob/%s/%s.png?raw=true" % (repo, sha, name)
        return '<img src="%s" width="400" alt="%s（%s）">' % (url, html.escape(LABELS.get(name, name)), side)

    if not after:
        lines = [kind, "", "この実行では、画面を撮れませんでした（after の画像がありません）。CI の「Mac でのビルドと動作」の結果を見てください。"]
        if ui:
            lines.append("画面を変えた PR なので、画像が入るまでこのジョブは失敗にします。")
        text = "\n".join(lines)
        _check(text)
        return text, not ui

    same = sorted((n for n in after if n in before and after[n] == before[n] and after[n]), key=_order)
    shown = sorted((n for n in set(before) | set(after) if n not in same), key=_order)
    lines = [kind, ""]
    if before:
        lines.append("before は main の画像（%s）、after はこの PR の CI が撮った画像（%s）です。" % (commit(before_sha), commit(after_sha)))
    else:
        lines.append("main の画像がまだないので、before はありません。after はこの PR の CI が撮った画像（%s）です。" % commit(after_sha))
    lines.append("見本データの時刻が撮るたびに変わるため、いまは見た目を変えていない画面も並びます。")
    if same:
        lines.append("画像がまったく変わっていない画面（並べていません）: " + "、".join(LABELS.get(n, n) for n in same))
    if shown:
        note = "" if ui else "。画面を変えていないので、折りたたんであります"
        lines += ["", "<details open>" if ui else "<details>", "<summary>画面 %d 枚の before / after%s</summary>" % (len(shown), note), "", "<table>",
                  "<tr><th>画面</th><th>before（main）</th><th>after（この PR）</th></tr>"]
        for name in shown:
            label = "%s<br><code>%s</code>" % (html.escape(LABELS[name]), name) if name in LABELS else "<code>%s</code>" % name
            left = image(before_sha, name, "before") if name in before else "（なし。この PR で足した新しい画面）"
            right = image(after_sha, name, "after") if name in after else "（なし。この PR でなくなった画面）"
            lines.append("<tr><td>%s</td><td>%s</td><td>%s</td></tr>" % (label, left, right))
        lines += ["</table>", "", "</details>"]
    text = "\n".join(lines)
    _check(text)
    return text, True


def _check(text):
    # 自動マージは説明の「閉じる言葉 #番号」の Issue を閉じる。ここで作った文章がそれを増やさないことを、出す前に確かめる
    if closing_issues(text) or find_markers(text) != ([], []):
        raise FillError("作った文章に、Issue を閉じる言葉か目印が入っています")


def _load(path):
    if not path:
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def main(argv):
    parser = argparse.ArgumentParser(description="PR の説明に、画面の before / after の画像を入れる")
    parser.add_argument("--repo", required=True, help="OWNER/REPO")
    parser.add_argument("--before", default="", help="screens/main のコミット。まだなければ空")
    parser.add_argument("--before-tree", default="", help="そのコミットの git/trees の応答（JSON）")
    parser.add_argument("--after", default="", help="この PR の CI が撮った画像のコミット。撮れていなければ空")
    parser.add_argument("--after-tree", default="", help="そのコミットの git/trees の応答（JSON）")
    parser.add_argument("--changed", required=True, help="PR が変えたファイルを、1行に1つ書いたファイル")
    args = parser.parse_args(argv)
    try:
        if not _REPO.fullmatch(args.repo):
            raise FillError("--repo は OWNER/REPO の形で渡してください")
        for sha in (args.before, args.after):
            if sha and not _SHA.fullmatch(sha):
                raise FillError("画像の場所は、ブランチ名ではなくコミット（40桁）で渡してください: %s" % sha)
        with open(args.changed, encoding="utf-8") as f:
            changed = [line.strip() for line in f if line.strip()]
        # ランナーの文字コードの設定に左右されないよう、UTF-8 と決めて読み書きする
        pr = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        block, kept = build_block(args.repo, args.before, _load(args.before_tree), args.after, _load(args.after_tree), changed)
        body = fill(pr.get("body"), block)
    except FillError as error:
        print("書き換えませんでした: %s" % error, file=sys.stderr)
        return 2
    sys.stdout.buffer.write(json.dumps({"body": body}, ensure_ascii=False).encode("utf-8"))
    if not kept:
        print("画面のファイルを変えた PR なのに、画面の画像がありません", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
