"""シナリオのステップの定義。アプリは、外のサービスと Claude を代役に差し替えて動かす。"""
import contextlib
import copy
import io
import json
import os
import re
import sqlite3
import subprocess
import tempfile
import threading
import time
from datetime import datetime
from unittest import mock

from bdd import step
from test_app import ALL_DAY, FakeEngine, FakeSource, item

from andoon import config, core, demo, engine, host, sources
from andoon import workflows as wf
from andoon.store import Store

STATES = {"queued": "順番待ち", "running": "実行中", "waiting": "確認待ち", "done": "完了",
          "stopped": "途中で終了", "cancelled": "取りやめ", "failed": "失敗"}


class World:
    """シナリオ1つ分の世界。「前提」で組み立て、最初の「もし」でアプリを起こす。"""

    def __init__(self):
        self.dir = tempfile.TemporaryDirectory()
        self.flows, self.conf, self.engine, self.slack = [], dict(ALL_DAY), FakeEngine(), FakeSource()
        self.jira = FakeSource("atlassian")
        self.notified, self.refused, self._app, self.n = [], None, None, 0
        self.mac, self.mac_log, self.mac_result, self.mac_home = None, None, None, None
        # 表示名 → ID。ids は設定にないチャンネルも含む（定義にだけ書かれた場所を表すため）
        self.channels, self.ids = {"C1": "dev"}, {"dev": "C1"}
        self.host, self.undo, self.keychain = None, [], {}
        self.skew = 0  # 進めた時計の秒数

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
            self._app = core.App(c, self.store, self.engine, [self.slack, self.jira], self.flows,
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

    def later(self, minutes):
        """時計を進める。アプリは time.time() で時刻を見るので、そこだけをずらす（本当には待たない）。"""
        if not self.skew:
            real = time.time
            clock = mock.patch("time.time", lambda: real() + self.skew)
            clock.start()
            self.undo.append(clock.stop)
        self.skew += minutes * 60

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


# ひな形にない組み合わせは、空のワークフローに「やること」を1つずつ、行う順に足して作る

@step(r"(Slack の投稿で|決まった時刻に)動くワークフローが(有効|停止中)")
def _(w, trigger, state):
    event = {"Slack の投稿で": "slack.message", "決まった時刻に": "schedule"}[trigger]
    w.flows.append(dict(wf.WORKFLOW, id="w%d" % len(w.flows), name=trigger + "動くワークフロー", enabled=state == "有効",
                        trigger=dict(wf.TRIGGER, event=event), steps=[]))


@step(r"自分で始めるワークフローが(有効|停止中)")
def _(w, state):
    w.flows.append(dict(wf.WORKFLOW, id="w%d" % len(w.flows), name="自分で始めるワークフロー", enabled=state == "有効",
                        trigger=dict(wf.TRIGGER, event="manual"), steps=[]))


def add_step(w, kind, **fields):
    w.flows[-1]["steps"].append(dict(wf.STEP, type=kind, **fields))


@step(r"そのワークフローは「([^」]+)」と知らせる")
def _(w, title):
    add_step(w, "notify", title=title)


@step(r"そのワークフローは Claude に「([^」]+)」と依頼する")
def _(w, prompt):
    add_step(w, "claude", prompt=prompt)


@step(r"そのワークフローは「([^」]+)」と返信する（確認(あり|なし)）")
def _(w, text, confirm):
    add_step(w, "reply", text=text, confirm=confirm == "あり")


@step(r"そのワークフローは「([^」]+)」に「([^」]+)」と投稿する（確認(あり|なし)）")
def _(w, channel, text, confirm):
    add_step(w, "slack_post", channel=w.cid(channel), text=text, confirm=confirm == "あり")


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


@step(r"そのワークフローは、知らせたあとに確認なしで「(.+)」と返信する")
def _(w, text):
    w.flows[-1]["steps"].append(dict(wf.STEP, type="reply", text=text, confirm=False))


@step(r"いまは勤務時間外")
def _(w):
    w.conf.update(work_hours=["00:00", "00:01"], workdays=[])


@step(r"届いた投稿は (\d+) 秒まとめてから扱う")
def _(w, seconds):
    w.conf.update(gather_seconds=int(seconds))


@step(r"Claude は「(.+)」と答える")
def _(w, text):
    w.engine.text = text


@step(r"Claude の返事には (\d+) 分かかる")
def _(w, minutes):
    ask = w.engine.ask

    def slow(*args, **kwargs):
        w.later(int(minutes))
        return ask(*args, **kwargs)
    w.engine.ask = slow


@step(r"今日の費用は、1日の上限に達している")
def _(w):
    b = w.app.c["budget"]
    w.app.store.reserve("前の分", b["daily_usd"], b["daily_usd"], b["monthly_usd"])
    # 上限を見るのは本物の Claude の呼び出し口。上限で断るので、Claude Code は起動しない
    w.app.engine = engine.Claude(w.app.c, w.app.store, w.dir.name)


@step(r"Claude は対応不要と判断する")
def _(w):
    w.engine.needed = False


@step(r"Slack への送信は失敗する")
def _(w):
    w.slack.fail = True


@step(r"設定で、読ませてよいフォルダ((?:「[^」]+」)+)を登録してある")
def _(w, names):
    for name in re.findall(r"「([^」]+)」", names):
        path = os.path.join(w.dir.name, "work", name)
        os.makedirs(path)
        w.conf.setdefault("work_folders", {})[name] = path


# 画面に出る権限の名前 → 定義に書く値
ACCESS = {label: key for key, label in wf.ACCESS.items()}


@step(r"Slack の投稿で Claude を呼ぶワークフローが有効")
def _(w):
    w.flows.append({"name": "Claude を呼ぶ", "trigger": {"event": "slack.message"}, "steps": []})


@step(r"Claude への依頼「([^」]+)」を足す（(?:権限「([^」]+)」)?(?:、フォルダ「([^」]+)」)?(?:、モデル「([^」]+)」)?(?:、コネクタ「([^」]+)」)?(?:指定なし)?）")
def _(w, prompt, access, folder, model, connectors):
    # シナリオに書いた欄だけを入れ、残りは定義の検査（normalize）に埋めさせる。「指定なし」の初期値も本物を確かめるため
    given = {"access": access and ACCESS[access], "folder": folder, "model": model, "connectors": connectors}
    st = dict({"type": "claude", "prompt": prompt}, **{k: v for k, v in given.items() if v})
    w.flows[-1] = wf.normalize(dict(w.flows[-1], steps=w.flows[-1]["steps"] + [st]), None, strict=False)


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


@step(r"設定画面で、登録済みのトークンの目のボタンを押して表示し、(もう一度押す|そのまま待つ|別の画面へ移る)")
def _(w, then):
    # 見本データなので、表示されるのは作りものの値。アプリは項目の名前だけを標準エラーに書く
    name = {"もう一度押す": "secret-toggle", "そのまま待つ": "secret-timeout", "別の画面へ移る": "secret-leave"}[then]
    w.mac_selftest(name, timeout=120 if name == "secret-timeout" else 60)


@step(r"設定画面を開いたあとで裏側が止まり、設定を読み直す")
def _(w):
    w.mac_selftest("settings-load-failure")


@step(r"設定画面を開いたあとで裏側が止まり、読み込めなかった画面で「もう一度読み込む」を押す")
def _(w):
    w.mac_selftest("settings-load-retry")


@step(r"ワークフロー「([^」]+)」の編集画面を、場所「([^」]+)」を選んだ状態で開いて起動する")
def _(w, name, place):
    # 起動の引数には ID を渡す。シナリオには、利用者が画面で見る名前を書く
    w.mac_name = next(f["id"] for f in demo.flows() if f["name"] == name)
    cid = next(k for k, v in demo.conf()["slack"]["channels"].items() if v == place)
    w.mac_launch(["--edit", w.mac_name, "--edit-place", cid], "editor:")


@step(r"ワークフロー「([^」]+)」の編集画面を、場所の選択肢が1つもない状態で開いて起動する")
def _(w, name):
    w.mac_name = next(f["id"] for f in demo.flows() if f["name"] == name)
    w.mac_launch(["--edit", w.mac_name, "--edit-no-places"], "editor:")


@step(r"ワークフローを新しく作り、種類で「自分宛て」のあとに「すべての投稿」を選んで、「保存」を押す")
def _(w):
    w.mac_selftest("editor-kinds-all")


@step(r"ワークフローを新しく作り、種類で「すべての投稿」のあとに「自分が参加中のスレッド」を選んで、「保存」を押す")
def _(w):
    w.mac_selftest("editor-kinds-one")


@step(r"ワークフロー「Slack で自分宛て → 返信案を用意」を編集画面で開き、何も変えずに「保存」を押す")
def _(w):
    w.mac_selftest("editor-kinds-keep")


@step(r"場所「(?:決済チーム|PAY)」(?:と種類)?を選んだ (Slack|Jira) のワークフローを編集画面で開き、きっかけを「[^」]+」に切り替えて、「保存」を押す")
def _(w, service):
    # 場所と切り替え先は、アプリの自己テスト（App.swift の selfTest）が決めている。切り替わった先は「きっかけは」のステップで確かめる
    w.mac_selftest({"Slack": "editor-switch-service", "Jira": "editor-switch-jira"}[service])


@step(r"自分で始めるワークフローを編集画面で作り、一覧の「実行」に「来週の会議の案内を作る」と入れて、「始める」を続けて2回押す")
def _(w):
    w.mac_selftest("manual-start")


@step(r"自分で始めるワークフローを編集画面で作り、一覧の「実行」に上限より 12 字多い文章を入れて、「始める」を押す")
def _(w):
    w.mac_selftest("manual-start-over")


@step(r"ワークフローを新しく作り、「この言葉を含むときだけ」に入力し、別の画面へ移って戻ってから、「保存」を押す")
def _(w):
    w.mac_selftest("editor-words-return")


@step(r"ワークフローを新しく作り、「この言葉を含むときだけ」に区切りと空白のある言葉を1文字ずつ入れ、先頭に「緊急、」を書き足す")
def _(w):
    w.mac_selftest("editor-words-typing")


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


@step(r"(\d+) 分たってから勤務時間になる")
def _(w, minutes):
    w.later(int(minutes))
    # 設定を読み直すのではなく、動いているアプリの勤務時間の判定だけを変える
    w.app.c.update(workdays=list(range(7)), _start=0, _end=24 * 60)
    w.drain()


@step(r"休止し、(\d+) 分たってから再開する")
def _(w, minutes):
    w.app.store.set("paused", True)  # 画面の「休止」と同じ（host の pause）
    w.drain()
    w.later(int(minutes))
    w.app.store.set("paused", False)
    w.drain()


@step(r"Mac がスリープし、(\d+) 分たってから戻る")
def _(w, minutes):
    # スリープ中はアプリが止まり、戻ると時計だけが進んでいる
    w.later(int(minutes))
    w.drain()


def begin(w, text, key=None):
    """一覧の「実行」を開き、文章を入れて「始める」を押す。key は、画面が「実行」を開くたびに作る番号。"""
    w.n += 1
    try:
        w.app.begin(w.flows[-1], text, key or "key-%d" % w.n)
    except ValueError as e:
        w.refused = str(e)
    w.drain()


@step(r"「([^」]+)」と入れて、そのワークフローを始める")
def _(w, text):
    begin(w, text)


@step(r"「([^」]+)」と入れて、「始める」を続けて2回押す")
def _(w, text):
    begin(w, text, "key-same")
    begin(w, text, "key-same")


@step(r"「([^」]+)」と入れて「始める」を押すが、保存先の空きがなくて途中で失敗する")
def _(w, text):
    insert = w.app.store.insert

    def full(sql, *a):
        if "INTO runs" in sql:  # 出来事は書けて、実行待ちに入れる所で空きがなくなる
            raise sqlite3.OperationalError("database or disk is full")
        return insert(sql, *a)
    with mock.patch.object(w.app.store, "insert", full):
        try:
            begin(w, text, "key-same")
        except sqlite3.OperationalError:
            w.typed = text
            return
    raise AssertionError("始める途中で失敗しませんでした")


@step(r"空きを作ってから、同じ画面で「始める」を続けて2回押す")
def _(w):
    begin(w, w.typed, "key-same")
    begin(w, w.typed, "key-same")


@step(r"空白だけを入れて、そのワークフローを始める")
def _(w):
    begin(w, " 　\n")


@step(r"(\d+) 字の文章を入れて、そのワークフローを始める")
def _(w, n):
    begin(w, "あ" * int(n))


@step(r"休止してから、「([^」]+)」と入れて、そのワークフローを始める")
def _(w, text):
    w.app.store.set("paused", True)
    begin(w, text)


@step(r"そのワークフローを保存しようとする")
def _(w):
    try:
        wf.normalize(w.flows[-1], w.app.c)
    except wf.WorkflowError as e:
        w.refused = str(e)


@step(r"Slack から「([^」]+)」での (\S+) の投稿「(.+)」が届く")
def _(w, channel, sender, text):
    w.receive(channel, sender, text)


@step(r"Slack から「([^」]+)」に、(\S+) の、「(.+)」のあとに空白のない字が (\d+) 万字続く投稿が届く")
def _(w, channel, sender, head, n):
    text = head + "a" * (int(n) * 10000)
    began = time.perf_counter()
    w.receive(channel, sender, text)
    w.took = time.perf_counter() - began


@step(r"Slack から「([^」]+)」に、(\S+) の、「(.+)」で始まり、読む上限をまたぐ所に「(.+)」がある投稿が届く")
def _(w, channel, sender, head, secret):
    # 伏せると短くなる前置き（秘密鍵）を置く。こうすると、上限の近くの字が、保存される先頭の部分に入ってくる
    key = "-----BEGIN PRIVATE KEY-----\n%s\n-----END PRIVATE KEY-----\n"
    room = sources.SCAN_MAX - len(secret) // 2 - len("【新着】%s: %s\n" % (sender, head))
    text = "%s\n%s%s のあとも文が続きます" % (head, key % ("A" * (room - len(key % ""))), secret)
    w.receive(channel, sender, text)
    body = "【新着】%s: %s" % (sender, text)
    at = body.index(secret)
    assert at < sources.SCAN_MAX < at + len(secret), "秘匿情報が上限をまたいでいません（%d 字目から）" % at


def at_cut(secret, limit):
    """limit 字で切ると、秘匿情報の先頭の 9 字だけが残る文章。"""
    return "引き継ぎです。".ljust(limit - 10, "あ") + " " + secret + " のあとも文が続きます"


def fetched(w, source, answers):
    """本物の受信側（sources）に、代役の応答を読ませて届ける。answers は (URL の一部, 応答) を、先に当てる順に並べたもの。"""
    def fake(method, url, headers, data=None):
        return next(body for part, body in answers if part in url)
    with mock.patch.object(sources, "http_json", fake):
        for items, closed, _ in source.fetch():
            w.app.take(items, closed)
    w.drain()


@step(r"Slack の「([^」]+)」のスレッドに自分宛ての投稿が届き、前の会話の切れ目に「(.+)」と「(.+)」がある")
def _(w, channel, a, b):
    now = time.time()
    thread = [{"ts": "%f" % (now - 30 + n), "user": "U1", "text": at_cut(s, sources.CONTEXT_MAX)} for n, s in enumerate((a, b))]
    ev = {"type": "message", "channel": w.cid(channel), "user": "U2", "text": "<@ME> お願いします", "ts": "%f" % now,
          "thread_ts": thread[0]["ts"]}

    def fake(method, url, headers, data=None):
        if "auth.test" in url:
            return {"ok": True, "user_id": "ME", "url": "https://t.slack.com/"}
        if "users.info" in url:
            return {"ok": True, "user": {"profile": {"display_name": "佐藤"}}}
        return {"ok": True, "messages": thread + [ev]}
    with mock.patch.object(sources, "http_json", fake):
        items, closed = sources.Slack(w.app.c["slack"], "x", w.app.store).on_message(ev)
    w.app.take(items, closed)
    w.drain()


@step(r"Jira の課題が更新され、コメントと説明の切れ目に「(.+)」と「(.+)」がある")
def _(w, a, b):
    comments = [{"author": {"accountId": "A", "displayName": "佐藤"}, "updated": "x", "body": at_cut(s, sources.JIRA_MAX)} for s in (a, b)]
    issue = {"key": "PAY-1", "fields": {"summary": "直す", "updated": datetime.now().astimezone().isoformat(), "status": {"name": "進行中"},
                                        "description": at_cut(b, sources.JIRA_MAX), "comment": {"comments": comments}}}
    conf = dict(config.DEFAULTS["atlassian"], site="https://a.atlassian.net", email="e", jira_projects=["PAY"])
    fetched(w, sources.Atlassian(conf, "t", w.app.store),
            [("myself", {"accountId": "ME"}), ("duedate+%3C%3D", {"issues": []}), ("search/jql", {"issues": [issue]})])


@step(r"GitHub のレビュー依頼が届き、本文とコメントの切れ目に「(.+)」と「(.+)」がある")
def _(w, a, b):
    api = "https://api.github.com/repos/o/r/"
    note = {"id": "1", "reason": "review_requested", "updated_at": datetime.now().astimezone().isoformat(),
            "subject": {"title": "直す", "type": "PullRequest", "url": api + "pulls/7", "latest_comment_url": api + "issues/comments/9"}}
    fetched(w, sources.GitHub({"repos": ["o/r"]}, "t", w.app.store),
            [("/user", {"login": "me"}), ("/notifications", [note]),
             ("/pulls/7", {"number": 7, "body": at_cut(a, sources.GITHUB_MAX), "user": {"login": "sato"}}),
             ("/comments/9", {"body": at_cut(b, sources.GITHUB_MAX), "user": {"login": "sato"}})])


@step(r"「([^」]+)」をきっかけに、Claude に聞いてから「([^」]+)」と知らせるワークフローが有効")
def _(w, label, title):
    event = next(k for k, v in wf.EVENTS.items() if v[0] == label)
    w.flows.append(dict(wf.WORKFLOW, id="w-from", name="相手を知らせる", trigger=dict(wf.TRIGGER, event=event), steps=[
        dict(wf.STEP, type="claude", prompt="要点をまとめてください"), dict(wf.STEP, type="notify", title=title, text="{{title}} {{body}}")]))


@step(r"自分の GitHub のアカウント名は「(.+)」")
def _(w, name):
    w.my_login = name


@step(r"自分の表示名は「(.+)」")
def _(w, name):
    w.my_name = name


@step(r"表示名が「(.+)」の人から、(Slack の自分宛ての投稿|Jira のコメント|Confluence のメンション|GitHub のレビュー依頼)が届く")
def act(w, name, what, uid="A"):
    """相手の名前は、送り主のほかに、前の会話の発言者、文中のメンション、担当者、個人スペースの名前としても現れる。全部に入れる。

    uid は Jira と Confluence で操作した人の ID。"ME" なら自分。
    """
    now = datetime.now().astimezone().isoformat()
    person = {"accountId": uid, "displayName": name}
    myself = {"accountId": "ME", "displayName": getattr(w, "my_name", "自分")}
    conf = dict(config.DEFAULTS["atlassian"], site="https://a.atlassian.net", email="e")
    if what.startswith("Slack"):
        t = time.time()
        first = {"ts": "%f" % (t - 30), "user": "U1", "text": "確認中です"}
        ev = {"type": "message", "channel": "C1", "user": "U1", "text": "<@ME> <@U1> です", "ts": "%f" % t, "thread_ts": first["ts"]}

        def fake(method, url, headers, data=None):
            if "auth.test" in url:
                return {"ok": True, "user_id": "ME", "url": "https://t.slack.com/"}
            if "users.info" in url:
                return {"ok": True, "user": {"profile": {"display_name": "自分" if "user=ME" in url else name}}}
            return {"ok": True, "messages": [first, ev]}
        with mock.patch.object(sources, "http_json", fake):
            items, closed = sources.Slack(w.app.c["slack"], "x", w.app.store).on_message(ev)
        w.app.take(items, closed)
        w.drain()
    elif what.startswith("Jira"):
        body = {"type": "paragraph", "content": [{"type": "mention", "attrs": {"text": "@" + name}}, {"type": "text", "text": " へ"}]}
        # コメントの時刻を課題の更新の時刻とそろえる。違うと、コメントのあとにほかの更新があったことになる
        issue = {"key": "PAY-1", "fields": {"summary": "直す", "updated": now, "status": {"name": "進行中"}, "assignee": person,
                                            "comment": {"comments": [{"author": person, "updated": now, "body": body}]}}}
        fetched(w, sources.Atlassian(dict(conf, jira_projects=["PAY"]), "t", w.app.store),
                [("myself", myself), ("duedate+%3C%3D", {"issues": []}), ("search/jql", {"issues": [issue]})])
    elif what.startswith("Confluence"):
        page = {"id": 1, "title": "%s の手順" % name, "version": {"number": 2, "when": now, "by": person}, "space": {"key": "DEV", "name": name},
                "body": {"view": {"value": "<p>%s さんへ</p>" % name}}, "_links": {"webui": "/spaces/DEV/pages/1"}}
        fetched(w, sources.Atlassian(dict(conf, confluence_spaces=["DEV"]), "t", w.app.store),
                [("myself", myself), ("content/search", {"results": [page]})])
    else:
        api = "https://api.github.com/repos/o/r/"
        note = {"id": "1", "reason": "review_requested", "updated_at": now,
                "subject": {"title": "直す", "type": "PullRequest", "url": api + "pulls/7", "latest_comment_url": api + "issues/comments/9"}}
        fetched(w, sources.GitHub({"repos": ["o/r"]}, "t", w.app.store),
                [("/user", {"login": getattr(w, "my_login", "me")}), ("/notifications", [note]),
                 ("/pulls/7", {"number": 7, "body": "説明", "user": {"login": name}}),
                 ("/comments/9", {"body": "見てください", "user": {"login": name}})])


@step(r"自分が、表示名「(.+)」で、(Jira にコメントする|Confluence のページを更新する)")
def _(w, name, what):
    act(w, name, {"Jira": "Jira のコメント", "Confluence": "Confluence のメンション"}[what.split(" ")[0]], uid="ME")


@step(r"Jira の課題「(\S+) (.+)」の期限が近づく")
def _(w, key, summary):
    project = key.rsplit("-", 1)[0]
    due = time.strftime("%Y-%m-%d", time.localtime(time.time() + 86400))
    # 期限の出来事には、起きた時刻がない（sources.Atlassian._jira が at を入れない）
    it = item(uid="jira-due:" + key, version=due + ":soon", source="jira", kind="jira.due", tags=("soon",),
              place_id=project, place=project, sender="", title="%s %s" % (key, summary), body="期限は " + due,
              meta={"why": "期限が近い", "issue": key, "due": due})
    it["at"] = None
    w.app.take([it], [])
    w.drain()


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


@step(r"設定画面は、(読み込めなかったことを出していて、「保存」は押せない|設定の中身を出していて、「保存」が押せる)")
def _(w, want):
    # アプリが、描かれた画面の種類と、「保存」が押せるかを、変わるたびに1行書く（App.swift の settingsTest）。最後の行がいまの画面
    got = [x for x in w.mac_output().splitlines() if x.startswith("settings: ")]
    line = "settings: failed savable=false" if want.startswith("読み込めなかった") else "settings: ready savable=true"
    assert got and got[-1] == line, "「%s」のはずが、設定画面の記録は %r でした" % (line, got)


@step(r"保存された返信と投稿の文面は、どちらも (\d+) 行のまま")
def _(w, n):
    # アプリが、裏側から届いた保存後の定義の文面の行数を1行に書く（App.swift の selfTest）
    got = [x for x in w.mac_output().splitlines() if x.startswith("saved-lines:")]
    assert got == ["saved-lines: %s %s" % (n, n)], "保存された文面の行数の記録は %r でした" % got


def saved_kinds(w):
    # アプリが、裏側から届いた保存後の定義の種類を1行に書く（App.swift の selfTest）
    got = [x for x in w.mac_output().splitlines() if x.startswith("saved-kinds:")]
    assert len(got) == 1, "保存された種類の記録は %r でした" % got
    return got[0].split()[1:]


@step(r"保存された定義の種類は、何も選んでいない状態")
def _(w):
    assert saved_kinds(w) == [], "保存された種類: %r" % saved_kinds(w)


@step(r"保存された定義の種類は((?:「[^」]+」)+)")
def _(w, labels):
    keys = {v: k for k, v in wf.EVENTS["slack.message"][1].items()}
    want = [keys[x] for x in re.findall(r"「([^」]+)」", labels)]
    assert saved_kinds(w) == want, "保存された種類は %r、期待は %r" % (saved_kinds(w), want)


def saved_line(w, name):
    # アプリが、裏側から届いた保存後の定義を1行に書く（App.swift の switchTest）
    got = [x for x in w.mac_output().splitlines() if x.startswith(name + ":")]
    assert len(got) == 1, "「%s」の記録は %r でした" % (name, got)
    return got[0].split()[1:]


@step(r"保存された定義のきっかけは「([^」]+)」")
def _(w, label):
    got = saved_line(w, "saved-event")
    assert [wf.EVENTS[x][0] for x in got] == [label], "保存されたきっかけは %r でした" % got


@step(r"保存された定義の場所は(?:、何も選んでいない状態|「([^」]+)」)")
def _(w, place):
    got = saved_line(w, "saved-places")
    assert got == ([place] if place else []), "保存された場所は %r でした" % got


@step(r"保存された定義に、「([^」]+)」で選べない種類はない")
def _(w, label):
    kinds = next(k for name, k in wf.EVENTS.values() if name == label)
    assert not set(saved_kinds(w)) - set(kinds), "保存された種類は %r でした" % saved_kinds(w)


@step(r"「すべて」が対象になったことが、保存の前に画面に出ている")
def _(w):
    assert saved_line(w, "widened-shown") == ["true"], "画面に出ていません。アプリの報告: %s" % w.mac_result


@step(r"そのワークフローが動いたのは (\d+) 回で、知らせの本文は「(.+)」")
def _(w, n, text):
    got = mac_line(w, "manual-runs"), mac_line(w, "manual-notices")
    assert got == (n, text), "動いた回数と知らせの本文は %r でした" % (got,)


@step(r"そのワークフローは動かず、「(.+)」と出ている")
def _(w, note):
    got = mac_line(w, "manual-runs"), mac_line(w, "manual-count")
    assert got == ("0", note), "動いた回数と、画面に出た字数は %r でした" % (got,)


def mac_line(w, name):
    """アプリが標準エラーに書いた「名前: 値」の行の値。空白も確かめるので、値は削らずに返す。"""
    got = [x[len(name) + 2:] for x in w.mac_output().split("\n") if x.startswith(name + ": ")]
    assert len(got) == 1, "「%s」の記録は %r でした" % (name, got)
    return got[0]


@step(r"戻ったときの「この言葉を含むときだけ」は「(.*)」")
def _(w, text):
    got = mac_line(w, "words-back")
    assert got == text, "戻ったときの入力は「%s」でした" % got


@step(r"保存された定義の含む言葉は((?:「[^」]+」)+)")
def _(w, words):
    got = mac_line(w, "saved-words").split("|")
    assert got == re.findall(r"「([^」]+)」", words), "保存された含む言葉は %r でした" % got


@step(r"入力欄の文字は「(.+)」で、カーソルは先頭から (\d+) 文字目の後ろ")
def _(w, text, at):
    got = mac_line(w, "words-typed").split("|", 1)
    assert got == [at, text], "カーソルの位置と入力欄の文字は %r でした" % got


@step(r"編集画面が開いていて、場所の選択肢はなく、設定の案内が出ている")
def _(w):
    got = w.mac_editor()
    assert (got.get("places"), got.get("hint")) == ("0", "true"), "アプリの報告: %s" % w.mac_result


@step(r"表示は (\d+) 秒ほどで隠れている")
def _(w, n):
    got = [x.split()[-1] for x in w.mac_output().splitlines() if x.startswith("secret-hidden-after:")]
    assert len(got) == 1 and int(n) - 2 <= int(got[0]) <= int(n) + 5, "隠れるまでの秒数の記録は %r でした" % got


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


@step(r"確認待ちの理由は「(.+)」")
def _(w, why):
    # 送信に失敗しても確認待ちになる。止めた理由まで見ないと、守りが働いたのか、たまたま送れなかったのか分からない
    got = [(r["note"], r["error"]) for r in w.app.state()["runs"] if r["state"] == "waiting"]
    assert got == [(why + "、実行前に止めています", None)], "確認待ちの理由とエラーは %r でした" % got


@step(r"Jira への送信は (\d+) 回")
def _(w, n):
    assert len(w.jira.sent) == int(n), "送信は %d 回でした: %r" % (len(w.jira.sent), w.jira.sent)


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


def quoted(text):
    return re.findall(r"「([^」]+)」", text)


def manual_kind(w, label):
    return next((e for e in wf.catalog(w.app.c)["events"] if e["label"] == label), None)


@step(r"きっかけの選択肢に「([^」]+)」がある")
def _(w, label):
    assert manual_kind(w, label), "選択肢は %r でした" % [e["label"] for e in wf.catalog(w.app.c)["events"]]


@step(r"「([^」]+)」で使えるやることは((?:「[^」]+」)+)")
def _(w, label, names):
    got = [wf.STEPS[k] for k in manual_kind(w, label)["steps"]]
    assert got == quoted(names), "使えるやることは %r でした" % got


@step(r"「([^」]+)」で差し込める言葉は((?:「[^」]+」)+)")
def _(w, label, names):
    got = manual_kind(w, label)["vars"]
    assert got == quoted(names), "差し込める言葉は %r でした" % got


@step(r"知らせの題名は「(.+)」")
def _(w, title):
    got = [n["title"] for n in w.app.state()["notices"]]
    assert got == [title], "知らせの題名は %r でした" % got


@step(r"Claude に渡した資料に「(.+)」がある")
def _(w, text):
    data = w.engine.calls[0]["prompt"].split("<data>", 1)[1].split("</data>", 1)[0]
    assert text in data, "資料は %r でした" % data


@step(r"最新の実行のエラーに「(.+)」がある")
def _(w, text):
    got = w.runs()[-1]["error"] or ""
    assert text in got, "最新の実行のエラーは「%s」でした" % got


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


def outside(call):
    """Claude に渡した文章のうち、資料の囲みの外にあるもの全部。囲みは最初の </data> で閉じるとみなす。"""
    before, rest = call["prompt"].split("<data>", 1)
    return "\n".join((call["system"].replace("<data>", ""), before, rest.split("</data>", 1)[1]))


@step(r"Claude への依頼文に「(.+)」は含まれない")
def _(w, text):
    # 資料より前だけでなく、資料の後ろと、役割の説明（system）も見る
    assert w.engine.calls, "Claude を呼んでいません"
    for call in w.engine.calls:
        assert text not in outside(call), "依頼文に含まれていました: %r" % outside(call)


@step(r"Claude への依頼文に「(.+)」が含まれる")
def _(w, text):
    assert text in outside(w.engine.calls[0]), "依頼文は %r でした" % outside(w.engine.calls[0])


@step(r"Claude を呼んだのは (\d+) 回")
def _(w, n):
    assert len(w.engine.calls) == int(n), "呼んだのは %d 回でした" % len(w.engine.calls)


@step(r"(\d+) 回目に Claude に渡したのは、権限「([^」]+)」、フォルダ(なし|「[^」]+」)、モデル「([^」]+)」、コネクタ(なし|「[^」]+」)")
def _(w, n, access, folder, model, connectors):
    assert len(w.engine.calls) >= int(n), "Claude を呼んだのは %d 回でした" % len(w.engine.calls)
    got = {k: w.engine.calls[int(n) - 1][k] for k in ("access", "folder", "model", "connectors")}
    want = {"access": ACCESS[access], "folder": None if folder == "なし" else w.conf["work_folders"][folder[1:-1]],
            "model": model, "connectors": "" if connectors == "なし" else connectors[1:-1]}
    assert got == want, "渡したのは %r でした" % got


def everything_kept(w):
    """保存先のデータベースの全部の表、Claude への依頼、通知、Slack へ送った文面。"""
    out = [json.dumps(c, ensure_ascii=False) for c in w.engine.calls] + [repr(w.notified), repr(w.slack.sent)]
    for t in w.app.store.q("SELECT name FROM sqlite_master WHERE type='table'"):
        out += [json.dumps(dict(r), ensure_ascii=False, default=str) for r in w.app.store.q("SELECT * FROM %s" % t["name"])]
    return "\n".join(out)


@step(r"保存したものにも、Claude に渡したものにも、「(.+)」は出てこない")
def _(w, text):
    kept = everything_kept(w)
    bodies = [r["body"] for r in w.app.store.q("SELECT body FROM items")]
    assert bodies and all(json.dumps(b, ensure_ascii=False) in kept for b in bodies), "保存したものを集められていません"
    assert text not in kept, "残っていました: …%s…" % kept[max(0, kept.index(text) - 60):kept.index(text) + 60]


@step(r"届いてから扱い終えるまでは (\d+) 秒以内")
def _(w, n):
    assert w.took < int(n), "%.1f 秒かかりました" % w.took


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
NOW_TOKEN = "xoxp-now-0123456789"


def home(w, which="new"):
    """保存先（new）と、以前の名前の保存先（old）。最初に呼んだときに、環境とキーチェーンを差し替える。"""
    if not w.undo:
        def secret(name, service=config.SERVICE):
            w.__dict__.setdefault("key_reads", []).append((service, name))
            return w.keychain.get((service, name), "")

        def set_secret(name, value):
            w.__dict__.setdefault("key_writes", []).append(name)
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
    """Slack への送り先と Claude を代役にする。本物には接続しない。設定を保存すると送り先が作り直されるので、そのあとにも呼ぶ。"""
    if not w.host.demo:
        w.host.app.sources = [w.slack]
        # 呼び出しだけを差し替える（準備の確認や設定の受け渡しは、本物の部品のまま動かす）
        w.host.app.engine.ask = w.engine.ask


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


NUMBERS = {"見る間隔": ("watch_seconds",), "保存日数": ("retention_days",),
           "期限の日数": ("atlassian", "due_within_days"), "1日の費用の上限": ("budget", "daily_usd")}


@step(r"設定ファイルに、チャンネル「(.+)」と、(見る間隔|保存日数|期限の日数|1日の費用の上限)「(.+)」が書かれている")
def _(w, label, what, value):
    # 手で書いたときの字のまま置く。Python の数を経由すると、1e999 のような書き方が残らない
    text = "1" + "0" * 400 if value == "10の400乗" else value
    for k in reversed(NUMBERS[what]):
        text = '{"%s": %s}' % (k, text)
    put(w, "config.json", '{"slack": {"channels": {"%s": "%s"}}, %s' % (CHANNEL, label, text[1:]))


@step(r"(見る間隔|保存日数|期限の日数|1日の費用の上限)は初期値のまま")
def _(w, what):
    got, want = w.host.c, config.DEFAULTS
    for k in NUMBERS[what]:
        got, want = got[k], want[k]
    assert got == want, "%sは %r でした" % (what, got)


@step(r"設定ファイルが途中で切れている")
def _(w):
    put(w, "config.json", '{"slack": {"channels": {"%s": "決済"' % CHANNEL)


@step(r"前に退避した「(.+)」に「(.+)」が書かれている")
def _(w, name, text):
    put(w, name, text)


@step(r"保存先に退避のファイルを作れない")
def _(w):
    home(w)
    real = os.open

    def full(path, *a, **k):
        if ".bak" in os.path.basename(str(path)):
            raise OSError(28, "No space left on device", str(path))
        return real(path, *a, **k)
    p = mock.patch.object(os, "open", full)
    p.start()
    w.undo.append(p.stop)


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


@step(r"まだ一度も起動していない保存先に、中身が「(.+)」だけの「(.+)」がある")
def _(w, text, name):
    fresh(w)
    put(w, name, text)


@step(r"以前の名前のキーチェーンに Slack のトークンがある")
def _(w):
    home(w)
    w.keychain[("mimawari", "slack")] = OLD_TOKEN


@step(r"いまのキーチェーンに Slack のトークンがある")
def _(w):
    home(w)
    w.keychain[(config.SERVICE, "slack")] = NOW_TOKEN


@step(r"いまの Slack のトークンは、変わっていない")
def _(w):
    # 値は、失敗したときの表示にも出さない
    assert w.keychain.get((config.SERVICE, "slack")) == NOW_TOKEN, "いまのトークンが書き換わりました"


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


def overlap(w, commands):
    """画面からの命令を、本物の入口（Host.loop）に続けて流す。最初の書き込みは、次の書き込みが追いつくまで（最長 0.5 秒）待たせる。"""
    second, count, guard, real = threading.Event(), [], threading.Lock(), os.fsync

    def slow(fd):
        real(fd)
        with guard:
            count.append(fd)
            first = len(count) == 1
        if first:
            second.wait(0.5)
        else:
            second.set()
    start = len(w.host.out.getvalue())
    lines = [json.dumps({"id": 1000 + n, "op": op, "args": args}) + "\n" for n, (op, args) in enumerate(commands)]
    with mock.patch.object(config.os, "fsync", slow):
        w.host.loop(lines)
        end = time.time() + 20
        while time.time() < end:
            got = [json.loads(x) for x in w.host.out.getvalue()[start:].splitlines()]
            w.replies = [x for x in got if (x.get("id") or 0) >= 1000]
            if len(w.replies) == len(commands):
                return
            time.sleep(0.01)
    raise AssertionError("返事は %d 件中 %d 件でした" % (len(commands), len(w.replies)))


@step(r"チャンネルを「(.+)」「(.+)」「(.+)」に変える設定の保存が、続けて届いて重なる")
def _(w, *labels):
    forms = []
    for label in labels:
        f = form(w)
        # 長さも変える。短いほうが長いほうの上に重なると、後ろに余りが残って読めなくなる
        f["slack"]["channels"] = [{"key": CHANNEL, "value": label}]
        f["about_me"] = label * (4000 // (len(forms) * 10 + 1))
        forms.append(f)
    w.forms = dict(zip(labels, forms))
    overlap(w, [("config_save", {"config": f, "secrets": {}}) for f in forms])


def flow_id(w, name):
    return next(x["id"] for x in w.host.app.flows if x["name"] == name)


@step(r"ワークフロー「([^」]+)」と「([^」]+)」を停止にする操作が、続けて届いて重なる")
def _(w, *names):
    overlap(w, [("wf_toggle", {"id": flow_id(w, n), "on": False}) for n in names])


@step(r"ワークフロー「([^」]+)」を、停止、再開、停止と続けて押し、保存が重なる")
def _(w, name):
    overlap(w, [("wf_toggle", {"id": flow_id(w, name), "on": on}) for on in (False, True, False)])


@step(r"保存先に、書きかけのまま残った「([^」]+)」と「([^」]+)」がある")
def _(w, *names):
    for name in names:
        put(w, name, '{"slack": {"chan')


@step(r"見本で試してから、ふつうに起動し直す")
def _(w):
    demo_host = launch(w, demo_mode=True)
    try:
        demo_host.do("config_save", {"config": form(w), "secrets": {}})
    except ValueError:
        pass  # 見本では保存を断る
    demo_host.do("wf_toggle", {"id": demo_host.app.flows[0]["id"], "on": False})
    launch(w)


@step(r"見本で設定画面を開いてチャンネルをすべて外し、ふつうに起動し直してから、その画面の中身を保存する")
def _(w):
    # 見本のチャンネルの ID（C1 など）は形の検査で断られる。それに頼らずに断ることを見るため、外しておく
    got = launch(w, demo_mode=True).do("config_get", {})
    got["config"]["slack"]["channels"] = []
    launch(w)
    # 画面（SaveArgs）と同じく、読んだときの返事にあった印を、そのまま付けて返す
    w.answer = ask(w, "config_save", {"config": got["config"], "secrets": {}, "demo": got.get("demo")})
    stand_in(w)


def channels(w):
    return list(w.host.do("config_get", {})["config"]["slack"]["channels"][n]["value"]
                for n in range(len(w.host.c["slack"]["channels"])))


@step(r"受け取るチャンネルに「(.+)」がある")
def _(w, label):
    assert label in channels(w), "受け取るチャンネルは %r でした" % channels(w)


@step(r"受け取るチャンネルに「(.+)」はない")
def _(w, label):
    assert label not in channels(w), "受け取るチャンネルは %r でした" % channels(w)


@step(r"重なった保存は、どれも失敗していない")
def _(w):
    bad = [x for x in w.replies if not x["ok"]]
    assert not bad, "失敗した返事は %r でした" % bad


@step(r"設定のファイルの中身は、チャンネル「(.+)」にした保存と完全に同じ")
def _(w, label):
    with open(config.path(), encoding="utf-8") as f:
        got = f.read()
    want = {k: v for k, v in host.from_form(w.forms[label]).items() if not k.startswith("_")}
    assert got == json.dumps(want, ensure_ascii=False, indent=2), "ファイルの中身が違います（%d 字、始まりは %r）" % (len(got), got[:80])


@step(r"ワークフロー「([^」]+)」は停止になっている")
def _(w, name):
    got = [x["enabled"] for x in w.host.app.flows if x["name"] == name]
    assert got == [False], "「%s」の有効の印は %r でした" % (name, got)


@step(r"保存先に、書きかけのファイルはない")
def _(w):
    left = [x for x in os.listdir(config.data_dir()) if x.endswith(".tmp")]
    assert not left, "残っているのは %r でした" % left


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


def backups(w, name):
    return sorted(n for n in os.listdir(home(w)) if n.startswith(name + ".bak"))


@step(r"「(.+)」の退避のどれかに「(.+)」が残っている")
def _(w, name, text):
    for n in backups(w, name):
        with open(os.path.join(home(w), n), encoding="utf-8") as f:
            if text in f.read():
                return
    raise AssertionError("退避 %r のどれにも含まれていませんでした" % backups(w, name))


@step(r"「(.+)」の退避は (\d+) つだけ")
def _(w, name, n):
    assert len(backups(w, name)) == int(n), "退避は %r でした" % backups(w, name)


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


# ---- 登録したトークンの一時表示（features/secrets.feature）----
# 画面と同じ道（1行の命令 → 1行の返事）を通す。裏側が画面へ書いた行を、あとで全部調べるため。

# 目印の入った、作りもののトークン。アプリが出すものの中にこの値の一部でもあれば、値が漏れている。
# ほかの文章と偶然に重ならないよう、ありふれた並び（連番など）は入れない
MARK = {name: "%sQ7mjrsh%sZk4wVx9Tb2" % (prefix, name.replace("_", "").upper()[::-1]) for name, prefix in config.SECRETS.items()}
PIECE = 8


def leaked(text, value=None):
    """text に、目印の値の一部（どこの 8 字でも。逆さに書いたものも）があれば、その値の名前を返す。"""
    for name, v in MARK.items() if value is None else [("", value)]:
        for i in range(len(v) - PIECE + 1):
            if v[i:i + PIECE] in text or v[i:i + PIECE][::-1] in text:
                return name or "値"
    return None


def own_tmp(w):
    """一時ファイルの置き場を、シナリオの保存先の隣にする。裏側が一時フォルダに何か書いても、あとで探せるように。"""
    home(w)
    if not w.__dict__.get("tmp"):
        w.tmp = os.path.join(w.dir.name, "tmp")
        os.makedirs(w.tmp)
        p = mock.patch.object(tempfile, "tempdir", w.tmp)
        p.start()
        w.undo.append(p.stop)


def wrote(w):
    """裏側が画面へ書いた行（返事と通知）。"""
    return w.host.out.getvalue().splitlines()


def ask(w, op, args):
    asked = w.__dict__.setdefault("asked", [])
    asked.append(op)
    err = io.StringIO()
    # 実際のアプリでは、標準エラーは error.log に入る。裏側が print したもの（標準出力）も、
    # 起動のときに標準エラーへ付け替えてあるので、同じ error.log に入る。両方を集める
    with contextlib.redirect_stderr(err), contextlib.redirect_stdout(err):
        w.host.reply({"id": len(asked), "op": op, "args": args})
    w.stderr = w.__dict__.get("stderr", "") + err.getvalue()
    return [r for r in map(json.loads, wrote(w)) if r.get("id") == len(asked)][-1]


@step(r"キーチェーンに「(.+)」のトークンがある")
def _(w, name):
    own_tmp(w)
    w.keychain[(config.SERVICE, name)] = MARK[name]


@step(r"キーチェーンに 4 種類のトークンがすべてある")
def _(w):
    own_tmp(w)
    assert len(MARK) == 4
    for name, value in MARK.items():
        w.keychain[(config.SERVICE, name)] = value


@step(r"設定ファイルに、4 種類のトークンを使う受け取り先が書かれている")
def _(w):
    put(w, "config.json", {"slack": {"channels": {CHANNEL: "決済"}}, "github": {"repos": ["acme/api"]},
                           "atlassian": {"site": "https://acme.atlassian.net", "email": "me@example.com",
                                         "jira_projects": ["PAY"], "confluence_spaces": ["DEV"]}})


@step(r"見本でアプリを起動する")
def _(w):
    home(w)
    w.key_reads = []
    launch(w, demo_mode=True)
    w.undo.append(w.host.tmp.cleanup)  # 見本の一時フォルダ。データベースを閉じたあとで片づく


@step(r"設定画面で「(.+)」のトークンの表示を求める")
def _(w, name):
    w.before_show = len(w.__dict__.get("key_reads", []))
    w.shown = ask(w, "secret_show", {"name": name})


@step(r"設定画面にない名前((?:「[^」]*」)+)で、トークンの表示を求める")
def _(w, quoted):
    names = re.findall(r"「([^」]*)」", quoted)
    assert len(names) > 1 and all(n not in config.SECRETS for n in names), names
    w.before_show = len(w.__dict__.get("key_reads", []))
    w.shown_all = [(n, ask(w, "secret_show", {"name": n})) for n in names]


@step(r"どの表示も断られ、返事に値はない")
def _(w):
    for name, r in w.shown_all:
        text = json.dumps(r, ensure_ascii=False)
        assert r["ok"] is False and "value" not in r, "「%s」への返事の項目は %r でした" % (name, sorted(r))
        assert not leaked(text) and not leaked(text, OLD_TOKEN), "「%s」への返事に値がありました" % name


@step(r"設定画面で 4 種類のトークンの表示を順に求める")
def _(w):
    for name, value in MARK.items():
        r = ask(w, "secret_show", {"name": name})
        assert r.get("value") == value, "%s の表示の返事は %r でした" % (name, sorted(r))


@step(r"設定を取り直し、接続を確認し、通らない操作をして、通知も出す")
def _(w):
    def refuse(method, url, headers, data=None):
        raise sources.SourceError("HTTP 401")
    # 接続の確認は、トークンを持った本物の受信側で行う（通信だけを、断る代役にする）
    w.host.app.sources = host.build_sources(w.host.c, w.store)
    assert sorted(s.name for s in w.host.app.sources) == ["atlassian", "github", "slack"]
    with mock.patch.object(sources, "http_json", refuse), mock.patch.object(w.host, "ready"):
        checks = ask(w, "check", {})["checks"]
    assert len(checks) > 4 and not all(c["ok"] for c in checks), "接続の確認は %r でした" % checks
    stand_in(w)
    saved = ask(w, "config_get", {})["saved"]
    assert all(saved.values()), "登録済みは %r でした" % saved
    for op, args in (("secret_show", {"name": "ほかの名前"}), ("secret_show", {}), ("secret_show", {"name": [MARK["slack"]]}),
                     ("知らない命令", {}), ("wf_test", {"id": "ない"}), ("config_save", {"config": {}, "secrets": {}}),
                     ("notice", {"id": None})):  # 最後のものは、記録に例外の中身が残る道（「操作でエラー」）を通す
        r = ask(w, op, args)
        assert not r["ok"] and r["error"], "%s は通らないはずが、%r でした" % (op, r)
    w.host.app.notify("知らせ", "トークンを表示しました", "notices")
    w.host.say({"event": "state", "state": w.host.app.state()})  # 定期的に画面へ届く状態と同じもの


@step(r"表示用の返事に、「(.+)」のトークンの値がある")
def _(w, name):
    assert w.shown.get("ok") and w.shown.get("value") == MARK[name], "返事の項目は %r でした" % sorted(w.shown)


@step(r"トークンの値を含む返事は、その (\d+) 回だけ")
def _(w, n):
    ask(w, "config_get", {})
    w.host.say({"event": "state", "state": w.host.app.state()})
    got = [x for x in wrote(w) if leaked(x)]
    assert len(got) == int(n), "トークンの値を含む行は %d 行でした" % len(got)


@step(r"表示用の返事のほかに、アプリが出したもののどこにもトークンの値はない")
def _(w):
    lines = wrote(w)
    shows = [x for x in lines if json.loads(x).get("ok") and "value" in json.loads(x)]
    assert len(shows) == len(MARK), "表示用の返事は %d 行でした" % len(shows)
    assert any('"event": "notify"' in x for x in lines) and any('"event": "state"' in x for x in lines)
    rest = "\n".join(x for x in lines if x not in shows)
    logged = "\n".join(r["text"] for r in w.store.q("SELECT text FROM log"))
    assert "操作でエラー" in logged, "通らない操作が記録に残っていません: %r" % logged
    places = {"画面への行": rest, "標準エラー（error.log）": w.stderr, "記録": logged,
              "状態": json.dumps(w.host.app.state(), ensure_ascii=False)}
    w.store.db.commit()
    # 保存先だけでなく、シナリオの一時フォルダ（own_tmp）も含めて、書かれたファイルを全部見る
    for folder, _dirs, names in os.walk(w.dir.name):
        for name in names:
            with open(os.path.join(folder, name), "rb") as f:
                places["ファイル " + os.path.relpath(os.path.join(folder, name), w.dir.name)] = f.read().decode("utf-8", "replace")
    assert any(k.endswith(".db") for k in places), "保存先のデータベースを調べていません: %r" % sorted(places)
    assert tempfile.gettempdir() == w.tmp, "一時フォルダが差し替わっていません"
    for where, text in places.items():
        # 値の全体だけでなく、一部（前・中・後ろのどこの 8 字でも）と、その逆さを探す
        assert not leaked(text), "%s に %s のトークンの値（一部を含む）がありました" % (where, leaked(text))


@step(r"キーチェーンへの書き込みは (\d+) 回")
def _(w, n):
    assert w.shown.get("value"), "表示できていません: %r" % sorted(w.shown)
    got = w.__dict__.get("key_writes", [])
    assert len(got) == int(n), "キーチェーンへの書き込みは %r でした" % got


@step(r"表示は断られ、返事に値はない")
def _(w):
    assert w.shown["ok"] is False and "value" not in w.shown, "返事の項目は %r でした" % sorted(w.shown)
    text = json.dumps(w.shown, ensure_ascii=False)
    assert not leaked(text) and not leaked(text, OLD_TOKEN)


@step(r"断りの文に「(.+)」とある")
def _(w, text):
    assert text in w.shown["error"], "断りの文は「%s」でした" % w.shown["error"]


@step(r"キーチェーンの読み出しは、表示のためには起きていない")
def _(w):
    got = w.key_reads[w.before_show:]
    assert got == [], "読み出しは %r でした" % got


@step(r"表示用の返事の値は「(.+)」で始まり、「(.+)」のトークンの値ではない")
def _(w, head, name):
    value = w.shown.get("value", "")
    assert w.shown.get("ok") and value.startswith(head), "返事は ok=%r、値の頭は %r でした" % (w.shown.get("ok"), value[:4])
    assert not leaked(value) and not value.startswith(config.SECRETS[name] or "\0")


@step(r"見本で 4 種類のトークンの表示をすべて求めても、キーチェーンの読み出しは 1 回も起きていない")
def _(w):
    # 返事が通るか断られるかではなく、読み出しの回数で確かめる。見本に作りものの値がない項目（未登録の見本）も含める
    assert len(config.SECRETS) == 4
    for name in config.SECRETS:
        ask(w, "secret_show", {"name": name})
    ask(w, "config_get", {})
    assert w.key_reads == [], "読み出しは %r でした" % w.key_reads


# ---- 送り先は決まったサービスだけ（features/destinations.feature）----
# 通信の出口（sources._opener）だけを、記録して断る代役にする。宛先の組み立てと認証ヘッダーは本物のまま動かす。

@step(r"設定画面で Atlassian のサイトを「(.*)」にして保存する")
def _(w, site):
    f = form(w)
    f["atlassian"].update(site=site, email="me@example.org", jira_projects=["PAY"])
    w.answer = ask(w, "config_save", {"config": f, "secrets": {}})
    stand_in(w)


@step(r"保存は断られ、断りの文に「(.+)」とある")
def _(w, text):
    assert not w.answer["ok"] and text in w.answer["error"], "保存の返事は %r でした" % w.answer


@step(r"設定ファイルのどこにも「(.+)」は書かれていない")
def _(w, text):
    for name in os.listdir(home(w)):
        if name.startswith("config.json"):
            with open(os.path.join(home(w), name), encoding="utf-8") as f:
                assert text not in f.read(), "%s に書かれていました" % name


@step(r"設定ファイルに、Atlassian のサイト「(.+)」と Jira のプロジェクト「(.+)」が書かれている")
def _(w, site, project):
    put(w, "config.json", {"atlassian": {"site": site, "email": "me@example.org", "jira_projects": [project]}})


@step(r"設定どおりの相手に、新着を見に行き、接続も確認する")
def _(w):
    w.sent = []

    def refuse(req, timeout=None):
        w.sent.append((req.full_url, dict(req.header_items())))
        raise OSError("シナリオでは外へ出ません")
    w.host.app.sources = host.build_sources(w.host.c, w.store)
    with mock.patch.object(sources._opener, "open", refuse), mock.patch.object(w.host, "ready"):
        w.host.app.collect(None)
        ask(w, "check", {})
    stand_in(w)


@step(r"外への通信は (\d+) 回")
def _(w, n):
    assert len(w.sent) == int(n), "通信の宛先は %r でした" % [u for u, _ in w.sent]


@step(r"設定画面の Atlassian のサイトは「(.*)」")
def _(w, site):
    got = w.host.do("config_get", {})["config"]["atlassian"]["site"]
    assert got == site, "サイトは %r でした" % got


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


# 画面の言葉（文面、依頼文）と、定義の欄の名前
FIELD = {"文面": "text", "依頼文": "prompt"}


@step(r"「([^」]+)」の(文面|依頼文)を" + LINES + r"にして、ワークフロー「([^」]+)」を保存する")
def _(w, label, field, quoted, n, name):
    catalog = running(w).do("wf_meta", {})["catalog"]
    st = dict([s for s in catalog["steps"] if s["key"] == step_key(w, label)][0]["blank"], **{FIELD[field]: lines(quoted, n)})
    if st["type"] == "slack_post":
        st["channel"] = catalog["channels"][0]["key"]
    save_flow(w, dict(catalog["blank"], name=name, trigger=dict(catalog["blank"]["trigger"], when=[]), steps=[st]))


@step(r"設定で、受け取る Slack のチャンネルに「([^」]+)」も足してある")
def _(w, label):
    f = form(w)
    w.ids[label] = "C0123ABC%d" % len(w.ids)  # 設定の保存が通す形の ID
    f["slack"]["channels"].append({"key": w.ids[label], "value": label})
    w.host.do("config_save", {"config": f, "secrets": {}})
    w.channels[w.ids[label]] = label


@step(r"編集画面で場所((?:「[^」]+」)+)を選び、届いたら知らせるワークフロー「([^」]+)」を保存する")
def _(w, names, name):
    w.catalog = running(w).do("wf_meta", {})["catalog"]
    key = {p["value"]: p["key"] for p in slack_places(w)}
    # 画面と同じく、選択肢の key をそのまま定義に入れる
    trigger = dict(w.catalog["blank"]["trigger"], when=[], places=[key[n] for n in re.findall(r"「([^」]+)」", names)])
    save_flow(w, dict(w.catalog["blank"], name=name, trigger=trigger))


@step(r"開き直したワークフロー「([^」]+)」の場所は((?:「[^」]+」)+)")
def _(w, name, names):
    got = [x["trigger"]["places"] for x in wire(w.host.app.state()["workflows"]) if x["name"] == name]
    want = [w.ids[n] for n in re.findall(r"「([^」]+)」", names)]
    assert got == [want], "場所は %r、期待は %r" % (got, [want])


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


@step(r"保存したそのワークフローを、画面から試す")
def _(w):
    # 画面の「試す」と同じ口。保存してある定義で動くので、保存で文面が変わっていれば、ここにも出る
    w.host.do("wf_test", {"id": w.saved["id"]})
    w.drain()


@step(r"「([^」]+)」に (\S+) から投稿" + LINES + r"が届く")
def _(w, channel, sender, quoted, n):
    w.arrive(sender, lines(quoted, n), channel=channel)


@step(r"ワークフロー「([^」]+)」の「([^」]+)」の(文面|依頼文)は" + LINES)
def _(w, name, label, field, quoted, n):
    flows = [x for x in wire(w.host.app.state()["workflows"]) if x["name"] == name]
    assert flows, "ワークフロー「%s」がありません" % name
    got = [s[FIELD[field]] for s in flows[0]["steps"] if s["type"] == step_key(w, label)]
    assert got == [lines(quoted, n)], "%sは %s でした" % (field, "、".join(shown(t) for t in got))


@step(r"Claude への依頼は" + LINES + r"で、資料の前に入っている")
def _(w, quoted, n):
    assert len(w.engine.calls) == 1, "Claude を呼んだ回数は %d 回でした" % len(w.engine.calls)
    # 依頼文は「依頼: 」から資料（<data>）の手前まで。改行も空行も、1字も変えずに入っていること
    ask = w.engine.calls[0]["prompt"].split("<data>")[0]
    assert "\n依頼: " in ask, "依頼の行がありません: %r" % ask
    got = ask.split("\n依頼: ", 1)[1]
    assert got == lines(quoted, n) + "\n", "依頼は %s でした" % shown(got)


@step(r"確認待ちの内容は" + LINES)
def _(w, quoted, n):
    got = [r["pending"] for r in wire(w.host.app.state()["runs"]) if r["state"] == "waiting"]
    assert got == [lines(quoted, n)], "確認待ちの内容は %s でした" % "、".join(shown(t) for t in got)


@step(r"Slack に送られた文面は" + LINES)
def _(w, quoted, n):
    got = [t for _where, t in w.slack.sent]
    assert got == [lines(quoted, n)], "送られた文面は %s でした" % ("、".join(shown(t) for t in got) or "ありません")
