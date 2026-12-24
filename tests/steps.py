"""シナリオのステップの定義。アプリは、外のサービスと Claude を代役に差し替えて動かす。"""
import copy
import json
import re
import tempfile
import time
from unittest import mock

from bdd import step
from test_app import ALL_DAY, FakeEngine, FakeSource, item

from andoon import config, core, sources
from andoon import workflows as wf
from andoon.store import Store

STATES = {"queued": "順番待ち", "running": "実行中", "waiting": "確認待ち", "done": "完了",
          "stopped": "途中で終了", "cancelled": "取りやめ", "failed": "失敗"}


class World:
    """シナリオ1つ分の世界。「前提」で組み立て、最初の「もし」でアプリを起こす。"""

    def __init__(self):
        self.dir = tempfile.TemporaryDirectory()
        self.flows, self.conf, self.engine, self.slack = [], dict(ALL_DAY), FakeEngine(), FakeSource()
        self.notified, self.refused, self._app, self.n = [], None, None, 0
        # 表示名 → ID。ids は設定にないチャンネルも含む（定義にだけ書かれた場所を表すため）
        self.channels, self.ids = {"C1": "dev"}, {"dev": "C1"}

    def close(self):
        if self._app:
            self.store.db.close()
        self.dir.cleanup()

    @property
    def app(self):
        if not self._app:
            c = config.parse(dict(self.conf, slack={"channels": dict(self.channels)}))
            self.store = Store(self.dir.name)
            self._app = core.App(c, self.store, self.engine, [self.slack], self.flows,
                                 notify=lambda *a: self.notified.append(a))
        return self._app

    def cid(self, name):
        """表示名から ID を引く。初めての名前には、設定に足さずに ID だけを振る。"""
        if name not in self.ids:
            self.ids[name] = "C%d" % (len(self.ids) + 1)
        return self.ids[name]

    def arrive(self, sender, text, tags=(), minutes_ago=0, channel="dev"):
        cid = self.cid(channel)
        # 受信側を通さずに届けるので、受信側が通す場所（設定にあるチャンネル）だけを許す
        assert cid in self.channels, "「%s」は設定にありません。設定にない場所は「Slack から…」のステップで届けます" % channel
        self.n += 1
        self.last = item(uid="slack:%s:%d" % (cid, self.n), version="%d.0" % self.n, tags=tags, sender=sender,
                         place_id=cid, place="#" + channel,
                         title="%s: %s" % (sender, text), body="【新着】%s: %s" % (sender, text),
                         at=time.time() - minutes_ago * 60, meta={"why": "投稿", "channel": cid, "thread_ts": str(self.n)})
        self.app.take([self.last], [])
        self.drain()

    def receive(self, channel, sender, text):
        """Slack の受信側（sources.Slack）を通して届ける。Slack との通信だけを代役にする。"""
        def fake(method, url, headers, data=None):
            if "auth.test" in url:
                return {"ok": True, "user_id": "ME", "url": "https://t.slack.com/"}
            if "users.info" in url:
                return {"ok": True, "user": {"profile": {"display_name": sender}}}
            return {"ok": True}
        self.n += 1
        ev = {"type": "message", "channel": self.cid(channel), "user": "U%d" % self.n, "text": text,
              "ts": "%f" % (time.time() + self.n / 1000.0)}
        with mock.patch.object(sources, "http_json", fake):
            items, closed = sources.Slack(self.app.c["slack"], "x", self.app.store).on_message(ev)
        self.app.take(items, closed)
        self.drain()

    def drain(self):
        while self.app.work_once():
            pass

    def runs(self, where="1=1"):
        return self.app.store.q("SELECT * FROM runs WHERE %s ORDER BY id" % where)


def template(name):
    hit = [t for t in wf.TEMPLATES if t["name"] == name]
    assert hit, "その名前のひな形はありません: %s" % name
    return copy.deepcopy(hit[0])


# ---- 前提 ----

@step(r"ひな形「(.+)」のワークフローが(有効|停止中)")
def _(w, name, state):
    w.flows.append(dict(template(name), enabled=state == "有効"))


@step(r"Slack のチャンネル「([^」]+)」も設定してある")
def _(w, name):
    w.channels[w.cid(name)] = name


@step(r"そのワークフローの場所は(「[^」]+」(?:と「[^」]+」)*)")
def _(w, names):
    w.flows[-1]["trigger"]["places"] = [w.cid(n) for n in re.findall(r"「([^」]+)」", names)]


@step(r"そのワークフローの1時間の上限は (\d+) 回")
def _(w, n):
    w.flows[-1]["max_per_hour"] = int(n)


@step(r"そのワークフローは勤務時間外も動かす")
def _(w):
    w.flows[-1]["always"] = True


@step(r"いまは勤務時間外")
def _(w):
    w.conf.update(work_hours=["00:00", "00:01"], workdays=[])


@step(r"Claude は「(.+)」と答える")
def _(w, text):
    w.engine.text = text


@step(r"Claude は対応不要と判断する")
def _(w):
    w.engine.needed = False


@step(r"Slack への送信は失敗する")
def _(w):
    w.slack.fail = True


# ---- もし ----

@step(r"「([^」]+)」に (\S+) から自分宛ての投稿「(.+)」が届く")
def _(w, channel, sender, text):
    w.arrive(sender, text, tags=("mention",), channel=channel)


@step(r"「([^」]+)」に (\S+) から投稿「(.+)」が届く")
def _(w, channel, sender, text):
    w.arrive(sender, text, channel=channel)


@step(r"「([^」]+)」に (\S+) から (\d+) 分前の投稿「(.+)」が届く")
def _(w, channel, sender, minutes, text):
    w.arrive(sender, text, minutes_ago=int(minutes), channel=channel)


@step(r"「([^」]+)」の別々のスレッドに、障害の投稿が (\d+) 件届く")
def _(w, channel, n):
    for _i in range(int(n)):
        w.arrive("高橋", "本番で障害が出ています", channel=channel)


@step(r"Slack から「([^」]+)」での (\S+) の投稿「(.+)」が届く")
def _(w, channel, sender, text):
    w.receive(channel, sender, text)


@step(r"ワークフローの編集画面を開く")
def _(w):
    w.catalog = wf.catalog(w.app.c)


@step(r"確認待ちを「(.+)」で実行する")
def _(w, text):
    w.approved = w.runs("state='waiting'")[0]["id"]
    w.app.approve(w.approved, text)
    w.drain()


@step(r"同じ確認待ちをもう一度実行しようとする")
def _(w):
    try:
        w.app.approve(w.approved, "もう一度")
    except ValueError as e:
        w.refused = str(e)


@step(r"自分がそのスレッドに返信する")
def _(w):
    w.app.take([], [(w.last["uid"], float(w.last["version"]) + 1, "あなたが返信しました")])


@step(r"その自動返信が Slack から自分の投稿として届く")
def _(w):
    w.app.take([], [(w.last["uid"], time.time(), "あなたが返信しました")])


@step(r"そのワークフローを試す")
def _(w):
    w.app.test(w.flows[-1])
    w.drain()


# ---- ならば ----

@step(r"確認待ちが (\d+) 件ある")
def _(w, n):
    got = w.runs("state='waiting'")
    assert len(got) == int(n), "確認待ちは %d 件でした" % len(got)


@step(r"確認待ちの内容は「(.+)」")
def _(w, text):
    got = w.runs("state='waiting'")[0]["pending"]
    assert got == text, "内容は「%s」でした" % got


@step(r"Slack への送信は (\d+) 回")
def _(w, n):
    assert len(w.slack.sent) == int(n), "送信は %d 回でした: %r" % (len(w.slack.sent), w.slack.sent)


@step(r"Slack に「(.+)」が送られている")
def _(w, text):
    assert text in [t for _where, t in w.slack.sent], "送られたのは %r でした" % w.slack.sent


@step(r"通知「(.+)」が出ている")
def _(w, title):
    assert title in [n[0] for n in w.notified], "出た通知は %r でした" % [n[0] for n in w.notified]


@step(r"「(.+)」と断られる")
def _(w, text):
    assert w.refused == text, "断りの言葉は %r でした" % w.refused


@step(r"知らせが (\d+) 件ある")
def _(w, n):
    got = w.app.state()["notices"]
    assert len(got) == int(n), "知らせは %d 件でした" % len(got)


@step(r"保存された出来事は (\d+) 件")
def _(w, n):
    got = w.app.store.one("SELECT COUNT(*) n FROM items")["n"]
    assert got == int(n), "保存された出来事は %d 件でした" % got


@step(r"実行は (\d+) 件")
def _(w, n):
    assert len(w.runs()) == int(n), "実行は %d 件でした" % len(w.runs())


@step(r"最新の実行は「(.+)」になっている")
def _(w, label):
    got = STATES[w.runs()[-1]["state"]]
    assert got == label, "最新の実行は「%s」でした" % got


@step(r"エラー「(.+)」が出ている")
def _(w, text):
    errors = w.app.state()["errors"]
    assert any(text in e for e in errors), "出ているエラーは %r でした" % errors


@step(r"Claude への依頼文に「(.+)」は含まれない")
def _(w, text):
    ask = w.engine.calls[0]["prompt"].split("<data>")[0]
    assert text not in ask, "依頼文に含まれていました"


@step(r"Claude に渡した資料に「(.+)」が含まれる")
def _(w, text):
    data = json.loads(w.engine.calls[0]["prompt"].split("<data>\n")[1].split("\n</data>")[0])
    assert any(text in v for v in data.values()), "資料に含まれていませんでした"


def slack_places(w):
    return [e for e in w.catalog["events"] if e["key"] == "slack.message"][0]["places"]


@step(r"Slack のきっかけで選べる場所は((?:「[^」]+」)+)")
def _(w, names):
    got = [p["value"] for p in slack_places(w)]
    assert got == re.findall(r"「([^」]+)」", names), "選べる場所は %r でした" % got
    # 画面は key を定義に書き込むので、表示名だけでなく ID も設定どおりであること
    assert {p["key"]: p["value"] for p in slack_places(w)} == w.channels, "選択肢の ID が設定と違います: %r" % slack_places(w)


@step(r"Slack のきっかけで選べる場所に「([^」]+)」は出ない")
def _(w, name):
    got = slack_places(w)
    assert name not in [p["value"] for p in got] and w.cid(name) not in [p["key"] for p in got], "選べる場所は %r でした" % got
