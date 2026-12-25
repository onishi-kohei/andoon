"""Mac アプリとの会話役。標準入出力に JSON を1行ずつ流す。ポートは開かない。"""
import copy
import fcntl
import json
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time

from . import config, demo, legacy
from . import workflows as wf
from .core import App
from .engine import Claude, EngineError
from .socketmode import SocketMode
from .sources import Atlassian, GitHub, Slack, SourceError
from .store import Store


def build_sources(c, store):
    out = []
    if c["slack"]["enabled"] and c["slack"]["channels"]:
        out.append(Slack(c["slack"], config.secret("slack"), store, config.secret("slack_app")))
    a = c["atlassian"]
    if a["enabled"] and a["site"] and (a["jira_projects"] or a["confluence_spaces"]):
        out.append(Atlassian(a, config.secret("atlassian"), store))
    if c["github"]["enabled"] and c["github"]["repos"]:
        out.append(GitHub(c["github"], config.secret("github"), store))
    return out


def to_form(c):
    """設定画面の形にする。"""
    f = {k: v for k, v in c.items() if not k.startswith("_")}
    f["slack"] = dict(c["slack"], channels=[{"key": k, "value": v} for k, v in c["slack"]["channels"].items()])
    f["work_folders"] = [{"key": k, "value": v} for k, v in c["work_folders"].items()]
    return f


def from_form(f):
    def pairs(rows, what):
        out = {}
        for r in rows:
            k, v = r["key"].strip(), r["value"].strip()
            if not k and not v:
                continue
            if not k or not v:
                raise config.ConfigError("%sに空欄があります" % what)
            if k in out:
                raise config.ConfigError("%sに同じものが2つあります: %s" % (what, k))
            out[k] = v
        return out
    raw = json.loads(json.dumps(f))
    raw["slack"]["channels"] = pairs(raw["slack"]["channels"], "Slack のチャンネル")
    for cid in raw["slack"]["channels"]:
        if not re.fullmatch(r"[CGD][A-Z0-9]{5,}", cid):
            raise config.ConfigError("チャンネル ID は C0123ABCD の形です: %s" % cid)
    raw["work_folders"] = pairs(raw["work_folders"], "読ませるフォルダ")
    return config.parse(raw)


# 保存は、届いた順に1つずつ行う。並べて動かすと、先に読んだほうの古い中身で、あとの変更を消してしまう。
# 列はファイルごとに分ける。設定の保存は、キーチェーンや Claude Code の確認を待つことがあり、その間もワークフローは変えられる
LANES = {"config_save": "config", "wf_save": "flows", "wf_delete": "flows", "wf_toggle": "flows"}


class Host:
    def __init__(self, out, demo_mode=False):
        self.out, self.demo = out, demo_mode
        self.lock = threading.Lock()
        self.socket = None
        self.awake = None
        problems, stuck, self.kept = [], [], []
        if demo_mode:
            self.tmp = tempfile.TemporaryDirectory()
            self.c = demo.conf()
            self.store = Store(self.tmp.name)
            engine, sources, flows = demo.DemoEngine(self.c, self.store), demo.sources(), demo.flows()
        else:
            folder = config.data_dir()
            self.store = Store(folder)
            for text in config.tidy(folder):
                self.store.log("error", text)  # 動きには差し支えないので、記録だけに残す
            problems += legacy.take_over(folder, self.store)  # 設定を読む前に。引き継いだものを、この起動から使う
            self.c, more = config.read()
            problems += more
            engine, sources = Claude(self.c, self.store, folder), build_sources(self.c, self.store)
            flows, stuck, self.kept = wf.read(self.c)
        self.app = App(self.c, self.store, engine, sources, flows,
                       lambda t, x, p: self.say({"event": "notify", "title": t, "text": x, "page": p}))
        self.app.live = self.live
        for n, text in enumerate(problems):
            self.app._error("config%d" % n, text)
        for n, text in enumerate(stuck):
            self.app._error("flows%d" % n, text)

    def say(self, obj):
        with self.lock:
            self.out.write(json.dumps(obj, ensure_ascii=False) + "\n")
            self.out.flush()

    def live(self):
        if self.demo:
            return "connected", None
        return (self.socket.state, self.socket.error) if self.socket else ("off", None)

    def connect(self):
        if self.socket:
            self.socket.stop()
            self.socket = None
        src = next((s for s in self.app.sources if s.name == "slack"), None)
        if src and not self.demo and src.app_token and not self.app.paused:
            self.socket = SocketMode(src.open_socket, lambda e: self.app.emit("slack", e),
                                     lambda: self.app.emit("connected")).start()

    def keep_awake(self):
        """電源につないでいる間、Mac をスリープさせない（画面は消えてよい）。"""
        want = self.c["keep_awake"] and not self.demo and not self.app.paused and sys.platform == "darwin"
        if self.awake and (not want or self.awake.poll() is not None):
            self.awake.terminate()
            self.awake = None
        if want and not self.awake:
            self.awake = subprocess.Popen(["/usr/bin/caffeinate", "-s", "-w", str(os.getpid())])

    def ready(self):
        """古い Claude Code では隔離の指定が効かないので、動かさない。"""
        missing = self.app.engine.check()
        if missing:
            raise EngineError("Claude Code の更新が必要です（足りない機能: %s）" % " ".join(missing))

    def start(self):
        if self.demo:
            demo.play(self.app)
        else:
            try:
                self.ready()
            except EngineError as e:
                self.app._error("claude", str(e))
        self.app.start()
        self.connect()
        self.keep_awake()
        threading.Thread(target=self._push, daemon=True).start()

    def _push(self):
        last = None
        while True:
            try:
                s = json.dumps(self.app.state(), ensure_ascii=False)
                if s != last:
                    last = s
                    self.say({"event": "state", "state": json.loads(s)})
            except (BrokenPipeError, ValueError):
                os._exit(0)
            time.sleep(0.5)

    # ---- 命令 ----
    def do(self, op, a):
        app, s = self.app, self.store
        if op == "now":
            app.emit("now")
        elif op == "wake":
            if self.socket:
                self.socket.kick()  # 寝ている間に切れた接続を待たずに捨てる
            app.emit("wake")
        elif op == "pause":
            s.set("paused", bool(a["on"]))
            self.connect()
            self.keep_awake()
            app.wake.set()
            if not a["on"]:
                app.emit("wake")
        elif op == "notice":
            s.run("UPDATE notices SET state='done' WHERE id=? AND state='open'", int(a["id"]))
        elif op == "run":
            if a["act"] == "approve":
                app.approve(int(a["id"]), a.get("text") or "")
            else:
                app.decide(int(a["id"]), a["act"])
        elif op == "wf_meta":
            return {"catalog": wf.catalog(self.c), "templates": copy.deepcopy(wf.TEMPLATES)}
        elif op == "wf_save":
            w = wf.normalize(a["workflow"], self.c)
            old = next((x for x in app.flows if x["id"] == w["id"]), None)
            if w["trigger"]["event"] == "schedule" and (not old or old["trigger"] != w["trigger"]):
                now = time.localtime()
                if now.tm_hour * 60 + now.tm_min >= app.c_time(w):
                    s.set("sched:" + w["id"], time.strftime("%Y-%m-%d"))  # 今日の分は過ぎているので、明日から
            app.flows = [w if x["id"] == w["id"] else x for x in app.flows] if old else app.flows + [w]
            self.persist()
            return {"workflow": w}
        elif op == "wf_delete":
            app.flows = [x for x in app.flows if x["id"] != a["id"]]
            self.persist()
        elif op == "wf_toggle":
            app.flows = [dict(x, enabled=bool(a["on"])) if x["id"] == a["id"] else x for x in app.flows]
            self.persist()
        elif op == "wf_test":
            w = next((x for x in app.flows if x["id"] == a["id"]), None)
            if not w:
                raise ValueError("先に保存してください")
            app.test(w)
        elif op == "config_get":
            # 見本では本物のキーチェーンを読まない。登録済みかどうかも、見本用の作りものから決める
            # demo は、見本の設定だという印。画面は保存のときにそのまま付けて返す（config_save が確かめる）
            # retention_unread は、保存日数を読めておらず、古い記録を消すのを止めている印。保存の前に、画面が日数を確かめる
            return {"config": to_form(self.c), "demo": self.demo, "retention_unread": bool(self.c.get(config.KEEP)),
                    "saved": {k: k in demo.SECRETS if self.demo else bool(config.secret(k)) for k in config.SECRETS}}
        elif op == "secret_show":
            # トークンの値が画面へ渡るのは、この返事の1回だけ。state にも記録にも入れない
            return {"value": self.reveal(a.get("name"))}
        elif op == "config_save":
            if self.demo:
                raise ValueError("見本モードでは保存できません")
            if a.get("demo"):
                # 画面が見本から切り替わったのに、前の中身が残っていたとき。画面の側でも捨てるが、本当の設定が消えるので、ここでも断る
                raise ValueError("画面にあるのは見本の設定なので、保存しませんでした。設定画面を開き直してください")
            c = from_form(a["config"])
            told = a.get("retention_ok")
            if self.c.get(config.KEEP) and (type(told) is not int or told != c["retention_days"]):
                # 保存すると消し始める。本人が「この日数より古い記録が消える」と確かめた日数でなければ、画面の作りによらず断る
                raise ValueError("保存日数を読めなかったので、保存しませんでした。保存すると、%d日より古い記録が消えます。"
                                 "設定画面を開き直し、日数を確かめてから保存してください" % c["retention_days"])
            for k, v in a["secrets"].items():
                if v.strip():
                    config.set_secret(k, v)
            config.save(c)
            self.c = app.c = app.engine.c = c
            # 読めないワークフローは、設定を保存しても直らないので、出したままにする
            for k in [k for k in list(app.errors) if not k.startswith("flows")]:
                app.errors.pop(k, None)  # ほかのスレッドが先に消していても、保存の続きを止めない
            app.sources = build_sources(c, s)
            try:
                self.ready()
            except EngineError as e:
                app._error("claude", str(e))
            self.connect()
            self.keep_awake()
            app.emit("changed")
        elif op == "check":
            return {"checks": self.check()}
        elif op == "claude_test":
            # 実際に1回呼ぶ。サインインや権限の問題は、呼ばないと分からない
            from .core import CLAUDE_SCHEMA
            before = s.spent()[0]
            try:
                self.ready()
                out = app.engine.ask("test", "text に「OK」とだけ書き、needed は true にする。", "接続の確認です。", CLAUDE_SCHEMA)
                return {"checks": [{"ok": True, "text": "Claude から返事がありました（「%s」、約 $%.3f）" % (out["text"][:20], s.spent()[0] - before)}]}
            except Exception as e:
                return {"checks": [{"ok": False, "text": "Claude を呼べませんでした: %s" % e}]}
        else:
            raise ValueError("知らない命令です: %s" % op)
        return {}

    def reveal(self, name):
        """設定画面の目のボタン用。登録済みのトークンを1つ返す。断るときの文には、値も、渡された名前も入れない。"""
        # 設定画面にある項目だけ。ほかの名前を通すと、キーチェーンの別の項目を読める口になる
        if not isinstance(name, str) or name not in config.SECRETS:
            raise ValueError("表示できるのは、設定画面にあるトークンだけです")
        if self.demo:
            value = demo.SECRETS.get(name, "")
        else:
            try:
                value = config.secret(name)
            except Exception as e:
                # ここで起きた例外をそのまま上げると、記録に例外の中身（%r）が残る。値が混ざらないよう、種類だけを伝える
                raise ValueError("キーチェーンから読めませんでした（%s）" % type(e).__name__)
        if not value:
            raise ValueError("このトークンは登録されていないか、キーチェーンから読めませんでした")
        return value

    def persist(self):
        if not self.demo:
            wf.save(self.app.flows, self.kept)

    def check(self):
        out = []

        def say(text, f):
            try:
                f()
                out.append({"ok": True, "text": text})
            except (SourceError, EngineError) as e:
                out.append({"ok": False, "text": "%s: %s" % (text, e)})
        if self.demo:
            return [{"ok": True, "text": "見本モードです。どこにも接続していません"}]
        say("Claude Code", self.ready)
        if not self.app.sources:
            out.append({"ok": False, "text": "見る場所がまだありません"})
        for x in self.app.sources:
            if x.name == "slack":
                if not x.token:
                    out.append({"ok": False, "text": "Slack の User OAuth Token が未登録です"})
                    continue
                for cid, label in x.c["channels"].items():
                    say("Slack #" + label, lambda: x.call("conversations.history", channel=cid, limit=1))
                if x.app_token:
                    say("Slack のリアルタイム受信", x.open_socket)
                else:
                    out.append({"ok": False, "text": "Slack の App-Level Token が未登録です。登録するまでは1時間ごとの確認になります"})
            elif x.name == "github":
                say("GitHub のトークン", x.whoami)
                for repo in x.c["repos"]:
                    say("GitHub " + repo, lambda: x.get("%s/repos/%s/notifications" % (x.API, repo), per_page=1))
            else:
                def names(v):
                    return ",".join('"%s"' % p for p in v)
                jp, cs = x.c["jira_projects"], x.c["confluence_spaces"]
                if jp:
                    say("Jira " + "、".join(jp), lambda: x.jql('project in (%s) AND updated >= "-5m"' % names(jp), "summary"))
                if cs:
                    say("Confluence " + "、".join(cs),
                        lambda: x.get("/wiki/rest/api/content/search", limit=1, cql="space in (%s)" % names(cs)))
        return out

    def reply(self, m):
        r = {"id": m.get("id")}
        try:
            r.update(ok=True, **self.do(m["op"], m.get("args") or {}))
        except (ValueError, KeyError, config.ConfigError) as e:
            r.update(ok=False, error=str(e))
        except Exception as e:
            self._note("操作でエラー: ", "%r" % e, type(e).__name__)
            r.update(ok=False, error="処理できませんでした: %s" % type(e).__name__)
        self.say(r)

    def _note(self, what, detail, kind):
        """失敗を記録に残す。空き容量がなくて記録も書けないときは error.log に出し、呼んだ側の続き（返事、次の保存）を止めない。"""
        try:
            self.store.log("error", what + detail)
        except Exception as e:
            try:
                # 例外の中身は書かず、種類だけにする。error.log は伏せ字を通らない
                print("記録に書けませんでした（%s）: %s%s" % (type(e).__name__, what, kind), file=sys.stderr, flush=True)
            except Exception:  # noqa: S110
                pass  # error.log にも書けない。ほかに残せる場所はなく、ここで止めると、空きが戻っても保存できない

    def _lane(self, waiting):
        while True:
            try:
                self.reply(waiting.get())
            except Exception as e:  # 返事を書けなくても、列は止めない。止まると、あとの保存がどれも終わらなくなる
                self._note("保存の返事を画面に渡せませんでした: ", type(e).__name__, type(e).__name__)

    def loop(self, inp):
        lanes = {name: queue.Queue() for name in set(LANES.values())}
        for waiting in lanes.values():
            threading.Thread(target=self._lane, args=(waiting,), daemon=True).start()
        for line in inp:  # アプリが終わると入力が閉じ、ここも終わる
            if line.strip():
                m = json.loads(line)
                if m.get("op") in LANES:
                    lanes[LANES[m["op"]]].put(m)
                else:
                    threading.Thread(target=self.reply, args=(m,), daemon=True).start()


def main(argv):
    out = sys.stdout
    sys.stdout = sys.stderr  # 余計な出力が会話に混ざらないようにする
    demo_mode = "--demo" in argv
    if not demo_mode:
        lock = open(os.path.join(config.data_dir(), "lock"), "w")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            out.write(json.dumps({"event": "fatal", "text": "Andoonはすでに動いています"}, ensure_ascii=False) + "\n")
            out.flush()
            return 1
    h = Host(out, demo_mode)
    h.start()
    h.loop(sys.stdin)
    os._exit(0)
