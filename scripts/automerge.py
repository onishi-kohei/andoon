#!/usr/bin/env python3
"""自動マージの、「マージする」と「PR が閉じると書いた Issue を閉じる」。CI（.github/workflows/ci.yml の automerge）が使う。

    python3 scripts/automerge.py --repo OWNER/REPO --number PRの番号 --merge マージしてよいコミット

CI が確かめたコミットのままなら、PR をマージする。標準出力の行を $GITHUB_OUTPUT に足して、次の手順に渡す。
- merged=true: この実行がマージした。
- merged=false: 始めたときには、もうマージ済みだった（ジョブのやり直し、マージ済みの PR へのラベル操作）。何もしていない。
終了コード: 0 = 上のどちらか。1 = マージできなかった（標準出力には何も出さない）。

    python3 scripts/automerge.py --repo OWNER/REPO --number PRの番号 --close --merged 上の merged の値

GITHUB_TOKEN でのマージでは、GitHub は本文の「Closes #番号」の Issue を閉じないので、代わりに閉じる。
この実行がマージしたとき（true）だけ閉じる。やり直しで動いたときに、本人が開き直した Issue をまた閉じないため。
終了コード: 0 = 閉じた（か、閉じるものがない）。1 = 閉じられなかったものがある。

知らせ（::error:: など）は標準エラーに出す。GitHub は、どちらの出力の行も同じように読む。
"""
import argparse
import json
import re
import sys
import time

from closing_issues import closing_issues
from pr_screens import _gh

READS = 4  # 一時的な失敗で、マージ済みなのに Issue が開いたまま残ることがないよう、読み書きはこの回数まで試す


class ApiError(Exception):
    """GitHub から読めない、書けない。missing は、相手がない（404、消された 410）とき。"""

    def __init__(self, message, missing=False):
        super().__init__(message)
        self.missing = missing


def _say(kind, text):
    # 知らせは1行で書く決まりなので、gh の表示に入っている改行はつぶす
    print("%s%s" % ("::%s::" % kind if kind else "", " ".join(text.split())), file=sys.stderr, flush=True)


def _call(gh, args):
    code, out, err = gh(args)
    if code != 0:
        error = err.strip() or out.strip()[:200] or "終了コード %d" % code
        raise ApiError(error, missing=bool(re.search(r"\(HTTP (404|410)\)", error)))
    return out


def _read(gh, path, number, wait):
    """PR か Issue を1つ読む。一時的な失敗はやり直し、だめなら ApiError。"""
    for left in reversed(range(READS)):
        try:
            try:
                got = json.loads(_call(gh, ["api", path]))
            except ValueError:
                raise ApiError("応答が JSON ではありません")
            if not isinstance(got, dict) or got.get("number") != number:
                raise ApiError("応答が、%d 番のものではありません" % number)
            return got
        except ApiError as error:
            if error.missing or not left:
                raise
            _say("", "#%d を読めなかったので、やり直します: %s" % (number, error))
            wait(5)


def _pull(gh, repo, number, wait):
    pr = _read(gh, "repos/%s/pulls/%d" % (repo, number), number, wait)
    if not isinstance(pr.get("merged"), bool) or "body" not in pr:
        raise ApiError("応答から、マージ済みかどうかと本文を読み取れません")
    return pr


def merge(repo, number, head, gh=_gh, wait=time.sleep):
    """PR をマージする。終了コードを返す。"""
    try:
        # 先に見ておかないと、gh pr merge はマージ済みの PR でも成功するので、だれがマージしたのか分からなくなる。
        # 読めなければマージしない。まだ何もしていないので、ジョブをやり直せばよい
        merged = _pull(gh, repo, number, wait)["merged"]
    except ApiError as error:
        _say("error", "#%d がマージ済みかどうかを読めないので、マージしません。このジョブをやり直してください: %s" % (number, error))
        return 1
    if merged:
        _say("", "#%d は、もうマージ済みです。何もしません" % number)
        print("merged=false")
        return 0
    # ドキュメントの直しを push した直後は、GitHub がマージできるかを計算し直しているので、少し待ってやり直す
    # （PR 40 では、1回目が「Base branch was modified」で失敗し、やり直しで通った）
    for left in reversed(range(6)):
        try:
            _call(gh, ["pr", "merge", "--squash", "--delete-branch", "--match-head-commit", head, "https://github.com/%s/pull/%d" % (repo, number)])
            merged = True
        except ApiError as error:
            _say("", "マージの呼び出しが失敗しました: %s" % error)
            # リポジトリの設定で GitHub が先にブランチを消していても、gh はそれを成功として扱う（422 と 404）。
            # ほかの理由でブランチの片づけだけが失敗したときや、応答だけが届かなかったときも、マージ済みなら先へ進む
            try:
                merged = _pull(gh, repo, number, wait)["merged"]
            except ApiError as unknown:
                _say("", "マージ済みかどうかを読めませんでした: %s" % unknown)
        if merged:
            _say("", "#%d をマージしました" % number)
            print("merged=true")
            return 0
        if left:
            wait(10)
    _say("error", "#%d をマージできませんでした" % number)
    return 1


def _close_one(repo, number, issue, gh, wait):
    """Issue を1つ閉じる。閉じてから、コメントを書く（先に書くと、閉じられなかったときに誤ったコメントが残る）。"""
    path = "repos/%s/issues/%d" % (repo, issue)
    for left in reversed(range(READS)):
        try:
            got = _read(gh, path, issue, wait)
        except ApiError as error:
            if error.missing:
                _say("", "#%d は存在しないので、何もしません" % issue)
                return
            raise
        if "pull_request" in got:
            _say("", "#%d は Issue ではなく PR なので、何もしません" % issue)
            return
        if got.get("state") == "closed":
            if left == READS - 1:
                _say("", "#%d はすでに閉じています" % issue)
                return
            break  # 前の回の閉じる操作は、失敗と返ったが、届いていた
        if got.get("state") != "open":
            raise ApiError("応答から、開いているかどうかを読み取れません")
        try:
            _call(gh, ["api", "-X", "PATCH", path, "-f", "state=closed", "-f", "state_reason=completed", "--silent"])
            break
        except ApiError as error:
            if not left:
                raise
            _say("", "#%d を閉じられなかったので、やり直します: %s" % (issue, error))
            wait(5)
    _say("", "#%d を閉じました" % issue)
    try:
        # やり直さない。失敗と返っても届いていることがあり、同じコメントが並ぶ
        _call(gh, ["api", "-X", "POST", path + "/comments", "-f", "body=#%d のマージで閉じました" % number, "--silent"])
    except ApiError as error:
        _say("warning", "#%d は閉じましたが、コメントを書けませんでした: %s" % (issue, error))


def close(repo, number, merged, gh=_gh, wait=time.sleep):
    """PR の本文に挙がった Issue を閉じる。終了コードを返す。"""
    by_hand = "#%d の本文に挙げた Issue が開いたままなら、手で閉じてください（ジョブをやり直しても閉じません）" % number
    if merged == "false":
        _say("warning", "この実行がマージしたのではないので、Issue には触れません。" + by_hand)
        return 0
    if merged != "true":
        _say("error", "この実行がマージしたかどうかが、前の手順から届いていません（%r）。Issue は閉じません。%s" % (merged, by_hand))
        return 1
    try:
        for left in reversed(range(READS)):
            pr = _pull(gh, repo, number, wait)
            if pr["merged"]:
                break
            if not left:
                raise ApiError("マージ済みになっていません")
            wait(5)
    except ApiError as error:
        _say("error", "#%d がマージ済みであることを確かめられないので、Issue は閉じません: %s。%s" % (number, error, by_hand))
        return 1
    failed = 0
    for issue in closing_issues(pr["body"]):
        try:
            _close_one(repo, number, issue, gh, wait)
        except ApiError as error:  # 1つ失敗しても、ほかは閉じる
            _say("error", "#%d を閉じられませんでした。手で閉じてください（ジョブをやり直しても閉じません）: %s" % (issue, error))
            failed = 1
    return failed


def main(argv):
    parser = argparse.ArgumentParser(description="自動マージの、マージと、Issue を閉じる手順")
    parser.add_argument("--repo", required=True, help="OWNER/REPO")
    parser.add_argument("--number", required=True, type=int, help="PR の番号")
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("--merge", metavar="SHA", help="PR の先頭がこのコミットのときだけ、マージする")
    what.add_argument("--close", action="store_true", help="PR の本文に挙がった Issue を閉じる")
    parser.add_argument("--merged", default="", help="--merge が出した merged の値")
    args = parser.parse_args(argv)
    if args.close:
        return close(args.repo, args.number, args.merged)
    if not re.fullmatch(r"[0-9a-f]{40}", args.merge):
        _say("error", "マージしてよいコミットを、40桁で渡してください（%r）" % args.merge)
        return 1
    return merge(args.repo, args.number, args.merge)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
