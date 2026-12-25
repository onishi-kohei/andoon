#!/usr/bin/env python3
"""PR の説明の「画面の変更（before / after）」に、CI が撮った画面の画像を入れる。

    python3 scripts/pr_screens.py --repo OWNER/REPO --number PRの番号 --after この PR の CI が撮った画像のコミット

gh で PR の説明を取り、目印の間だけを書き換えて、書き戻す。
CI の「PR の説明に画面の before / after を入れる」ジョブ（.github/workflows/ci.yml）が使う。
GitHub とのやりとりもここに書くのは、シェルに書くとテストできず、失敗の扱いを誤ると説明を丸ごと失うため。

- before は main の画像（screens/main）、after はその PR の CI が撮った画像（screens/pr-番号）。
  ブランチはマージで消えたり進んだりするので、画像はコミットを指す URL で貼る。
- 書き換えるのは、説明のうち目印の2行に挟まれた部分だけ。目印がなければ、末尾に見出しと目印つきで足す。
- 終了コード: 0 = 書き換えた。3 = 書き換えたが、画面を変えた PR なのに撮れていない画面がある。
  2 = 書き換えていない（GitHub から読めない、読んだものが PR の形でない、目印が壊れている、など）。
  1 は使わない（Python が例外で落ちたときの番号。このときも説明は書き換えていない）。

    python3 scripts/pr_screens.py --repo OWNER/REPO --number PRの番号 --keep

マージのあとに、PR の画面（screens/pr-番号）を main の画面（screens/main）に積み、screens/pr-番号 を消す。
自動マージが使う。どう積むかは keep の説明。終了コード: 0 = 積んだ（か、積む画面がない）。2 = 積めなかった。

    python3 scripts/pr_screens.py --repo OWNER/REPO --clean

マージ済みの PR の、残っている screens/pr-番号 を片づける。main への push の CI が使う。何を消すかは clean の説明。
終了コード: 0 = 片づけた（か、片づけるものがない）。2 = 片づけられなかったものがある（そのブランチは残っている）。
"""
import argparse
import html
import json
import re
import subprocess
import sys
import time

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
LABELS = {
    "notices": "知らせ", "review": "確認待ち", "flows": "ワークフロー", "runs": "実行の記録", "settings": "設定",
    "editor-slack-places": "編集画面（Slack のきっかけ、場所を選ぶ）", "editor-slack-reply": "編集画面（返信の文面）",
    "editor-manual": "編集画面（「自分で始める」を選んだところ）",
    "manual-start": "ワークフロー（「実行」を開いて文章を入れたところ）",
    "manual-start-over": "ワークフロー（「実行」の文章が長すぎるとき）",
    "settings-secret-shown": "設定（トークンを1つ表示。見本用の値）",
    "settings-load-failed": "設定（読み込めなかったとき）",
}
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.png")
_REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
_SHA = re.compile(r"[0-9a-f]{40}")
_PR_BRANCH = re.compile(r"screens/pr-([1-9][0-9]*)")  # 消してよいブランチの名前。ほかの形は、どこから呼ばれても消さない

# どのブランチからも届かなくなっていた画像のコミット（PR 50・66・71・75 の説明が指している）。clean が screens/main の履歴に積み直す。
# screens/main を付け替えていたころの名残りで、一度積めば何もしなくなる。積めたことを確かめたら、この一覧は空にしてよい
RESCUE = (
    "8323d1e3a21ff11c0224b6b6332513020492910a",
    "1c55e2193cdd6d8867b78df749cbf11b4023117a",
    "e2b6558e83728a231079db526521911b2fee29ed",
    "9ec2a90165b48823a8ae74e1433cbca405c73e6d",
    "ba6a8eded7183416c14126ba8ad3a794037677a1",
)


class FillError(Exception):
    """説明を書き換えられない。本文を壊すより、何もしないで知らせる。"""


def _scan(body):
    """目印の行の位置と、最後まで閉じていないコードの囲み（なければ None）を返す。"""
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
    return starts, ends, fence


def find_markers(body):
    """目印の行の位置を (始まりの目印の一覧, 終わりの目印の一覧) で返す。それぞれ (行の頭, 次の行の頭)。

    目印は、それだけで1行になっているものに限る。文の途中やコードの書式の中のもの（目印の説明を書いた PR）は数えない。
    """
    return _scan(body)[:2]


def fill(body, block):
    """説明のうち、目印に挟まれた部分を block に置き換えて返す。目印の外は1文字も変えない。"""
    body = body or ""
    newline = "\r\n" if "\r\n" in body else "\n"
    block = newline.join(block.splitlines())
    starts, ends, fence = _scan(body)
    if not starts and not ends:
        if not body or body.endswith(newline * 2):
            gap = ""
        elif body.endswith(newline):
            gap = newline
        else:
            gap = newline * 2
        if fence:
            # 閉じていないコードの囲みは、説明の終わりまで続く。そのまま足すと、足した項目がコードとして表示され、
            # 目印も次から見つからず、CI のたびに足し続けてしまう。足す分の頭で囲みを閉じる（元の本文は変えない）
            gap = ("" if body.endswith(newline) else newline) + fence + newline * 2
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


def check_outside(old, new):
    """書き戻す前の歯止め。目印の外が元の説明と1文字でも違う本文なら、止める。

    fill とは別の作りで確かめる。読み違い（エラーの応答を説明と思い込む、など）や fill の誤りで、説明を失わないため。
    """
    old = old or ""
    starts, ends = find_markers(old)
    if len(starts) == 1 and len(ends) == 1 and starts[0][1] <= ends[0][0]:
        head, tail = old[:starts[0][1]], old[ends[0][0]:]
    else:
        head, tail = old, ""
    kept = len(new) >= len(head) + len(tail) and new.startswith(head) and new.endswith(tail)
    if kept and not tail:
        # 末尾に足したとき: 足した分に、見出しと、1組の目印がある（次の実行で、同じ場所を置き換えられる）
        starts, ends = find_markers(new)
        kept = len(starts) == 1 and len(ends) == 1 and len(head) <= starts[0][0] < ends[0][0] and HEADING in new[len(head):]
    if not kept:
        raise FillError("書き換えたあとの説明が、目印の外で元の説明と違っています。説明を失わないよう、書き戻しません")


def _images(tree):
    """git/trees の応答から、直下の画像を {名前（.png なし）: 中身のハッシュ} で返す。"""
    found = {}
    for entry in (tree or {}).get("tree", []):
        path = entry.get("path", "")
        # 名前はそのまま HTML と URL に入れるので、決まった文字だけのものに限る
        if entry.get("type") == "blob" and _NAME.fullmatch(path):
            found[path[:-len(".png")]] = entry.get("sha")
    return found


def _logs(tree):
    """撮ろうとした画面の名前。scripts/screens.sh は、画面ごとに起動の記録（名前.log）を残し、撮れたときだけ画像を置く。"""
    return {entry.get("path", "")[:-len(".log")] for entry in (tree or {}).get("tree", [])
            if entry.get("type") == "blob" and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*\.log", entry.get("path", ""))}


def _order(name):
    known = list(LABELS)
    return (known.index(name) if name in known else len(known), name)


def build_block(repo, before_sha, before_tree, after_sha, after_tree, changed):
    """目印の間に入れる文章を作る。(文章, 約束を守れたか) を返す。

    約束: 画面を変えた PR では、撮ろうとした画面の after の画像がすべてある。
    main にはあるのに、この PR では起動の記録も画像もない画面は、撮るのをやめた画面（「なくなった画面」）として通す。
    起動の記録はあるのに画像がない画面は、撮れなかった画面で、約束を守れていない。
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

    failed = sorted((n for n in _logs(after_tree) if n not in after), key=_order)
    same = sorted((n for n in after if n in before and after[n] == before[n] and after[n]), key=_order)
    shown = sorted((n for n in set(before) | set(after) | set(failed) if n not in same), key=_order)
    lines = [kind, ""]
    if before:
        lines.append("before は main の画像（%s）、after はこの PR の CI が撮った画像（%s）です。" % (commit(before_sha), commit(after_sha)))
    else:
        lines.append("main の画像がまだないので、before はありません。after はこの PR の CI が撮った画像（%s）です。" % commit(after_sha))
    lines.append("見本データの時刻が撮るたびに変わるため、いまは見た目を変えていない画面も並びます。")
    if failed:
        lines.append("**撮れなかった画面があります: %s。** CI の「Mac でのビルドと動作」の結果を見てください。%s" % (
            "、".join(LABELS.get(n, n) for n in failed), "画面を変えた PR なので、撮れるまでこのジョブは失敗にします。" if ui else ""))
    if same:
        lines.append("画像がまったく変わっていない画面（並べていません）: " + "、".join(LABELS.get(n, n) for n in same))
    if shown:
        note = "" if ui else "。画面を変えていないので、折りたたんであります"
        lines += ["", "<details open>" if ui else "<details>", "<summary>画面 %d 枚の before / after%s</summary>" % (len(shown), note), "", "<table>",
                  "<tr><th>画面</th><th>before（main）</th><th>after（この PR）</th></tr>"]
        for name in shown:
            label = "%s<br><code>%s</code>" % (html.escape(LABELS[name]), name) if name in LABELS else "<code>%s</code>" % name
            left = image(before_sha, name, "before") if name in before else "（なし。この PR で足した新しい画面）"
            if name in after:
                right = image(after_sha, name, "after")
            elif name in failed:
                right = "（撮れませんでした）"
            else:
                right = "（なし。この PR でなくなった画面。撮るのをやめた）"
            lines.append("<tr><td>%s</td><td>%s</td><td>%s</td></tr>" % (label, left, right))
        lines += ["</table>", "", "</details>"]
    text = "\n".join(lines)
    _check(text)
    return text, not (ui and failed)


def _check(text):
    # 自動マージは説明の「閉じる言葉 #番号」の Issue を閉じる。ここで作った文章がそれを増やさないことを、出す前に確かめる
    if closing_issues(text) or find_markers(text) != ([], []):
        raise FillError("作った文章に、Issue を閉じる言葉か目印が入っています")


def _gh(args, stdin=None):
    """gh を呼び、(終了コード, 標準出力, 標準エラー) を返す。"""
    done = subprocess.run(["gh"] + args, input=None if stdin is None else stdin.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return done.returncode, done.stdout.decode("utf-8", errors="replace"), done.stderr.decode("utf-8", errors="replace")


def _read(gh, what, args, missing_ok=False):
    """GitHub から JSON を読む。読めなければ止める。missing_ok なら、404（ない）のときだけ None を返す。

    gh api は、HTTP のエラーでもエラーの JSON を標準出力に出す。終了コードを見ずに中身を使わない。
    """
    code, out, err = gh(args)
    if code != 0:
        if missing_ok and "(HTTP 404)" in err:
            return None
        raise FillError("%sを GitHub から読めませんでした（やり直せば直ることがあります）: %s" % (what, err.strip() or out.strip()[:200]))
    try:
        return json.loads(out)
    except ValueError:
        raise FillError("%sの応答が JSON ではありません: %s" % (what, out.strip()[:200]))


def _tree_of(gh, what, repo, sha):
    tree = _read(gh, what, ["api", "repos/%s/git/trees/%s" % (repo, sha)])
    if not isinstance(tree, dict) or not isinstance(tree.get("tree"), list):
        raise FillError("%sの応答が、ファイルの一覧の形ではありません" % what)
    return tree


def run(repo, number, after, gh=_gh):
    """PR の説明を取り、目印の間を書き換えて、書き戻す。終了コードを返す。"""
    try:
        if not _REPO.fullmatch(repo):
            raise FillError("--repo は OWNER/REPO の形で渡してください")
        if after and not _SHA.fullmatch(after):
            raise FillError("画像の場所は、ブランチ名ではなくコミット（40桁）で渡してください: %s" % after)
        pr = _read(gh, "PR ", ["api", "repos/%s/pulls/%d" % (repo, number)])
        if not isinstance(pr, dict) or pr.get("number") != number or "body" not in pr or not (pr["body"] is None or isinstance(pr["body"], str)):
            raise FillError("取得したものが PR %d の形ではありません（number と body がそろっていない）" % number)
        before = _branch(gh, repo, "screens/main")
        before_tree = _tree_of(gh, "main の画像の一覧", repo, before) if before else {}
        after_tree = _tree_of(gh, "この PR の画像の一覧", repo, after) if after else {}
        code, out, err = gh(["api", "--paginate", "repos/%s/pulls/%d/files" % (repo, number), "--jq", ".[] | .filename, (.previous_filename // empty)"])
        if code != 0:
            raise FillError("PR が変えたファイルの一覧を読めませんでした: %s" % err.strip())
        changed = [line.strip() for line in out.splitlines() if line.strip()]
        block, kept = build_block(repo, before, before_tree, after, after_tree, changed)
        body = fill(pr["body"], block)
        check_outside(pr["body"], body)
        if body != (pr["body"] or ""):
            code, out, err = gh(["api", "-X", "PATCH", "repos/%s/pulls/%d" % (repo, number), "--input", "-", "--silent"],
                                json.dumps({"body": body}, ensure_ascii=False))
            if code != 0:
                raise FillError("説明を書き戻せませんでした: %s" % (err.strip() or out.strip()[:200]))
            print("説明の「画面の変更」を書き換えました", file=sys.stderr)
        else:
            print("説明は、すでに同じ中身です", file=sys.stderr)
    except FillError as error:
        print("書き換えませんでした: %s" % error, file=sys.stderr)
        return 2
    if not kept:
        print("画面のファイルを変えた PR なのに、撮れていない画面があります。説明にはそう書きました", file=sys.stderr)
        return 3
    return 0


def _branch(gh, repo, name):
    """ブランチの先頭のコミット。ブランチがなければ空。"""
    ref = _read(gh, name, ["api", "repos/%s/git/ref/heads/%s" % (repo, name)], missing_ok=True)
    if ref is None:
        return ""
    sha = ref.get("object", {}).get("sha", "") if isinstance(ref, dict) and isinstance(ref.get("object"), dict) else ""
    if not isinstance(sha, str) or not _SHA.fullmatch(sha):
        raise FillError("%s のコミットを読み取れませんでした" % name)
    return sha


def _write(gh, what, method, path, data):
    code, out, err = gh(["api", "-X", method, path, "--input", "-"], json.dumps(data, ensure_ascii=False))
    if code != 0:
        raise FillError("%sに失敗しました: %s" % (what, err.strip() or out.strip()[:200]))
    try:
        return json.loads(out)
    except ValueError:
        raise FillError("%sの応答が JSON ではありません: %s" % (what, out.strip()[:200]))


def _delete_branch(gh, repo, name):
    """screens/pr-番号 のブランチを消す。ほかの名前は消さない。"""
    if not _PR_BRANCH.fullmatch(name):
        raise FillError("画面のブランチ（screens/pr-番号）ではないので、消しません: %r" % name)
    code, _, err = gh(["api", "-X", "DELETE", "repos/%s/git/refs/heads/%s" % (repo, name), "--silent"])
    if code != 0:
        raise FillError("%s を消せませんでした: %s" % (name, err.strip()))


def _commit(gh, repo, sha):
    """コミットの (画像かコードの一覧, 親の一覧, 説明)。"""
    got = _read(gh, "コミット %s " % sha[:7], ["api", "repos/%s/git/commits/%s" % (repo, sha)])
    try:
        tree, parents, message = got["tree"]["sha"], [x["sha"] for x in got["parents"]], got["message"]
        if all(_SHA.fullmatch(x) for x in [tree] + parents) and isinstance(message, str):
            return tree, parents, message
    except (KeyError, TypeError):
        pass
    raise FillError("コミット %s の中身を読み取れませんでした" % sha[:7])


def _why_not_latest(gh, repo, number, shot):
    """PR の画像 shot が、マージしたあとの main の画面といえなければ、その理由を返す。いえるなら空。

    いえるのは、次の両方のとき。どちらも、GitHub にあるコミットの親子で確かめる（時刻では決めない）。
    - 撮ったコードが、マージ直前の main を含む。含まなければ、先に入った PR の画面が古い見た目に写っている。
      撮ったコードは、Mac のジョブが画像のコミットの説明に書いている（ci.yml の「画面: コミット」）。
    - マージのあと、main がまだ進んでいない。進んでいれば、screens/main にもっと新しい画像があるかもしれない
      （自動マージの実行をあとからやり直すと、古いコードで撮り直した画像がまた置かれる）。
    """
    pr = _read(gh, "PR %d " % number, ["api", "repos/%s/pulls/%d" % (repo, number)])
    merge = pr.get("merge_commit_sha") if isinstance(pr, dict) and pr.get("number") == number and pr.get("merged") is True else None
    if not isinstance(merge, str) or not _SHA.fullmatch(merge):
        raise FillError("PR %d のマージのコミットを読み取れませんでした" % number)
    parents = _commit(gh, repo, merge)[1]
    if not parents:
        raise FillError("PR %d のマージのコミットに、親がありません" % number)
    head = _branch(gh, repo, "main")
    if head == parents[0]:  # マージの直後は、GitHub がまだ前の main を返すことがある
        raise FillError("main が、まだ PR %d のマージの前のままに見えます" % number)
    if head != merge:
        return "マージのあとで、main がさらに進んでいます"
    found = re.fullmatch(r"画面: ([0-9a-f]{40})\s*", _commit(gh, repo, shot)[2])
    if not found:
        return "どのコードで撮ったかが、画像のコミットに書かれていません"
    if not _reached(gh, repo, parents[0], found.group(1), "マージ直前の main（%s）が、撮ったコードに入っているか"):
        return "撮ったコード（%s）が、マージ直前の main（%s）を含みません" % (found.group(1)[:7], parents[0][:7])
    return ""


def _stack(repo, number, gh):
    git = "repos/%s/git" % repo
    name = "screens/pr-%d" % number
    new = _branch(gh, repo, name)
    if not new:
        print("%s はないので、何もしません" % name, file=sys.stderr)
        return
    old = _branch(gh, repo, "screens/main")
    if not old:
        _write(gh, "screens/main を作るの", "POST", git + "/refs", {"ref": "refs/heads/screens/main", "sha": new})
    else:
        message = "画面: %s のマージ" % name
        reason = _why_not_latest(gh, repo, number, new)
        if reason:
            print("%s の画像では、screens/main の画像を進めません（履歴にだけ積みます）: %s" % (name, reason), file=sys.stderr)
            message += "（画像は進めない）"
            tree = _commit(gh, repo, old)[0]
        else:
            files = {}
            for sha in (old, new):  # 同じ名前は、あとから入れる PR の画像が勝つ
                for entry in _tree_of(gh, "画像の一覧", repo, sha)["tree"]:
                    files[entry["path"]] = {k: entry[k] for k in ("path", "mode", "type", "sha")}
            tree = _write(gh, "画像の一覧を作るの", "POST", git + "/trees", {"tree": [files[k] for k in sorted(files)]})["sha"]
        commit = _write(gh, "コミットを作るの", "POST", git + "/commits", {"message": message, "tree": tree, "parents": [old, new]})
        _write(gh, "screens/main を進めるの", "PATCH", git + "/refs/heads/screens/main", {"sha": commit["sha"], "force": False})
    try:
        _delete_branch(gh, repo, name)
    except FillError as error:  # 残っていても害はない（画像は screens/main からも届く）。次の片づけ（clean）が消す
        print(error, file=sys.stderr)


def keep(repo, number, gh=_gh, wait=time.sleep):
    """PR の画面を screens/main に積む。終了コードを返す。

    - 前の main の画面と PR の画面の、両方を親にしたコミットにする。説明に貼った画像はコミットを指しているので、
      付け替えると前の画面（before）がどのブランチからも届かなくなり、いずれ消えうる。
    - 画像を進めるのは、PR の画像がマージしたあとの main の画面といえるときだけ（_why_not_latest）。いえないときと、
      決める材料がないときは、前の main の画像のまま、履歴にだけ積む。1つ古いままになっても、次に進んだときに追いつくが、
      古い見た目に戻すと、変えていない画面まで、ほかの PR の説明で変わったように見えるため。
      GitHub から読めないときは、積まずにやり直す。最後まで読めなければ、PR の画面のブランチを残して知らせる。
    - PR の画像にない画面は、前の main から引き継ぐ。撮れなかった画面を消さないため。
      本当になくした画面も、ここでは見分けられず残る。main への push の CI は、撮った画面だけを置く（引き継がない）ので、そこで消える。
    """
    for left in (2, 1, 0):  # ほかの PR のマージと重なると、進めるのを断られる。取り直してやり直す
        try:
            if not _REPO.fullmatch(repo):
                raise FillError("--repo は OWNER/REPO の形で渡してください")
            _stack(repo, number, gh)
            return 0
        except FillError as error:
            print("積めませんでした: %s" % error, file=sys.stderr)
            if left:
                wait(3)
    return 2


def _reached(gh, repo, sha, tip, what="%s が screens/main に積んであるか"):
    """コミット tip の履歴に、sha が入っているか。what は、読めなかったときの文に使う、確かめていることの言い方。"""
    what = what % sha[:7]
    found = _read(gh, what, ["api", "repos/%s/compare/%s...%s" % (repo, sha, tip)], missing_ok=True)
    if found is None:  # 履歴がつながっていないと 404 になる
        return False
    status = found.get("status") if isinstance(found, dict) else None
    if status not in ("ahead", "identical", "behind", "diverged"):
        raise FillError("%sを、応答から読み取れませんでした" % what)
    return status in ("ahead", "identical")


def _is_merged(gh, repo, number):
    pr = _read(gh, "PR %d " % number, ["api", "repos/%s/pulls/%d" % (repo, number)])
    if not isinstance(pr, dict) or pr.get("number") != number or not isinstance(pr.get("merged"), bool) or pr.get("state") not in ("open", "closed"):
        raise FillError("PR %d がマージ済みかどうかを、応答から読み取れませんでした" % number)
    if pr["merged"] and pr["state"] != "closed":
        raise FillError("PR %d の応答がおかしいので、触れません（開いているのにマージ済み）" % number)
    return pr["merged"]


def _clean(repo, gh, rescue):
    git = "repos/%s/git" % repo
    code, out, err = gh(["api", "--paginate", git + "/matching-refs/heads/screens/pr-?per_page=100", "--jq", ".[] | [.ref, .object.sha] | @tsv"])
    if code != 0:
        raise FillError("画面のブランチの一覧を読めませんでした: %s" % err.strip())
    problems, targets = [], []
    for line in out.splitlines():
        ref, _, sha = line.partition("\t")
        name = ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ""
        found = _PR_BRANCH.fullmatch(name)
        if not found or not _SHA.fullmatch(sha):
            continue
        try:
            if _is_merged(gh, repo, int(found.group(1))):
                targets.append((name, sha))
        except FillError as error:  # 1つ読めなくても、ほかは片づける
            problems.append(str(error))
    main = _branch(gh, repo, "screens/main")
    if not main:
        raise FillError("screens/main がないので、積む先がありません")
    add = [sha for _, sha in targets if not _reached(gh, repo, sha, main)]
    for sha in rescue:
        if not _reached(gh, repo, sha, main):
            if _read(gh, "コミット %s " % sha[:7], ["api", "%s/commits/%s" % (git, sha)], missing_ok=True) is None:
                print("%s は GitHub にもう残っていないので、積めません" % sha[:7], file=sys.stderr)
            else:
                add.append(sha)
    if add:
        commit = _read(gh, "screens/main のコミット", ["api", "%s/commits/%s" % (git, main)])
        tree = commit.get("tree", {}).get("sha", "") if isinstance(commit, dict) and isinstance(commit.get("tree"), dict) else ""
        if not isinstance(tree, str) or not _SHA.fullmatch(tree):
            raise FillError("screens/main の画像の一覧を読み取れませんでした")
        # 画像の一覧（tree）は前の main のまま。親に足すだけなので、main の画面は変わらない
        new = _write(gh, "コミットを作るの", "POST", git + "/commits",
                     {"message": "画面: マージ済みの PR の画像を履歴に残す", "tree": tree, "parents": [main] + list(dict.fromkeys(add))})
        _write(gh, "screens/main を進めるの", "PATCH", git + "/refs/heads/screens/main", {"sha": new["sha"], "force": False})
        print("%d 個のコミットを screens/main の履歴に積みました" % len(set(add)), file=sys.stderr)
    for name, sha in targets:
        # 消す直前に、GitHub のいまの状態で確かめ直す。「積んだつもり」では消さない
        if _branch(gh, repo, name) != sha:
            problems.append("%s は、調べているあいだに変わったので、消しません" % name)
        elif not _reached(gh, repo, sha, _branch(gh, repo, "screens/main")):
            problems.append("%s の画像に screens/main から届かないので、消しません" % name)
        else:
            _delete_branch(gh, repo, name)
            print("%s を消しました" % name, file=sys.stderr)
    if problems:
        raise FillError("。".join(problems))


def clean(repo, gh=_gh, wait=time.sleep, rescue=RESCUE):
    """マージ済みの PR の画面のブランチを片づける。終了コードを返す。

    - 消すのは、名前が screens/pr-番号 の形で、その PR がマージ済みで、画像のコミットに screens/main から届くものだけ。
      どれかを確かめられなければ消さない（次の main への push で、また試す）。
    - 消す前に、画像のコミットを screens/main の履歴に積む。説明に貼った画像を、マージのあとも見られるようにするため。
    - 開いている PR の分には触れない。マージせずに閉じた PR の分も残す（開き直せるし、説明が画像を指しているため）。
    """
    for left in (2, 1, 0):
        try:
            if not _REPO.fullmatch(repo):
                raise FillError("--repo は OWNER/REPO の形で渡してください")
            _clean(repo, gh, rescue)
            return 0
        except FillError as error:
            print("片づけられませんでした: %s" % error, file=sys.stderr)
            if left:
                wait(3)
    return 2


def main(argv):
    parser = argparse.ArgumentParser(description="PR の説明に、画面の before / after の画像を入れる")
    parser.add_argument("--repo", required=True, help="OWNER/REPO")
    parser.add_argument("--number", default="", help="PR の番号（--clean では要らない）")
    parser.add_argument("--after", default="", help="この PR の CI が撮った画像のコミット。撮れていなければ空")
    parser.add_argument("--keep", action="store_true", help="説明は書き換えず、マージした PR の画面を screens/main に積む")
    parser.add_argument("--clean", action="store_true", help="説明は書き換えず、マージ済みの PR の screens/pr-番号 を片づける")
    args = parser.parse_args(argv)
    if args.clean:
        return clean(args.repo)
    if not re.fullmatch(r"[1-9][0-9]*", args.number):
        print("書き換えませんでした: --number は PR の番号（数字）で渡してください", file=sys.stderr)
        return 2
    if args.keep:
        return keep(args.repo, int(args.number))
    return run(args.repo, int(args.number), args.after)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
