#!/usr/bin/env python3
"""README.md の「生成」の目印で囲んだ部分を、コード（andoon/）から作り直す。

    python3 scripts/sync-docs.py           書き換える
    python3 scripts/sync-docs.py --check   書き換えずに、ずれを出す（ずれがあれば終了コード 1）

目印の外は変えない。機能仕様書（docs/spec/build.py）は、作るたびに同じ元（scripts/docdata.py）から
表を組むので、ここで書き換えるものはない。
終了コード: 0 ずれなし、1 ずれあり（--check のとき）、2 目印や説明が足りず作れない。
"""
import difflib
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import docdata  # noqa: E402

README = os.path.join(docdata.ROOT, "README.md")
BEGIN = "<!-- 生成: %s ここから（手で書き換えない。python3 scripts/sync-docs.py で作り直す） -->"
END = "<!-- 生成: ここまで -->"

# 設定の初期値のうち README に載せるもの: (項目の名前, 元にする設定, 値の書き方)
SETTINGS = [
    ("1日・1か月の費用の上限", ["budget.daily_usd", "budget.monthly_usd"],
     lambda d: "%s / %s" % (docdata.usd(d("budget.daily_usd")), docdata.usd(d("budget.monthly_usd")))),
    ("Claude 1回の費用の上限", ["budget.call_usd", "budget.tool_call_usd"],
     lambda d: "%s（文字を読むだけ）、%s（フォルダやコネクタを使う）" % (
         docdata.usd(d("budget.call_usd")), docdata.usd(d("budget.tool_call_usd")))),
    ("勤務時間・曜日", ["work_hours", "workdays"], lambda d: "%s、%s" % (docdata.hours(), docdata.workdays())),
    ("Mac に残す本文の保存日数", ["retention_days"], lambda d: "%d日" % d("retention_days")),
    ("GitHub・Jira・Confluence を確認する間隔", ["watch_seconds"], lambda d: "%d秒" % d("watch_seconds")),
    ("Slack の連投をまとめるために待つ時間", ["gather_seconds"], lambda d: "%d秒" % d("gather_seconds")),
    ("Jira の期限の何日前から知らせるか", ["atlassian.due_within_days"], lambda d: "%d日" % d("atlassian.due_within_days")),
    ("Mac の通知", ["notify"], lambda d: docdata.on_off("notify")),
    ("電源につないでいる間は、Mac をスリープさせない", ["keep_awake"], lambda d: docdata.on_off("keep_awake")),
]
# 初期値が空（つなぐ先、フォルダ、自己紹介）か、利用者が触らないもの。README の表には載せない
SETTINGS_SKIP = ["about_me", "claude_path", "slack.enabled", "slack.channels", "atlassian.enabled", "atlassian.site",
                 "atlassian.email", "atlassian.jira_projects", "atlassian.confluence_spaces", "github.enabled",
                 "github.repos", "work_folders"]


def md_table(head, rows):
    cell = lambda x: str(x).replace("|", "\\|")
    lines = ["| %s |" % " | ".join(head), "|%s|" % "|".join("---" for _ in head)]
    return "\n".join(lines + ["| %s |" % " | ".join(cell(x) for x in r) for r in rows])


def block_kinds():
    events = md_table(["きっかけ", "条件として絞り込める種類", "使えるやること"], [
        [e["label"], "、".join(e["when"]) or "なし", "、".join(e["steps"])] for e in docdata.events()])
    steps = md_table(["やること", "外への書き込み"], [
        [s["label"], "はい（実行前に確認するかを選べる）" if s["write"] else "いいえ"] for s in docdata.steps()])
    return events + "\n\n" + steps


def block_vars():
    return md_table(["書き方", "差し込まれるもの"], [["`{{%s}}`" % k, v] for k, v in docdata.variables()])


def block_access():
    return md_table(["権限", "時間切れ"], [
        [a["label"] + ("（「Claude を呼ぶ」を足したときの初期値）" if a["default"] else ""), "%d分" % a["minutes"]]
        for a in docdata.access()])


def block_templates():
    rows = []
    for t in docdata.templates():
        trigger = t["event"] + ("（%s）" % "、".join(t["narrow"] + ([t["time"]] if t["time"] else []))
                                if t["narrow"] or t["time"] else "")
        steps = " → ".join(name + ("（%s）" % note if note else "") for name, note in t["steps"])
        rows.append([t["name"], trigger, steps, {"有効": "入っている（有効）", "無効": "入っている（無効）"}.get(t["state"], "ひな形から作る")])
    return md_table(["名前", "きっかけ", "やること", "最初から"], rows)


def block_settings():
    docdata.require_same("README の設定の初期値（scripts/sync-docs.py の SETTINGS か SETTINGS_SKIP）",
                         docdata.setting_paths(), [p for _, paths, _ in SETTINGS for p in paths] + SETTINGS_SKIP)
    rows = [[label, fmt(docdata.default)] for label, _, fmt in SETTINGS]
    rows.append(["ワークフローごとの1時間の実行回数の上限", "%d回" % docdata.wf.WORKFLOW["max_per_hour"]])
    return md_table(["項目", "初期値"], rows)


BLOCKS = {
    "きっかけとやること": block_kinds,
    "差し込める言葉": block_vars,
    "Claude の権限": block_access,
    "最初から入っているワークフローとひな形": block_templates,
    "設定の初期値": block_settings,
}


def _pattern(name):
    return re.compile(r"(<!-- 生成: %s ここから[^\n]*-->\n).*?(%s)" % (re.escape(name), re.escape(END)), re.S)


def render(text):
    """README の文章を受け取り、生成部分を作り直した文章を返す。目印の外は変えない。"""
    for name, make in BLOCKS.items():
        found = _pattern(name).findall(text)
        if len(found) != 1:
            raise docdata.DocError("README.md に「%s」の目印が%sあります。次の2行で囲んでください:\n%s\n%s" % (
                name, "複数" if found else "ない部分が", BEGIN % name, END))
        body = make()
        text = _pattern(name).sub(lambda m: (BEGIN % name) + "\n" + body + "\n" + m.group(2), text)
    return text


def drift(old, new):
    """ずれている生成部分の名前と、その差分。"""
    out = []
    for name in BLOCKS:
        a, b = (_pattern(name).search(t).group(0).splitlines() for t in (old, new))
        if a != b:
            out.append((name, "\n".join(difflib.unified_diff(a, b, "README.md（いま）", "コードから作ったもの", lineterm="", n=0))))
    return out


def main(argv, path=None):
    path = path or README
    with open(path, encoding="utf-8") as f:
        old = f.read()
    try:
        new = render(old)
    except docdata.DocError as e:
        print("作れません: %s" % e, file=sys.stderr)
        return 2
    if new == old:
        print("README.md の生成部分は、コードと合っています")
        return 0
    if "--check" in argv:
        for name, diff in drift(old, new):
            print("ずれています: %s\n%s\n" % (name, diff))
        return 1
    with open(path, "w", encoding="utf-8") as f:
        f.write(new)
    print("README.md を書き換えました: %s" % "、".join(name for name, _ in drift(old, new)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
