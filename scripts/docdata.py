"""ドキュメントに載せる一覧を、コードから取り出す。

README（scripts/sync-docs.py）と機能仕様書（docs/spec/build.py）が同じものを使う。
種類や初期値の正は andoon/ なので、ここでは値を書かずに読むだけにする。
シナリオとテストの件数も、手で書くと変更のたびに古くなるので、ここで数える。
"""
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from andoon import config, engine, sources  # noqa: E402
from andoon import workflows as wf  # noqa: E402

DAYS = "月火水木金土日"


class DocError(Exception):
    """コードにあるのに、ドキュメント側の説明が決まっていない。黙って抜かさずに止める。"""


def _catalog():
    # 「このきっかけで使えるやること」の判定を、編集画面と同じ場所（catalog）から取る
    return wf.catalog(config.parse({}))


def events():
    """きっかけ: 名前、絞り込める種類、使えるやること、返信できるか。"""
    return [{"key": e["key"], "label": e["label"], "when": [w["value"] for w in e["when"]],
             "steps": [wf.STEPS[k] for k in e["steps"]], "reply": e["key"] in wf.REPLY_EVENTS}
            for e in _catalog()["events"]]


def steps():
    """やること: 名前、外への書き込みか、使えるきっかけ。"""
    cat = _catalog()["events"]
    return [{"key": k, "label": label, "write": k in wf.WRITES,
             "events": [e["label"] for e in cat if k in e["steps"]]}
            for k, label in wf.STEPS.items()]


def step_note(st):
    """ひな形の中の「やること」1つに添える注記。なければ空。"""
    if st["type"] in wf.WRITES:
        return "確認あり" if st["confirm"] else "自動"
    if st["type"] == "claude" and st["stop_if_unneeded"]:
        return "不要なら止める"
    return ""


def templates():
    """ひな形: 名前、きっかけ、絞り込み、やることの並び、最初から入っているか。"""
    out = []
    for t in wf.TEMPLATES:
        tr = t["trigger"]
        label, kinds = wf.EVENTS[tr["event"]]
        narrow = [kinds[k] for k in tr["when"]] + ["「%s」を含む" % x for x in tr["contains"]]
        seeded = t["id"] in wf.SEED
        out.append({
            "id": t["id"], "name": t["name"], "event": label, "narrow": narrow,
            "time": tr["time"] if tr["event"] == "schedule" else "",
            "steps": [(wf.STEPS[s["type"]], step_note(s)) for s in t["steps"]],
            "state": ("有効" if t["enabled"] else "無効") if seeded else "ひな形のみ",
        })
    return out


def access():
    """Claude の権限: 名前と、時間切れまでの長さ。"""
    return [{"key": k, "label": label, "timeout": duration(engine.TIMEOUT[k]), "default": k == wf.STEP["access"]}
            for k, label in wf.ACCESS.items()]


def variables():
    return list(wf.VARS.items())


def wf_body_max():
    """「自分で始める」で入れられる文章の長さ（出来事の本文と同じ上限）。"""
    return sources.BODY_MAX


def default(path):
    """設定の初期値。path は "budget.daily_usd" の形。"""
    v = config.DEFAULTS
    for k in path.split("."):
        v = v[k]
    return v


def setting_paths(d=None, prefix=""):
    """設定の初期値にある項目を、"budget.daily_usd" の形で全部並べる。"""
    d = config.DEFAULTS if d is None else d
    out = []
    for k, v in d.items():
        # 中身を利用者が自由に足す辞書（チャンネル、フォルダ）は、1つの項目として数える
        if isinstance(v, dict) and v:
            out += setting_paths(v, prefix + k + ".")
        else:
            out.append(prefix + k)
    return out


def checks(tests=None, features=None):
    """自動で確かめている件数: シナリオ、そのうち Mac でだけ動くもの（@mac）、ほかのテスト。

    unittest が実行するときと同じ探し方で数える。別の数え方（def の数など）だと、
    シナリオのようにあとから作られるテストでずれる。
    """
    tests = tests or os.path.join(ROOT, "tests")
    loader = unittest.TestLoader()
    total = loader.discover(tests).countTestCases()
    if loader.errors:
        # 読み込めないテストは「失敗するテスト1件」として数に入ってしまう。違う件数を載せずに止める
        raise DocError("テストを読み込めないので、件数を数えられません:\n%s" % "\n".join(loader.errors))
    if os.path.join(ROOT, "tests") not in sys.path:
        sys.path.insert(0, os.path.join(ROOT, "tests"))
    import bdd
    scenarios = bdd.load(features or os.path.join(ROOT, "features"))
    return {"scenarios": len(scenarios), "mac": sum("mac" in s.tags for s in scenarios),
            "tests": total - len(scenarios)}


def ci_pythons(text=None):
    """CI（.github/workflows/ci.yml）が Linux でテストに使う Python の版。"""
    if text is None:
        with open(os.path.join(ROOT, ".github", "workflows", "ci.yml"), encoding="utf-8") as f:
            text = f.read()
    m = re.search(r"^\s*python:\s*\[([^\]]*)\]", text, re.M)
    found = re.findall(r"[\d.]+", m.group(1)) if m else []
    if not found:
        raise DocError("CI の設定（.github/workflows/ci.yml）から、テストに使う Python の版を読めません。")
    return found


def require_same(what, in_code, in_doc):
    """コードにある種類と、説明を書いた種類が同じであることを確かめる。"""
    missing = [k for k in in_code if k not in in_doc]
    stale = [k for k in in_doc if k not in in_code]
    if missing or stale:
        raise DocError("%s: %s%s" % (
            what,
            "コードにあるのに説明がありません: %s。" % "、".join(missing) if missing else "",
            "コードにないものの説明が残っています: %s。" % "、".join(stale) if stale else ""))


def usd(x):
    return "$%g" % x


def duration(seconds):
    """240 → 4分、90 → 1分30秒。割り切れない分を切り捨てると、実際より短い時間を載せてしまう。"""
    m, s = divmod(seconds, 60)
    return ("%d分" % m if m or not s else "") + ("%d秒" % s if s else "")


def clock(hhmm):
    """09:00 → 9:00。頭の 0 を全部取ると、00:30 が :30 になる。"""
    h, m = hhmm.split(":")
    return "%d:%s" % (int(h), m)


def hours():
    return "〜".join(clock(x) for x in default("work_hours"))


def workdays():
    d = sorted(default("workdays"))
    if len(d) > 2 and d == list(range(d[0], d[-1] + 1)):
        return "%s〜%s" % (DAYS[d[0]], DAYS[d[-1]])
    return "・".join(DAYS[i] for i in d)


def on_off(path):
    return "オン" if default(path) else "オフ"
