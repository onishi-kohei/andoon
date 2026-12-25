"""トークンも Claude も使わない、見本データでの動作。"""
import copy
import threading
import time
from datetime import datetime, timedelta

from . import config
from . import workflows as wf


# 設定画面の目のボタンで見せる、作りものの値。見本では本物のキーチェーンを読まない。
# ひと目で作りものと分かるよう、本物のトークンの書き出し（xoxp- など）は付けない。
# ここにない項目（Atlassian）は「未登録」として見せ、押せないボタンも見本で確かめられるようにする
SECRETS = {"slack": "見本の値-slack-0000", "slack_app": "見本の値-slack-app-0000", "github": "見本の値-github-0000"}


class DemoSource:
    def __init__(self, name, items, poll=False):
        self.name, self.items, self.poll = name, items, poll

    def fetch(self):
        items, self.items = self.items, []
        yield items, [], ("demo:" + self.name, time.time())

    def send(self, meta, text):
        time.sleep(0.5)

    post = transition = send


def _i(uid, source, kind, tags, place, sender, title, body, why, **meta):
    return {"uid": uid, "version": "1", "source": source, "kind": kind, "tags": tags, "place_id": place, "place": place,
            "sender": sender, "title": title, "body": body, "url": "https://example.com/" + uid.replace(":", "-"),
            "meta": dict(meta, why=why)}


def conf():
    return config.parse({
        "gather_seconds": 2, "work_hours": ["00:00", "23:59"], "workdays": [0, 1, 2, 3, 4, 5, 6],
        "slack": {"channels": {"C1": "決済チーム", "C2": "設計相談"}}, "github": {"repos": ["acme/payment-api"]},
        "atlassian": {"jira_projects": ["PAY"]}})


def flows():
    out = [copy.deepcopy(t) for t in wf.TEMPLATES]
    for w in out:
        w["enabled"] = w["id"] != "t-jira-update"
        if w["id"] == "t-morning":
            w["trigger"]["time"] = "00:00"
    return out


def sources():
    due = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
    return [
        DemoSource("slack", [
            _i("slack:1", "slack", "slack.message", ["mention"], "#決済チーム", "佐藤", "佐藤: リリース判定、16時までにもらえますか",
               "【新着】佐藤: リリース判定、16時までにもらえますか。返金まわりの確認だけ残っています。", "自分宛て", channel="C1", thread_ts="1"),
            _i("slack:3", "slack", "slack.message", ["thread"], "#決済チーム", "鈴木", "鈴木: 了解です、ありがとうございます",
               "【新着】鈴木: 了解です、ありがとうございます", "参加中のスレッド", channel="C1", thread_ts="3")]),
        DemoSource("github", [
            _i("github:1", "github", "github.notification", ["review_requested"], "acme/payment-api", "tanaka",
               "payment-api#482 返金の再試行に上限を付ける", "種類: プルリクエスト / 理由: レビュー依頼\n本文: 再試行を3回までにし、超えたら通知します。",
               "レビュー依頼", repo="acme/payment-api", number=482)], poll=True),
        DemoSource("atlassian", [
            _i("jira-due:PAY-128", "jira", "jira.due", ["soon"], "PAY", "", "PAY-128 返金APIのエラー文言を直す", "期限は " + due,
               "期限が近い", issue="PAY-128")], poll=True)]


def play(app):
    """しばらくして障害の投稿が届き、定型文の返信まで自動で進む流れを見せる。"""
    def run():
        time.sleep(15)
        app.emit("items", [_i("slack:9", "slack", "slack.message", [], "#決済チーム", "高橋", "高橋: 本番で返金の障害が出ています",
                              "【新着】高橋: 本番で返金の障害が出ています。どなたか見られますか。", "投稿", channel="C1", thread_ts="9")])
    threading.Thread(target=run, daemon=True).start()


class DemoEngine:
    def __init__(self, conf, store):
        self.c, self.store = conf, store

    def ask(self, kind, system, prompt, schema, access="text", folder=None, model="haiku", connectors=""):
        b = self.c["budget"]
        rid = self.store.reserve(kind, 0.05, b["daily_usd"], b["monthly_usd"])
        time.sleep(1.2)
        self.store.settle(rid, 0.012)
        if "朝いちばん" in prompt:
            return {"text": "いちばん先は、佐藤さんが16時まで待っているリリース判定です。そのあと、明日が期限の PAY-128 に手をつけてください。", "needed": True}
        if "リリース判定" in prompt:
            return {"text": "佐藤さん、お待たせしています。返金まわりの確認結果を見て、16時までに可否をお返しします。\n確認が終わっている範囲を先に教えてもらえますか。", "needed": True}
        if "レビュー依頼" in prompt:
            return {"text": "返金の再試行を3回までに制限する変更です。上限を超えたときの通知先と、既存の再試行中データの扱いを重点的に見てください。", "needed": True}
        if "了解です" in prompt:
            return {"text": "", "needed": False}
        return {"text": "（見本）ここに Claude の結果が入ります。", "needed": True}
