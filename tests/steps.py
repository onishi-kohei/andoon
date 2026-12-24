"""シナリオのステップの定義。アプリは、外のサービスと Claude を代役に差し替えて動かす。"""
import copy
import json
import tempfile
import time

from bdd import step
from test_app import ALL_DAY, FakeEngine, FakeSource, item

from andoon import config, core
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

    def close(self):
        if self._app:
            self.store.db.close()
        self.dir.cleanup()

    @property
    def app(self):
        if not self._app:
            c = config.parse(dict(self.conf, slack={"channels": {"C1": "dev"}}))
            self.store = Store(self.dir.name)
            self._app = core.App(c, self.store, self.engine, [self.slack], self.flows,
                                 notify=lambda *a: self.notified.append(a))
        return self._app

    def arrive(self, sender, text, tags=(), minutes_ago=0):
        self.n += 1
        self.last = item(uid="slack:C1:%d" % self.n, version="%d.0" % self.n, tags=tags, sender=sender,
                         title="%s: %s" % (sender, text), body="【新着】%s: %s" % (sender, text),
                         at=time.time() - minutes_ago * 60, meta={"why": "投稿", "channel": "C1", "thread_ts": str(self.n)})
        self.app.take([self.last], [])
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

@step(r"「dev」に (\S+) から自分宛ての投稿「(.+)」が届く")
def _(w, sender, text):
    w.arrive(sender, text, tags=("mention",))


@step(r"「dev」に (\S+) から投稿「(.+)」が届く")
def _(w, sender, text):
    w.arrive(sender, text)


@step(r"「dev」に (\S+) から (\d+) 分前の投稿「(.+)」が届く")
def _(w, sender, minutes, text):
    w.arrive(sender, text, minutes_ago=int(minutes))


@step(r"「dev」の別々のスレッドに、障害の投稿が (\d+) 件届く")
def _(w, n):
    for _i in range(int(n)):
        w.arrive("高橋", "本番で障害が出ています")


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
