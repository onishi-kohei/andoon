#!/usr/bin/env python3
"""自動マージの、「レビューを確かめる」「マージする」「PR が閉じると書いた Issue を閉じる」。CI（.github/workflows/ci.yml）が使う。

    python3 scripts/automerge.py --repo OWNER/REPO --number PRの番号 --check CI が確かめた PR の先頭のコミット

自動マージしてよい状態かを、GitHub のいまの値で確かめる。終了コード: 0 = よい（か、もうマージ済み）。1 = だめ（理由を ::error:: に出す）。
- ラベル reviewed があり、hold がなく、下書きでない。
- リポジトリの持ち主が、そのコミットに対して「レビュー結果: 通す」と書いたレビュー（PR の review）があり、
  そのあとで、ほかの結果（「戻す」や、形の違う「レビュー結果」）を書いていない。
ラベルだけで決めないのは、ラベルがどのコミットに付いたものか分からないため。push のあとに外れ残ったラベルや、
レビューの間に積まれたコミットに付いたラベルで、見ていない変更が入ってしまう。review は、GitHub がコミットと一緒に記録する。

    python3 scripts/automerge.py --repo OWNER/REPO --number PRの番号 --unreview

いまの先頭のコミットを通したレビューがなければ、ラベル reviewed を外す。終了コード: 0 = 外した（か、外さなくてよい）。1 = できなかった。

    python3 scripts/automerge.py --repo OWNER/REPO --number PRの番号 --merge マージしてよいコミット --reviewed 上の --check と同じコミット

もう一度 --check と同じことを確かめ、CI が確かめたコミットのままなら、PR をマージする。--merge のほうは、
ドキュメントの生成部分の直し（CI がレビュー済みのコードから作る）を積んだコミットのことがあるので、レビューは --reviewed で確かめる。
標準出力の行を $GITHUB_OUTPUT に足して、次の手順に渡す。
- merged=true: この実行がマージした。
- merged=false: 始めたときには、もうマージ済みだった（ジョブのやり直し、マージ済みの PR へのラベル操作）。何もしていない。
終了コード: 0 = 上のどちらか。1 = マージしなかった（標準出力には何も出さない）。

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
import unicodedata

from closing_issues import closing_issues
from pr_screens import _gh

PASS = "レビュー結果: 通す"  # 通したレビューの、本文の最初の行。1文字でも違えば、通したとは数えない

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


def _again(what, wait, action):
    """action を試す。一時的な失敗はやり直し、だめなら ApiError。"""
    for left in reversed(range(READS)):
        try:
            try:
                return action()
            except ValueError:
                raise ApiError("応答が JSON ではありません")
        except ApiError as error:
            if error.missing or not left:
                raise
            _say("", "%sので、やり直します: %s" % (what, error))
            wait(5)


def _read(gh, path, number, wait):
    """PR か Issue を1つ読む。"""
    def action():
        got = json.loads(_call(gh, ["api", path]))
        if not isinstance(got, dict) or got.get("number") != number:
            raise ApiError("応答が、%d 番のものではありません" % number)
        return got
    return _again("#%d を読めなかった" % number, wait, action)


def _pull(gh, repo, number, wait):
    pr = _read(gh, "repos/%s/pulls/%d" % (repo, number), number, wait)
    if not isinstance(pr.get("merged"), bool) or "body" not in pr:
        raise ApiError("応答から、マージ済みかどうかと本文を読み取れません")
    return pr


def _labels(pr):
    try:
        return {x["name"] for x in pr["labels"]}
    except (KeyError, TypeError):
        raise ApiError("応答から、ラベルを読み取れません")


def _why_stop(pr):
    """いまのラベルと下書きの状態で、マージしてはいけない理由。なければ空。"""
    labels = _labels(pr)
    if "hold" in labels:
        return "hold が付いています"
    if pr.get("draft") is not False:
        return "下書きです"
    if "reviewed" not in labels:
        return "reviewed が付いていません"
    return ""


def _verdict(review):
    """レビューの結果。True = 通す、False = 通さない、None = 結果の記録ではない（補足など）。

    「通す」は決まった形だけ。それ以外の、結果を書いたらしいものは「通さない」に数える。形の違う「戻す」を
    読み飛ばして、その前の「通す」を生かさないため。取り違えて止まっても、記録を書き直せば済む。
    """
    body, state = review.get("body") or "", review.get("state")
    if state == "PENDING":  # まだ送っていない下書き
        return None
    if state in ("COMMENTED", "APPROVED") and body.split("\n")[0].rstrip(" \t\r") == PASS:
        return True
    letters = re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", body))
    first = next((line for line in body.split("\n") if line.strip()), "")
    if state == "CHANGES_REQUESTED" or re.search("レビューの?結果", letters) or "戻" in first:
        return False
    return None


def _why_unreviewed(gh, repo, number, commit, wait):
    """コミットが、レビューを通っていない理由。通っていれば空。"""
    def action():
        # だれでも PR にレビューを書けるので、持ち主のものだけを見る
        out = _call(gh, ["api", "--paginate", "repos/%s/pulls/%d/reviews?per_page=100" % (repo, number),
                         "--jq", ".[] | {user: .user.login, commit_id, state, body, submitted_at}"])
        # 1行に1件。本文はだれでも書けるので、改行のほかでは切らない（splitlines は、本文の中の文字でも切ってしまう）
        return [json.loads(line) for line in out.split("\n") if line.strip()]
    last = None
    reviews = _again("#%d のレビューを読めなかった" % number, wait, action)
    # 送った順に見る。下書きのまま置いてあとから送ったものは、書き始めた順だと前に並ぶことがある
    for review in sorted(reviews, key=lambda x: x.get("submitted_at") or ""):
        passed = _verdict(review) if review.get("user") == repo.split("/")[0] else None
        if passed is not None:
            last = passed, review.get("commit_id") or ""
    if not last:
        return "「%s」と書いた、持ち主のレビューがありません" % PASS
    if not last[0]:
        return "最後のレビューの結果が「%s」ではありません（戻したか、最初の行の形が違います）" % PASS
    if last[1] != commit:
        return "最後に通したのは %s で、いまのコミット %s はレビューしていません" % (last[1][:7], commit[:7])
    return ""


def check(repo, number, commit, gh=_gh, wait=time.sleep):
    """自動マージしてよいかを確かめる。終了コードを返す。"""
    try:
        pr = _pull(gh, repo, number, wait)
        if pr["merged"]:
            _say("", "#%d は、もうマージ済みです" % number)
            return 0
        reason = _why_stop(pr) or _why_unreviewed(gh, repo, number, commit, wait)
    except ApiError as error:
        reason = "レビューを通っているかを読めません。このジョブをやり直してください: %s" % error
    if reason:
        _say("error", "#%d は自動マージしません: %s（.claude/rules/review.md）" % (number, reason))
        return 1
    return 0


def unreview(repo, number, gh=_gh, wait=time.sleep):
    """いまの先頭のコミットがレビューを通っていなければ、ラベル reviewed を外す。終了コードを返す。"""
    try:
        pr = _pull(gh, repo, number, wait)
        if pr["merged"] or "reviewed" not in _labels(pr):
            return 0
        head = pr.get("head", {}).get("sha") or ""
        reason = _why_unreviewed(gh, repo, number, head, wait)
        if not reason:
            _say("", "%s はレビューを通っているので、reviewed を残します" % head[:7])
            return 0
        try:
            _again("reviewed を外せなかった", wait, lambda: _call(gh, ["api", "-X", "DELETE", "repos/%s/issues/%d/labels/reviewed" % (repo, number), "--silent"]))
        except ApiError as error:
            if not error.missing:  # 404 は、だれかが先に外した
                raise
    except ApiError as error:
        _say("error", "#%d の reviewed を見直せませんでした。レビューしていないコミットなら、手で外してください（残っていても、自動マージはされません）: %s" % (number, error))
        return 1
    _say("notice", "#%d の reviewed を外しました: %s" % (number, reason))
    return 0


def merge(repo, number, head, reviewed, gh=_gh, wait=time.sleep):
    """PR をマージする。終了コードを返す。"""
    try:
        # 先に見ておかないと、gh pr merge はマージ済みの PR でも成功するので、だれがマージしたのか分からなくなる。
        # 読めなければマージしない。まだ何もしていないので、ジョブをやり直せばよい
        pr = _pull(gh, repo, number, wait)
        merged = pr["merged"]
        # 最初の --check から時間がたっているので、もう一度見る
        reason = "" if merged else _why_stop(pr) or _why_unreviewed(gh, repo, number, reviewed, wait)
    except ApiError as error:
        _say("error", "#%d がマージ済みか、レビューを通っているかを読めないので、マージしません。このジョブをやり直してください: %s" % (number, error))
        return 1
    if merged:
        _say("", "#%d は、もうマージ済みです。何もしません" % number)
        print("merged=false")
        return 0
    if reason:
        _say("error", "#%d は自動マージしません: %s（.claude/rules/review.md）" % (number, reason))
        return 1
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
                pr = _pull(gh, repo, number, wait)
                merged = pr["merged"]
                reason = "" if merged else _why_stop(pr)
            except ApiError as unknown:
                _say("", "マージ済みかどうかを読めませんでした: %s" % unknown)
        if merged:
            _say("", "#%d をマージしました" % number)
            print("merged=true")
            return 0
        if reason:  # やり直している間に、止める印が付いた
            _say("error", "#%d のマージをやめます: %s" % (number, reason))
            return 1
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
    parser = argparse.ArgumentParser(description="自動マージの、レビューの確認と、マージと、Issue を閉じる手順")
    parser.add_argument("--repo", required=True, help="OWNER/REPO")
    parser.add_argument("--number", required=True, type=int, help="PR の番号")
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("--check", metavar="SHA", help="このコミットを自動マージしてよいか（ラベルと、レビューの記録）を確かめる")
    what.add_argument("--unreview", action="store_true", help="先頭のコミットがレビューを通っていなければ、ラベル reviewed を外す")
    what.add_argument("--merge", metavar="SHA", help="PR の先頭がこのコミットのときだけ、マージする")
    what.add_argument("--close", action="store_true", help="PR の本文に挙がった Issue を閉じる")
    parser.add_argument("--reviewed", default="", metavar="SHA", help="--merge のとき、レビューを通っているはずのコミット")
    parser.add_argument("--merged", default="", help="--merge が出した merged の値")
    args = parser.parse_args(argv)
    if args.close:
        return close(args.repo, args.number, args.merged)
    if args.unreview:
        return unreview(args.repo, args.number)
    for sha in [args.check] if args.merge is None else [args.merge, args.reviewed]:
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            _say("error", "コミットを、40桁で渡してください（%r）" % sha)
            return 1
    if args.merge is None:
        return check(args.repo, args.number, args.check)
    return merge(args.repo, args.number, args.merge, args.reviewed)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
