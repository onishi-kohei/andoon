"""ワークフロー: きっかけ → 条件 → やること。定義の検査、照合、文面の組み立て。"""
import copy
import json
import os
import re
import uuid

from . import config
from .sources import BODY_MAX

FILE = "workflows.json"

# きっかけ: 名前、絞り込める「種類」、使える「やること」
EVENTS = {
    "slack.message": ("Slack に投稿が届いた", {
        "mention": "自分宛て", "thread": "自分が参加中のスレッド", "broadcast": "@here・@channel"}),
    "github.notification": ("GitHub から通知が届いた", {
        "review_requested": "レビュー依頼", "mention": "メンション", "comment": "コメント",
        "assign": "担当になった", "author": "自分のPR・Issueへの動き", "ci_activity": "CI の結果",
        "state_change": "状態の変化"}),
    "jira.updated": ("Jira の課題が更新された", {}),
    "jira.due": ("Jira の期限が近づいた", {"soon": "期限前", "due": "当日・超過"}),
    "confluence.mention": ("Confluence で自分に触れられた", {}),
    "schedule": ("決まった時刻になった", {}),
    "manual": ("自分で始める", {}),
}
REPLY_EVENTS = ("slack.message", "github.notification", "jira.updated", "jira.due")
# 急ぎではない出来事。「勤務時間外も動かす」がオンでも、夜中に知らせないよう勤務時間まで待つ
WORK_HOURS_ONLY = ("jira.due",)

STEPS = {"claude": "Claude を呼ぶ", "notify": "知らせる", "reply": "元の場所に返信する",
         "slack_post": "Slack のチャンネルに投稿する", "jira_transition": "Jira の状態を変える"}
WRITES = ("reply", "slack_post", "jira_transition")
ACCESS = {"text": "渡した文字を読むだけ", "read": "フォルダの読み取りも", "edit": "フォルダの編集とコマンド実行も"}

VARS = {"title": "題名", "body": "本文", "place": "場所", "from": "相手", "url": "リンク", "kind": "種類",
        "claude": "Claude の結果", "date": "今日の日付", "open_notices": "未対応の知らせ"}

# きっかけごとに、差し込める言葉を絞る。自分で始めるときは相手も場所もなく、必ず空になる言葉で送る文面を組むと、必ず失敗する。
# 「未対応の知らせ」は、頼んでいないのに毎回 Claude に渡さないよう、使えるようにしない
EVENT_VARS = {"manual": ("title", "body", "claude", "date")}

STEP = {"type": "", "title": "", "text": "", "prompt": "", "access": "text", "folder": "", "model": "haiku",
        "connectors": "", "stop_if_unneeded": False, "alert": True, "channel": "", "status": "", "confirm": True}
TRIGGER = {"event": "slack.message", "places": [], "when": [], "contains": [], "time": "09:00"}
WORKFLOW = {"id": "", "name": "", "enabled": True, "always": False, "max_per_hour": 10}


class WorkflowError(ValueError):
    pass


def _typed(default, raw, what):
    out = copy.deepcopy(default)
    if not isinstance(raw, dict):
        raise WorkflowError("%sの形が正しくありません" % what)
    for k, v in raw.items():
        if k not in default:
            continue
        want = type(default[k])
        if want is int and (isinstance(v, bool) or not isinstance(v, int)) or want is not int and not isinstance(v, want):
            raise WorkflowError("%sの「%s」の形が正しくありません" % (what, k))
        if want is list and not all(isinstance(x, str) for x in v):
            raise WorkflowError("%sの「%s」の形が正しくありません" % (what, k))
        out[k] = v.strip() if want is str else v
    return out


def usable(event):
    """そのきっかけで差し込める言葉。"""
    return EVENT_VARS.get(event, tuple(VARS))


def step_fields(st):
    """その種類の「やること」で、文面として使う欄。"""
    return {"claude": ["prompt"], "notify": ["title", "text"], "reply": ["text"],
            "slack_post": ["text"], "jira_transition": []}[st["type"]]


def normalize(raw, conf, strict=True):
    """検査して、欠けた欄を埋めた定義を返す。strict でないときは、設定に依存する検査を省く。"""
    w = _typed(WORKFLOW, raw, "ワークフロー")
    w["trigger"] = t = _typed(TRIGGER, raw.get("trigger", {}), "きっかけ")
    if not w["name"] or len(w["name"]) > 60:
        raise WorkflowError("名前を60字以内で付けてください")
    if not 1 <= w["max_per_hour"] <= 120:
        raise WorkflowError("1時間の上限は1〜120回にしてください")
    if t["event"] not in EVENTS:
        raise WorkflowError("きっかけを選んでください")
    bad = [x for x in t["when"] if x not in EVENTS[t["event"]][1]]
    if bad:
        raise WorkflowError("このきっかけでは選べない種類です: %s" % "、".join(bad))
    t["contains"] = [x.strip() for x in t["contains"] if x.strip()]
    if t["event"] == "schedule":
        try:
            config.hhmm(t["time"])
        except config.ConfigError as e:
            raise WorkflowError(str(e))
    steps = raw.get("steps")
    if not isinstance(steps, list) or not 1 <= len(steps) <= 10:
        raise WorkflowError("やることを1〜10個入れてください")
    w["steps"], seen_claude = [], False
    for n, r in enumerate(steps, 1):
        st, at = _typed(STEP, r, "やること%d" % n), "やること%d（%s）" % (n, STEPS.get(r.get("type"), "?"))
        kind = st["type"]
        if kind not in STEPS:
            raise WorkflowError("やること%d の種類を選んでください" % n)
        if kind == "claude":
            if not st["prompt"]:
                raise WorkflowError("%s: Claude への依頼を書いてください" % at)
            if st["access"] not in ACCESS or not re.fullmatch(r"[\w.\-\[\]]+", st["model"], re.A):
                raise WorkflowError("%s: 権限とモデルを確かめてください" % at)
            if st["access"] != "text" and strict and st["folder"] not in conf["work_folders"]:
                raise WorkflowError("%s: 読ませるフォルダを選んでください（設定の「読ませてよいフォルダ」から）" % at)
            st["connectors"] = ",".join(x.strip() for x in re.split(r"[,、\s]+", st["connectors"]) if x.strip())
            if st["connectors"] and not re.fullmatch(r"[\w-]+(,[\w-]+)*", st["connectors"], re.A):
                raise WorkflowError("%s: コネクタは Claude Code の /mcp に出る名前を、区切りで並べてください" % at)
        if kind == "notify" and not (st["title"] or st["text"]):
            raise WorkflowError("%s: 題名か本文を書いてください" % at)
        if kind in ("reply", "slack_post") and not st["text"]:
            raise WorkflowError("%s: 送る文面を書いてください" % at)
        if kind == "reply" and t["event"] not in REPLY_EVENTS:
            raise WorkflowError("%s: このきっかけには返信先がありません" % at)
        if kind == "slack_post" and strict and st["channel"] not in conf["slack"]["channels"]:
            raise WorkflowError("%s: 投稿先のチャンネルを選んでください" % at)
        if kind == "jira_transition" and (not st["status"] or not t["event"].startswith("jira.")):
            raise WorkflowError("%s: きっかけが Jira のときだけ使えます。変更後の状態名も必要です" % at)
        for f in step_fields(st):
            for v in re.findall(r"\{\{\s*(\w*)\s*\}\}", st[f]):
                if v not in VARS:
                    raise WorkflowError("%s: {{%s}} は使えません。使えるのは %s" % (at, v, " ".join("{{%s}}" % k for k in VARS)))
                if v not in usable(t["event"]):
                    raise WorkflowError("%s: きっかけが「%s」のときは {{%s}} は使えません。使えるのは %s" % (
                        at, EVENTS[t["event"]][0], v, " ".join("{{%s}}" % k for k in usable(t["event"]))))
                if v == "claude" and not seen_claude:
                    raise WorkflowError("%s: {{claude}} は「Claude を呼ぶ」より後で使えます" % at)
        seen_claude = seen_claude or kind == "claude"
        w["steps"].append(st)
    w["id"] = w["id"] if re.fullmatch(r"[\w-]{1,40}", w["id"], re.A) else uuid.uuid4().hex[:12]
    return w


def match(trigger, item):
    if trigger["event"] != item["kind"]:
        return False
    if trigger["places"] and item.get("place_id") not in trigger["places"]:
        return False
    if trigger["when"] and not set(trigger["when"]) & set(item.get("tags", [])):
        return False
    text = (item.get("title", "") + "\n" + item.get("body", "")).lower()
    return not trigger["contains"] or any(k.lower() in text for k in trigger["contains"])


def render(text, ctx):
    """{{名前}} を1回だけ置き換える。差し込んだ中身は再び解釈しない。"""
    return re.sub(r"\{\{\s*(\w+)\s*\}\}", lambda m: str(ctx.get(m.group(1), "")), text)


def _s(kind, **k):
    return dict(STEP, type=kind, **k)


def _w(wid, name, event, steps, enabled=True, **trigger):
    return dict(WORKFLOW, id=wid, name=name, enabled=enabled, trigger=dict(TRIGGER, event=event, **trigger), steps=steps)


TEMPLATES = [
    _w("t-slack-mention", "Slack で自分宛て → 返信案を用意", "slack.message", [
        _s("claude", stop_if_unneeded=True, prompt="この投稿に本人の返事や判断が要るかを見て、要るなら返信案を書いてください。"
           "相手に送る本文だけを、本人が書いたような自然な日本語で。分からない点は［要確認: ○○］としてください。"),
        _s("notify", title="{{from}} から（{{place}}）", text="{{title}}"),
        _s("reply", text="{{claude}}", confirm=True)], when=["mention", "thread"]),
    _w("t-github-review", "GitHub のレビュー依頼 → 要点を知らせる", "github.notification", [
        _s("claude", prompt="このレビュー依頼について、何を変える変更か、どこを重点的に見るべきかを3行以内でまとめてください。"),
        _s("notify", title="レビュー依頼: {{title}}", text="{{claude}}")], when=["review_requested"]),
    _w("t-jira-due", "Jira の期限が近い → 知らせる", "jira.due", [
        _s("notify", title="{{title}}", text="{{body}}")]),
    _w("t-morning", "朝のまとめ", "schedule", [
        _s("claude", prompt="未対応の知らせから、朝いちばんに読むまとめを書いてください。最初の1文で今日いちばん大事なことを言い、"
           "続けて手をつける順番を理由つきで。全体で200字以内、箇条書きは使わない。何もなければ「未対応の知らせはありません。」とだけ。"),
        _s("notify", title="朝のまとめ（{{date}}）", text="{{claude}}")], time="09:00"),
    _w("t-slack-canned", "Slack で決まった言葉 → 定型文で返信", "slack.message", [
        _s("reply", text="確認します。少しお待ちください。", confirm=False),
        _s("notify", title="定型文で返信しました（{{place}}）", text="{{title}}")], enabled=False, contains=["障害"]),
    _w("t-jira-update", "Jira の更新 → 要約して知らせる", "jira.updated", [
        _s("claude", stop_if_unneeded=True, prompt="この課題の更新で、本人が知るべきことを2行以内でまとめてください。"),
        _s("notify", title="{{title}}", text="{{claude}}")], enabled=False),
]
SEED = ("t-slack-mention", "t-github-review", "t-jira-due", "t-morning")


def read(conf):
    """（読めた定義, 利用者に見せる問題, 読めなかった定義）を返す。

    読めなかった定義も、保存のたびにそのまま書き戻す（save の kept）。捨てると、
    別の版で作ったワークフローが、ほかのワークフローを1つ変えただけで消えてしまう。
    """
    p = os.path.join(config.data_dir(), FILE)
    if not os.path.exists(p):
        return [copy.deepcopy(t) for t in TEMPLATES if t["id"] in SEED], [], []
    try:
        with open(p, encoding="utf-8") as f:
            raw = json.load(f)
        assert isinstance(raw, list)
    except (ValueError, AssertionError):
        return [], ["workflows.json の書式が正しくありません。ワークフローを読めなかったので、何も動かしていません。"
                    "%s" % config.kept(p)], []
    out, problems, kept = [], [], []
    for r in raw:
        try:
            out.append(normalize(r, conf, strict=False))
        except WorkflowError as e:
            name = r.get("name") if isinstance(r, dict) and isinstance(r.get("name"), str) else "?"
            problems.append("読めないワークフロー「%s」を飛ばしました（定義は workflows.json に残してあります）: %s" % (name, e))
            kept.append(r)
    return out, problems, kept


def load(conf):
    return read(conf)[:2]


def save(flows, kept=()):
    config.write_json(os.path.join(config.data_dir(), FILE), list(flows) + list(kept))


def catalog(conf):
    """編集画面に並べる選択肢。"""
    pairs = lambda d: [{"key": k, "value": v} for k, v in d.items()]
    same = lambda xs: [{"key": x, "value": x} for x in xs]
    places = {"slack.message": pairs(conf["slack"]["channels"]), "github.notification": same(conf["github"]["repos"]),
              "jira.updated": same(conf["atlassian"]["jira_projects"]), "jira.due": same(conf["atlassian"]["jira_projects"]),
              "confluence.mention": same(conf["atlassian"]["confluence_spaces"]), "schedule": [], "manual": []}

    def allowed(e):
        return [k for k in STEPS if not (k == "reply" and e not in REPLY_EVENTS)
                and not (k == "jira_transition" and not e.startswith("jira."))]
    return {
        "events": [{"key": e, "label": label, "when": pairs(when), "places": places[e], "steps": allowed(e),
                    "vars": list(usable(e))}
                   for e, (label, when) in EVENTS.items()],
        "steps": [{"key": k, "label": v, "blank": _s(k)} for k, v in STEPS.items()],
        "access": pairs(ACCESS), "vars": pairs(VARS), "folders": list(conf["work_folders"]),
        "channels": pairs(conf["slack"]["channels"]),
        "start_max": BODY_MAX,  # 「自分で始める」で入れられる字数
        "blank": dict(WORKFLOW, name="新しいワークフロー", trigger=dict(TRIGGER, when=["mention"]), steps=[_s("notify", title="{{title}}", text="{{body}}")]),
    }
