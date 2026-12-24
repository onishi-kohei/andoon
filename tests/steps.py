"""シナリオのステップの定義。アプリは、外のサービスと Claude を代役に差し替えて動かす。"""
import copy
import io
import json
import os
import re
import subprocess
import tempfile
import time
from unittest import mock

from bdd import step
from test_app import ALL_DAY, FakeEngine, FakeSource, item

from andoon import config, core, demo, host, sources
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
        self.mac, self.mac_log, self.mac_result, self.mac_home = None, None, None, None
        # 表示名 → ID。ids は設定にないチャンネルも含む（定義にだけ書かれた場所を表すため）
        self.channels, self.ids = {"C1": "dev"}, {"dev": "C1"}
        self.host, self.undo, self.keychain = None, [], {}

    def close(self):
        if self.mac:
            # 起動したアプリは、シナリオの成否にかかわらず必ず止める
            if self.mac.poll() is None:
                self.mac.terminate()
                try:
                    self.mac.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.mac.kill()
                    self.mac.wait()
            self.mac_log.close()
        if self._app:
            self.store.db.close()
        for u in self.undo:
            u()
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

    def mac_selftest(self, name, timeout=60, **how):
        """ビルド済みのアプリを見本データで起動し、画面の操作（自己テスト）の結果の行が出るか、終了するまで待つ。"""
        self.mac_name = name
        self.mac_launch(["--selftest", name], "selftest:", timeout, **how)

    def mac_launch(self, args, prefix, timeout=60, demo=True, settle=3):
        """起動し、標準エラーに prefix で始まる行が出るか、終了するまで待つ。

        見本データ（demo）でないときは、保存先を一時フォルダ（mac_home）に差し替える。
        差し替えずに起動すると、動かしている Mac の本物の保存先を読み書きしてしまう。
        """
        assert os.path.isfile(self.mac_app), "ANDOON_APP の場所にアプリがありません: %s" % self.mac_app
        env = dict(os.environ)
        if not demo:
            assert self.mac_home and os.path.isdir(self.mac_home), "見本でないアプリは、保存先を差し替えてから起動します"
            # 以前の名前の保存先やトークンを、環境から拾わせない
            env = {k: v for k, v in env.items() if not k.startswith("ANDOON_")}
            env["ANDOON_HOME"] = self.mac_home
        self.mac_log = open(os.path.join(self.dir.name, "mac.log"), "w+b")
        self.mac = subprocess.Popen([self.mac_app] + (["--demo"] if demo else []) + args,
                                    stdout=subprocess.DEVNULL, stderr=self.mac_log, env=env)
        end = time.time() + timeout
        while time.time() < end and self.mac.poll() is None and not self.mac_result:
            time.sleep(0.3)
            self.mac_result = next((x for x in self.mac_output().splitlines() if x.startswith(prefix)), None)
        if self.mac_result:
            # 結果を書いたあとに落ちる場合も拾う。断られたはずの操作が、遅れて動いていないかを見るときは長めに待つ
            time.sleep(settle)

    def mac_editor(self):
        """「editor: ok ID 名前=値 …」の行を読む。編集画面が出ていなければ、ここで失敗にする。"""
        tail = "\n".join(self.mac_output().splitlines()[-15:])
        code = self.mac.poll()
        assert code is None, "アプリが終了しました（終了コード %s）。出力の終わり:\n%s" % (code, tail)
        words = (self.mac_result or "").split()
        assert words[:3] == ["editor:", "ok", self.mac_name], \
            "「editor: ok %s」が出るはずが、%r でした。出力の終わり:\n%s" % (self.mac_name, self.mac_result, tail)
        return dict(x.split("=", 1) for x in words[3:])

    def mac_output(self):
        self.mac_log.flush()
        with open(self.mac_log.name, encoding="utf-8", errors="replace") as f:
            return f.read()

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


@step(r"見本データでアプリを起動している")
def _(w):
    # 起動は最初の「もし」で行う。行う操作を、起動のときに引数で渡すため
    w.mac_app = os.environ["ANDOON_APP"]


@step(r"ワークフローを (\d+) つ保存してある、見本でないアプリを用意している")
def _(w, n):
    # 本物の保存先の代わりの一時フォルダ。ここに書かれたかどうかを、アプリの外からファイルで確かめる
    w.mac_app = os.environ["ANDOON_APP"]
    w.mac_home = os.path.join(w.dir.name, "home")
    os.makedirs(w.mac_home)
    # オフにしておく。起動しただけで動き出すと、何を確かめているのか分からなくなる
    flows = [dict(copy.deepcopy(t), enabled=False) for t in wf.TEMPLATES[:int(n)]]
    assert len(flows) == int(n)
    with open(os.path.join(w.mac_home, wf.FILE), "w", encoding="utf-8") as f:
        json.dump(flows, f, ensure_ascii=False, indent=1)
    w.mac_before = mac_saved(w)


def mac_saved(w):
    with open(os.path.join(w.mac_home, wf.FILE), "rb") as f:
        return f.read()


# ---- もし ----

@step(r"ワークフローを新しく作り、編集画面で「(やめる|保存)」を押す")
def _(w, button):
    w.mac_selftest({"やめる": "editor-cancel", "保存": "editor-save"}[button])


@step(r"保存してあるワークフローを編集画面で開き、「削除」を押す")
def _(w):
    w.mac_selftest("editor-delete")


@step(r"改行のある文面の返信と投稿を入れたワークフローを編集画面で開き、「保存」を押す")
def _(w):
    w.mac_selftest("editor-multiline")


# 断られたあとに遅れて操作が動いていないかを見るので、自己テストが終わるはずの時間（起動、2秒の待ち、操作）より長く待つ
REFUSED_SETTLE = 10


@step(r"見本データを使わずに、自己テスト「([\w-]+)」を付けて起動する")
def _(w, name):
    w.mac_selftest(name, demo=False, settle=REFUSED_SETTLE)


@step(r"自己テスト「([\w-]+)」と、ワークフロー「([^」]+)」の編集画面を開く引数を並べて起動する")
def _(w, name, flow):
    wid = next(f["id"] for f in demo.flows() if f["name"] == flow)
    w.mac_name = name
    w.mac_launch(["--selftest", name, "--edit", wid], "selftest:", settle=REFUSED_SETTLE)


@step(r"ワークフロー「([^」]+)」の編集画面を、場所「([^」]+)」を選んだ状態で開いて起動する")
def _(w, name, place):
    # 起動の引数には ID を渡す。シナリオには、利用者が画面で見る名前を書く
    w.mac_name = next(f["id"] for f in demo.flows() if f["name"] == name)
    cid = next(k for k, v in demo.conf()["slack"]["channels"].items() if v == place)
    w.mac_launch(["--edit", w.mac_name, "--edit-place", cid], "editor:")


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

@step(r"アプリは動き続けている")
def _(w):
    tail = "\n".join(w.mac_output().splitlines()[-15:])
    code = w.mac.poll()
    assert code is None, "アプリが終了しました（終了コード %s）。出力の終わり:\n%s" % (code, tail)
    want = "selftest: ok " + w.mac_name
    assert w.mac_result == want, "「%s」が出るはずが、%r でした。出力の終わり:\n%s" % (want, w.mac_result, tail)


@step(r"自己テストは「([^」]+)」を理由に断られ、アプリは動き続けている")
def _(w, reason):
    tail = "\n".join(w.mac_output().splitlines()[-15:])
    code = w.mac.poll()
    assert code is None, "アプリが終了しました（終了コード %s）。出力の終わり:\n%s" % (code, tail)
    want = "selftest: ng %s " % w.mac_name
    assert (w.mac_result or "").startswith(want) and reason in w.mac_result, \
        "「%s…%s…」が出るはずが、%r でした。出力の終わり:\n%s" % (want, reason, w.mac_result, tail)
    # 断ったと書きながら動かしていないか。自己テストと編集画面の「できた」の行が、1つも出ていないこと
    done = [x for x in w.mac_output().splitlines() if x.startswith(("selftest: ok", "editor: ok", "saved-lines:"))]
    assert not done, "断ったはずの操作が動いています: %r" % done


@step(r"保存先のワークフローのファイルは、起動の前と1文字も変わっていない")
def _(w):
    after = mac_saved(w)
    assert after == w.mac_before, "保存先の %s が書き換わりました。\n前: %s\n後: %s" % (
        wf.FILE, w.mac_before.decode("utf-8", "replace"), after.decode("utf-8", "replace"))


@step(r"保存された返信と投稿の文面は、どちらも (\d+) 行のまま")
def _(w, n):
    # アプリが、裏側から届いた保存後の定義の文面の行数を1行に書く（App.swift の selfTest）
    got = [x for x in w.mac_output().splitlines() if x.startswith("saved-lines:")]
    assert got == ["saved-lines: %s %s" % (n, n)], "保存された文面の行数の記録は %r でした" % got


@step(r"編集画面が開いていて、場所の選択肢が (\d+) つあり、(\d+) つが選ばれている")
def _(w, places, chosen):
    got = w.mac_editor()
    assert (got.get("places"), got.get("chosen")) == (places, chosen), "アプリの報告: %s" % w.mac_result


@step(r"保存してあるワークフローは (\d+) つのままで、中身も変わっていない")
def _(w, n):
    got = w.mac_editor()
    assert (got.get("workflows"), got.get("unchanged")) == (n, "true"), "アプリの報告: %s" % w.mac_result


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


# ---- 設定が残る（features/settings.feature）----
# ここからは、画面との会話役（Host）ごと動かす。保存先は一時フォルダ、キーチェーンは辞書に差し替える。

CHANNEL = "C0123ABCD"
OLD_TOKEN = "xoxp-old-0123456789"


def home(w, which="new"):
    """保存先（new）と、以前の名前の保存先（old）。最初に呼んだときに、環境とキーチェーンを差し替える。"""
    if not w.undo:
        def secret(name, service=config.SERVICE):
            return w.keychain.get((service, name), "")

        def set_secret(name, value):
            w.keychain[(config.SERVICE, name)] = value
        for p in (mock.patch.dict(os.environ, {"ANDOON_HOME": os.path.join(w.dir.name, "new"),
                                               "ANDOON_LEGACY_HOME": os.path.join(w.dir.name, "old")}),
                  mock.patch.object(config, "secret", secret), mock.patch.object(config, "set_secret", set_secret)):
            p.start()
            w.undo.append(p.stop)
    d = os.path.join(w.dir.name, which)
    os.makedirs(d, exist_ok=True)
    return d


def put(w, name, content, which="new"):
    with open(os.path.join(home(w, which), name), "w", encoding="utf-8") as f:
        f.write(content if isinstance(content, str) else json.dumps(content, ensure_ascii=False))


def launch(w, demo_mode=False):
    """入れ直しは、裏側を止めて、同じ保存先でもう一度起こすことにあたる。"""
    home(w)
    if w.host:
        w.store.db.close()
    w.host = host.Host(io.StringIO(), demo_mode)
    w._app, w.store = w.host.app, w.host.store
    stand_in(w)
    return w.host


def stand_in(w):
    """Slack への送り先を代役にする。本物には接続しない。設定を保存すると送り先が作り直されるので、そのあとにも呼ぶ。"""
    if not w.host.demo:
        w.host.app.sources = [w.slack]


def running(w):
    return w.host or launch(w)


def a_flow(name):
    return dict(wf.WORKFLOW, id="", name=name, trigger=dict(wf.TRIGGER, event="schedule"),
                steps=[dict(wf.STEP, type="notify", title=name)])


def form(w):
    return running(w).do("config_get", {})["config"]


@step(r"設定で、Slack のチャンネル「(.+)」を受け取るようにしてある")
def _(w, label):
    f = form(w)
    f["slack"]["channels"] = [{"key": CHANNEL, "value": label}]
    w.host.do("config_save", {"config": f, "secrets": {}})
    # 「「決済」に … から投稿が届く」のステップが、この名前で ID を引けるようにする
    w.ids[label], w.channels = CHANNEL, {CHANNEL: label}


@step(r"設定で、1日の費用の上限を (\d+) ドルにしてある")
def _(w, usd):
    f = form(w)
    f["budget"]["daily_usd"] = float(usd)
    w.host.do("config_save", {"config": f, "secrets": {}})


@step(r"ワークフロー「(.+)」を(?:作ってある|新しく作る)")
def _(w, name):
    running(w).do("wf_save", {"workflow": a_flow(name)})


@step(r"設定ファイルに、チャンネル「(.+)」と、知らない項目「(.+)」が書かれている")
def _(w, label, key):
    put(w, "config.json", {"slack": {"channels": {CHANNEL: label}}, key: True})


@step(r"設定ファイルに、チャンネル「(.+)」と、数字でない費用の上限「(.+)」が書かれている")
def _(w, label, value):
    put(w, "config.json", {"slack": {"channels": {CHANNEL: label}}, "budget": {"daily_usd": value}})


@step(r"設定ファイルが途中で切れている")
def _(w):
    put(w, "config.json", '{"slack": {"channels": {"%s": "決済"' % CHANNEL)


@step(r"ワークフローのファイルに、「(.+)」と、読めない定義「(.+)」が書かれている")
def _(w, name, broken):
    put(w, "workflows.json", [dict(a_flow(name), id="w-ok"),
                              dict(a_flow(broken), id="w-future", steps=[{"type": "まだない種類"}])])


@step(r"ワークフローのファイルが途中で切れている")
def _(w):
    put(w, "workflows.json", json.dumps([dict(a_flow("朝の知らせ"), id="w-ok")], ensure_ascii=False)[:-20])


@step(r"以前の名前の保存先に、チャンネル「(.+)」の設定とワークフロー「(.+)」がある")
def _(w, label, name):
    put(w, "config.json", {"slack": {"channels": {CHANNEL: label}}}, "old")
    put(w, "workflows.json", [dict(a_flow(name), id="w-old")], "old")


def fresh(w):
    """起動すると「引き継ぎは済み」の印が付く。印がまだない状態を作るステップは、起動より前でないと意味がない。"""
    assert w.host is None, "アプリを起動したあとでは、初回の起動の前の状態を作れません"


@step(r"まだ一度も起動していない保存先に、チャンネル「(.+)」の設定がある")
def _(w, label):
    fresh(w)
    put(w, "config.json", {"slack": {"channels": {CHANNEL: label}}})


@step(r"まだ一度も起動していない保存先に、ワークフロー「(.+)」がある")
def _(w, name):
    fresh(w)
    put(w, "workflows.json", [dict(a_flow(name), id="w-now")])


@step(r"以前の名前のキーチェーンに Slack のトークンがある")
def _(w):
    home(w)
    w.keychain[("mimawari", "slack")] = OLD_TOKEN


@step(r"アプリを起動する")
def _(w):
    launch(w)


@step(r"アプリを入れ直して起動する")
def _(w):
    launch(w)


@step(r"設定画面でそのまま保存する")
def _(w):
    w.host.do("config_save", {"config": form(w), "secrets": {}})


@step(r"ワークフロー「(.+)」を停止にする")
def _(w, name):
    wid = [x["id"] for x in w.host.app.flows if x["name"] == name][0]
    w.host.do("wf_toggle", {"id": wid, "on": False})


@step(r"設定の保存が、書き込みの途中で失敗する")
def _(w):
    f = form(w)
    f["slack"]["channels"] = []

    def half(obj, fp, **k):
        fp.write('{"slack": {"chan')
        raise OSError("ディスクがいっぱいです")
    with mock.patch.object(config.json, "dump", half):
        try:
            w.host.do("config_save", {"config": f, "secrets": {}})
        except OSError:
            return
    raise AssertionError("保存が失敗しませんでした")


@step(r"見本で試してから、ふつうに起動し直す")
def _(w):
    demo_host = launch(w, demo_mode=True)
    try:
        demo_host.do("config_save", {"config": form(w), "secrets": {}})
    except ValueError:
        pass  # 見本では保存を断る
    demo_host.do("wf_toggle", {"id": demo_host.app.flows[0]["id"], "on": False})
    launch(w)


def channels(w):
    return list(w.host.do("config_get", {})["config"]["slack"]["channels"][n]["value"]
                for n in range(len(w.host.c["slack"]["channels"])))


@step(r"受け取るチャンネルに「(.+)」がある")
def _(w, label):
    assert label in channels(w), "受け取るチャンネルは %r でした" % channels(w)


@step(r"受け取るチャンネルに「(.+)」はない")
def _(w, label):
    assert label not in channels(w), "受け取るチャンネルは %r でした" % channels(w)


@step(r"1日の費用の上限は (\d+) ドル")
def _(w, usd):
    got = w.host.c["budget"]["daily_usd"]
    assert got == float(usd), "上限は %r ドルでした" % got


@step(r"ワークフロー「(.+)」がある")
def _(w, name):
    got = [x["name"] for x in w.host.app.state()["workflows"]]
    assert name in got, "ワークフローは %r でした" % got


@step(r"ワークフロー「(.+)」はない")
def _(w, name):
    got = [x["name"] for x in w.host.app.state()["workflows"]]
    assert name not in got, "ワークフローは %r でした" % got


@step(r"エラーは出ていない")
def _(w):
    errors = w.host.app.state()["errors"]
    assert not errors, "出ているエラーは %r でした" % errors


@step(r"「(.+)」に「(.+)」が残っている")
def _(w, name, text):
    p = os.path.join(home(w), name)
    assert os.path.exists(p), "%s がありません" % name
    with open(p, encoding="utf-8") as f:
        assert text in f.read(), "%s に含まれていませんでした" % name


@step(r"記録に「(.+)」が残っている")
def _(w, text):
    got = [r["text"] for r in w.store.q("SELECT text FROM log")]
    assert any(text in t for t in got), "記録は %r でした" % got


@step(r"以前の名前の保存先は、そのまま残っている")
def _(w):
    for name in ("config.json", "workflows.json"):
        assert os.path.exists(os.path.join(home(w, "old"), name)), "以前の %s がなくなりました" % name


@step(r"「(.+)」のトークンは登録済み")
def _(w, name):
    saved = w.host.do("config_get", {})["saved"]
    assert saved[name], "登録済みは %r でした" % saved


@step(r"保存先のどのファイルにも、トークンの値は書かれていない")
def _(w):
    for folder, _dirs, names in os.walk(home(w)):
        for name in names:
            with open(os.path.join(folder, name), "rb") as f:
                assert OLD_TOKEN.encode() not in f.read(), "%s にトークンが書かれていました" % name


# ---- 送る文面の改行（features/message.feature）----
# 画面と同じく、選択肢（wf_meta）のひな形から定義を作り、保存の口（wf_save）を通す。定義を直接は書き込まない。

LINES = r"((?:「[^」]*」)+)の (\d+) 行"


def lines(quoted, n):
    """「1行目」「」「3行目」の形を、改行でつないだ文面にする。行数は、書き間違いに気づくために確かめる。"""
    got = re.findall(r"「([^」]*)」", quoted)
    assert len(got) == int(n), "シナリオの行数が合いません: %r" % got
    return "\n".join(got)


def shown(text):
    return "%r（%d 行）" % (text, text.count("\n") + 1)


def wire(obj):
    """画面と裏側は JSON の1行で会話するので、同じ形に直してから渡す。"""
    return json.loads(json.dumps(obj, ensure_ascii=False))


def step_key(w, label):
    hit = [s for s in running(w).do("wf_meta", {})["catalog"]["steps"] if s["label"] == label]
    assert hit, "その名前の「やること」はありません: %s" % label
    return hit[0]["key"]


def save_flow(w, flow):
    w.saved = running(w).do("wf_save", {"workflow": wire(flow)})["workflow"]
    stand_in(w)


@step(r"設定で、届いた投稿を待たずにすぐ扱うようにしてある")
def _(w):
    f = form(w)
    f.update(gather_seconds=0, work_hours=ALL_DAY["work_hours"], workdays=ALL_DAY["workdays"])
    w.host.do("config_save", {"config": f, "secrets": {}})


@step(r"「([^」]+)」の文面を" + LINES + r"にして、ワークフロー「([^」]+)」を保存する")
def _(w, label, quoted, n, name):
    catalog = running(w).do("wf_meta", {})["catalog"]
    st = dict([s for s in catalog["steps"] if s["key"] == step_key(w, label)][0]["blank"], text=lines(quoted, n))
    if st["type"] == "slack_post":
        st["channel"] = catalog["channels"][0]["key"]
    save_flow(w, dict(catalog["blank"], name=name, trigger=dict(catalog["blank"]["trigger"], when=[]), steps=[st]))


@step(r"そのワークフローの「実行前に確認する」をオフにして、保存し直す")
def _(w):
    # 編集画面で開き直したときと同じく、保存してある定義を元にする
    flow = [x for x in w.host.app.state()["workflows"] if x["id"] == w.saved["id"]][0]
    save_flow(w, dict(flow, steps=[dict(s, confirm=False) for s in flow["steps"]]))


@step(r"確認待ちを、内容を変えずに実行する")
def _(w):
    run = [r for r in w.host.app.state()["runs"] if r["state"] == "waiting"][0]
    w.host.do("run", wire({"id": run["id"], "act": "approve", "text": run["pending"]}))
    w.drain()


@step(r"ワークフロー「([^」]+)」の「([^」]+)」の文面は" + LINES)
def _(w, name, label, quoted, n):
    flows = [x for x in wire(w.host.app.state()["workflows"]) if x["name"] == name]
    assert flows, "ワークフロー「%s」がありません" % name
    got = [s["text"] for s in flows[0]["steps"] if s["type"] == step_key(w, label)]
    assert got == [lines(quoted, n)], "文面は %s でした" % "、".join(shown(t) for t in got)


@step(r"確認待ちの内容は" + LINES)
def _(w, quoted, n):
    got = [r["pending"] for r in wire(w.host.app.state()["runs"]) if r["state"] == "waiting"]
    assert got == [lines(quoted, n)], "確認待ちの内容は %s でした" % "、".join(shown(t) for t in got)


@step(r"Slack に送られた文面は" + LINES)
def _(w, quoted, n):
    got = [t for _where, t in w.slack.sent]
    assert got == [lines(quoted, n)], "送られた文面は %s でした" % ("、".join(shown(t) for t in got) or "ありません")
