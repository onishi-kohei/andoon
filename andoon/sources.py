"""Slack / Jira / Confluence から、許可リストにある場所だけを読む。

AI に渡す前に、このファイルの中で「自分に関係あるか」を機械的にふるい分ける。
関係ないものは保存も送信もしない。
"""
import base64
import html
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

BODY_MAX = 1500
CONTEXT_MAX, JIRA_MAX, GITHUB_MAX = 300, 500, 600  # 本文に載せる、1つ分の長さ（それまでの会話、コメントと説明、本文とコメント）
FIRST_LOOKBACK = 24 * 3600
LATE = 30 * 60  # これより古い出来事では、外への書き込みを自動では行わない
THREAD_WINDOW = 3 * 86400


class SourceError(Exception):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    # 転送先に認証ヘッダーを渡さない
    def redirect_request(self, *a, **k):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def when(iso):
    """ISO 形式の時刻を秒に。読めなければ None。"""
    try:
        iso = re.sub(r"Z$", "+00:00", iso or "")
        iso = re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", iso)
        return datetime.fromisoformat(iso).timestamp()
    except (ValueError, TypeError):
        return None


def http_json(method, url, headers, data=None):
    body = None
    headers = dict({"Accept": "application/json"}, **headers)
    if data is not None:
        body = json.dumps(data).encode()
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    host = urllib.parse.urlsplit(url).netloc
    try:
        with _opener.open(req, timeout=30) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        if e.code == 429:
            raise SourceError("%s が混み合っています。少し待って読み直します" % host)
        if e.code in (401, 403):
            raise SourceError("%s に拒否されました (%d)。トークンと権限を確認してください" % (host, e.code))
        raise SourceError("%s がエラーを返しました (%d)" % (host, e.code))
    except (urllib.error.URLError, OSError, ValueError) as e:
        why = str(getattr(e, "reason", e))
        if "CERTIFICATE" in why.upper():
            why = "証明書を確認できません。社内の通信検査が原因かもしれません（README 参照）"
        raise SourceError("%s に接続できません: %s" % (host, why))


# 伏せ字の式は、どれも「入力の長さに比例する時間」で終わる形にしてある。設定した場所に書ける人なら誰でも、
# 空白のない長い文字列を置ける。失敗するたびに並びの終わりまで読み直す式が1つでもあると、裏側が固まる。
_KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)", re.S)
# 最後の (eyJ) は JWT の書き出し。続きは _tokens が調べる（ここに続きまで書くと、JWT にならない eyJ が
# 同じ並びに何度も出たときに、そのたびに並びの終わりまで読むことになる）
_TOKEN = re.compile(r"\b(?:xox[a-z]-[\w-]{8,}|sk-[\w-]{16,}|gh[pousr]_\w{20,}|github_pat_\w{20,}"
                    r"|AKIA[0-9A-Z]{16}|ATATT[\w=-]{20,}|(eyJ))")
_JWT = re.compile(r"eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]*")
_RUN = re.compile(r"[\w-]*")
_SECRET = re.compile(r"(?i)\b(password|passwd|secret|api[_-]?key|token)(\s*[:=]\s*)\S+")
_SECRET_JA = re.compile(r"(パスワード)(\s*(?:[:：=]|は)\s*)\S+")
# 後ろの | は、メールアドレスにならなかった並びを読み飛ばすためのもの。並びのどこから始めても結果は同じ
# （@ は並びの直後にしか来ない）なので、1字ずつずらして試し直さない
_MAIL = re.compile(r"([\w.+-]+@[\w-]+(?:\.[\w-]+)+)|[\w.+-]+")
_PHONE = re.compile(r"(?<!\d)0\d{1,4}-\d{1,4}-\d{3,4}(?!\d)")
_CARD = re.compile(r"(?<!\d)(?:\d{4}[ -]){3}\d{4}(?!\d)")


def _tokens(text):
    out, pos, dead = [], 0, 0
    while True:
        m = _TOKEN.search(text, pos)
        if not m:
            break
        end = m.end()
        if m.group(1):
            # JWT は「eyJ から並びの終わりまで」「.」「10字以上」「.」の形。なれるかどうかは並びの後ろで決まるので、
            # 一度なれなかった並び（dead まで）の中の eyJ は、調べ直さない
            jwt = None
            if m.start() >= dead:
                jwt = _JWT.match(text, m.start())
                dead = jwt.end() if jwt else _RUN.match(text, end).end()
            if not jwt:
                out.append(text[pos:end])
                pos = end
                continue
            end = jwt.end()
        out += [text[pos:m.start()], "[認証情報]"]
        pos = end
    out.append(text[pos:])
    return "".join(out)


def mask(text):
    text = _tokens(_KEY.sub("[秘密鍵]", text))
    text = _SECRET_JA.sub(r"\1\2[認証情報]", _SECRET.sub(r"\1\2[認証情報]", text))
    text = _MAIL.sub(lambda m: "[メール]" if m.group(1) else m.group(0), text)
    return _CARD.sub("[カード番号]", _PHONE.sub("[電話]", text))


SCAN_MAX = 100_000  # 伏せ字をかける長さの上限。返すのは先頭の BODY_MAX 字ほどなので、これより後ろは読まずに捨てる
# 上限を超えた文章を切ってよい所: 空白。秘匿情報の形は空白をまたがないので、切れ端が伏せられないまま残らない
# （秘密鍵は、終わりの行がなくても文末まで伏せる）。数字の直後の空白だけは、カード番号の途中かもしれないので避ける。
# 後ろから探すので、式は逆さの並びに当てる
_BREAK = re.compile(r"[\n\r]|\s(?!\d)")


def clip(text, n=BODY_MAX):
    """伏せてから、先頭の n 字にする。外から来た文章を短くするときは、x[:n] と書かず、必ずこれを使う。

    逆の順にすると、切れ目に当たった秘匿情報の前半が、伏せ字の形に当てはまらずに残る。
    """
    text = (text or "").strip()
    cut = len(text) > SCAN_MAX
    if cut:
        at = _BREAK.search(text[SCAN_MAX::-1])
        text = text[:SCAN_MAX - at.start()] if at else ""  # 切ってよい所がなければ、何も読まない
    text = mask(text)
    return text[:n] + "…（以下省略）" if cut or len(text) > n else text


def person(name):
    """外から来た人の名前は、使う前に必ずこれを通す。表示名は本人が自由に決められ、メールアドレスのこともある。

    文に混ぜてからまとめて伏せるのでは足りない。前の字とつながって（「x.y@」＋名前）、伏せる範囲がずれることがある。
    だれの操作かを見分けるときは、伏せた名前ではなく、ID か、伏せる前の値で比べる。
    """
    return mask(name or "")


# ---------- Slack ----------

class Slack:
    name = "slack"
    API = "https://slack.com/api/"

    def __init__(self, conf, token, store, app_token=""):
        self.c, self.token, self.store, self.app_token = conf, token, store, app_token
        self.names = {}
        self.me = None

    def call(self, method, **params):
        r = http_json("GET", self.API + method + "?" + urllib.parse.urlencode(params),
                      {"Authorization": "Bearer " + self.token})
        return self._ok(method, r)

    @staticmethod
    def _ok(method, r):
        if not r.get("ok"):
            raise SourceError("Slack %s: %s" % (method, r.get("error", "不明なエラー")))
        return r

    def whoami(self):
        if not self.me:
            self.me = self.call("auth.test")
        return self.me

    def open_socket(self):
        """イベントを受け取る接続先をもらう（xapp- トークンを使う）。"""
        r = http_json("POST", self.API + "apps.connections.open", {"Authorization": "Bearer " + self.app_token})
        return self._ok("apps.connections.open", r)["url"]

    def username(self, uid):
        if not uid:
            return "bot"
        if uid not in self.names:
            try:
                u = self.call("users.info", user=uid)["user"]
                p = u.get("profile", {})
                self.names[uid] = person(p.get("display_name") or u.get("real_name")) or uid
            except SourceError:
                return uid
        return self.names[uid]

    def readable(self, text):
        text = re.sub(r"<@(\w+)(?:\|[^>]*)?>", lambda m: "@" + self.username(m.group(1)), text or "")
        text = re.sub(r"<#\w+\|([^>]*)>", r"#\1", text)
        text = re.sub(r"<!(\w+)[^>]*>", r"@\1", text)
        text = re.sub(r"<([^|>]+)\|([^>]+)>", r"\2 (\1)", text)
        text = re.sub(r"<([^>]+)>", r"\1", text)
        return html.unescape(text)

    def pages(self, method, **params):
        out, cursor = [], ""
        for _ in range(10):
            r = self.call(method, limit=200, **dict(params, **({"cursor": cursor} if cursor else {})))
            out += r.get("messages", [])
            cursor = (r.get("response_metadata") or {}).get("next_cursor") or ""
            if not cursor:
                return out
        raise SourceError("Slack の新着が多すぎて読み切れません。channels を絞ってください")

    def tags(self, m, thread):
        """投稿の種類。自分の投稿や入退室の知らせは None。"""
        me = self.whoami()["user_id"]
        text = m.get("text", "")
        if m.get("user") == me or m.get("subtype") in ("channel_join", "channel_leave", "channel_topic", "channel_purpose"):
            return None
        out = []
        if "<@%s" % me in text:
            out.append("mention")
        if re.search(r"<!(here|channel|everyone)", text):
            out.append("broadcast")
        if any(x.get("user") == me and float(x["ts"]) < float(m["ts"]) for x in thread):
            out.append("thread")
        return out

    def build(self, cid, m, th, tags):
        label = self.c["channels"][cid]
        root = m.get("thread_ts", m["ts"])
        before = [x for x in th if float(x["ts"]) < float(m["ts"])][-6:]
        ctx = "\n".join("%s: %s" % (self.username(x.get("user")), clip(self.readable(x.get("text")), CONTEXT_MAX)) for x in before)
        who, text = self.username(m.get("user")), self.readable(m.get("text"))  # who は伏せてある
        base = self.whoami().get("url", "https://slack.com/").rstrip("/")
        names = {"mention": "自分宛て", "broadcast": "全体宛て", "thread": "参加中のスレッド"}
        return {
            "uid": "slack:%s:%s" % (cid, root), "version": m["ts"], "source": "slack", "kind": "slack.message",
            "tags": tags, "place_id": cid, "place": "#" + label, "sender": who, "at": float(m["ts"]),
            "title": clip("%s: %s" % (who, text.replace("\n", " ")), 80),
            "body": clip(("【それまでの会話】\n%s\n\n" % ctx if ctx else "") + "【新着】%s: %s" % (who, text)),
            "url": "%s/archives/%s/p%s" % (base, cid, m["ts"].replace(".", "")),
            "meta": {"why": "・".join(names[t] for t in tags) or "投稿", "channel": cid, "thread_ts": root}}

    def replies(self, cid, root):
        return sorted(self.pages("conversations.replies", channel=cid, ts=root), key=lambda x: float(x["ts"]))

    def my_last(self, th):
        me = self.whoami()["user_id"]
        return max([float(x["ts"]) for x in th if x.get("user") == me] or [0])

    def on_message(self, ev):
        """届いた投稿1件を (出来事, 片づいたもの) にする。許可外の場所はここで捨てる。"""
        cid = ev.get("channel")
        if ev.get("type") != "message" or cid not in self.c["channels"]:
            return [], []
        sub = ev.get("subtype")
        if sub == "message_deleted":
            old = ev.get("previous_message") or {}
            ts = ev.get("deleted_ts") or old.get("ts")
            return [], [("slack:%s:%s" % (cid, old.get("thread_ts", ts)), float(ts), "投稿が消されました")] if ts else []
        if sub in ("message_changed", "message_replied") or not ev.get("ts"):
            return [], []
        root = ev.get("thread_ts", ev["ts"])
        if ev.get("user") == self.whoami()["user_id"]:
            return [], [("slack:%s:%s" % (cid, root), float(ev["ts"]), "あなたが返信しました")]
        th = self.replies(cid, root) if root != ev["ts"] else []
        tags = self.tags(ev, th)
        if tags is None or self.my_last(th) > float(ev["ts"]):
            return [], []
        return [self.build(cid, ev, th, tags)], []

    def fetch(self):
        """接続が切れていた間の分を読み直す。初回は過去にさかのぼらない。"""
        for cid in list(self.c["channels"]):
            now = time.time()
            key = "slack:" + cid
            since = self.store.get(key, now)
            fresh, closed = {}, []
            for m in self.pages("conversations.history", channel=cid, oldest="%.6f" % min(since, now - THREAD_WINDOW)):
                th = []
                if m.get("reply_count"):
                    if max(float(m.get("latest_reply", 0)), float(m["ts"])) <= since:
                        continue
                    th = self.replies(cid, m["ts"])
                mine = self.my_last(th)
                if mine > since:
                    closed.append(("slack:%s:%s" % (cid, m["ts"]), mine, "あなたが返信しました"))
                for x in th or [m]:
                    if float(x["ts"]) <= max(since, mine):
                        continue
                    tags = self.tags(x, th)
                    if tags is not None:
                        fresh[m["ts"]] = (x, th, tags)  # 同じスレッドの連投は最新だけ
            items = [self.build(cid, *v) for v in fresh.values()]
            # 全部読めたチャンネルだけ、次回の起点を進める（取りこぼし防止に2分重ねる）
            yield items, closed, (key, now - 120)

    def post(self, channel, text, thread_ts=None):
        if channel not in self.c["channels"]:
            raise SourceError("許可リストにないチャンネルには送れません")
        text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        body = {"channel": channel, "text": text}
        if thread_ts:
            body["thread_ts"] = thread_ts
        self._ok("chat.postMessage", http_json(
            "POST", self.API + "chat.postMessage", {"Authorization": "Bearer " + self.token}, body))

    def send(self, meta, text):
        self.post(meta.get("channel"), text, meta["thread_ts"])


# ---------- Atlassian ----------

def adf_text(node):
    """Jira の本文 (ADF) をただの文字にする。"""
    if not node:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        return "".join(adf_text(x) for x in node)
    t = node.get("type")
    if t == "text":
        return node.get("text", "")
    if t == "hardBreak":
        return "\n"
    if t == "mention":
        return person(node.get("attrs", {}).get("text"))
    if t == "inlineCard":
        return node.get("attrs", {}).get("url", "")
    s = adf_text(node.get("content"))
    return s + "\n" if t in ("paragraph", "heading", "listItem", "codeBlock", "tableRow") else s


def html_text(s):
    s = re.sub(r"(?is)<(script|style)\b.*?</\1>", "", s or "")
    s = re.sub(r"(?i)<(br|/p|/h\d|/li|/tr|/div)\b[^>]*>", "\n", s)
    return re.sub(r"\n\s*\n+", "\n", html.unescape(re.sub(r"<[^>]+>", "", s))).strip()


def _quote(s):
    return '"%s"' % s.replace("\\", "\\\\").replace('"', '\\"')


class Atlassian:
    name = "atlassian"
    poll = True

    def __init__(self, conf, token, store):
        self.c, self.store = conf, store
        cred = base64.b64encode(("%s:%s" % (conf["email"], token)).encode()).decode()
        self.h = {"Authorization": "Basic " + cred}
        self.me = None

    def get(self, path, **params):
        return http_json("GET", self.c["site"] + path + "?" + urllib.parse.urlencode(params), self.h)

    def whoami(self):
        if not self.me:
            self.me = self.get("/rest/api/3/myself")["accountId"]
        return self.me

    def jql(self, jql, fields):
        out, token = [], None
        for _ in range(5):
            p = {"jql": jql, "fields": fields, "maxResults": 50}
            if token:
                p["nextPageToken"] = token
            r = self.get("/rest/api/3/search/jql", **p)
            out += r.get("issues", [])
            nxt = r.get("nextPageToken")
            if not nxt or nxt == token or r.get("isLast"):
                return out
            token = nxt
        raise SourceError("Jira の更新が多すぎて読み切れません。jira_projects を絞ってください")

    def _minutes(self, key, now):
        since = self.store.get(key, now - FIRST_LOOKBACK)
        return max(5, int((now - since) / 60) + 2)

    def fetch(self):
        if self.c["jira_projects"]:
            yield from self._jira()
        if self.c["confluence_spaces"]:
            yield from self._confluence()

    def _jira(self):
        now, key, closed = time.time(), "jira", []
        scope = "project in (%s)" % ",".join(_quote(p) for p in self.c["jira_projects"])
        items = []
        fields = "summary,status,priority,duedate,assignee,description,comment,updated"
        # Jira は手元の Mac へ直接は通知できないので、変化があったかだけを短い間隔で見る
        for i in self.jql('%s AND (assignee = currentUser() OR watcher = currentUser() OR reporter = currentUser())'
                          ' AND updated >= "-%dm" ORDER BY updated DESC' % (scope, self._minutes(key, now)), fields):
            f = i["fields"]
            if ((f.get("status") or {}).get("statusCategory") or {}).get("key") == "done":
                closed += [(p + i["key"], None, "課題が完了しました") for p in ("jira:", "jira-due:")]
                continue
            comments = ((f.get("comment") or {}).get("comments") or [])[-3:]
            last = comments[-1] if comments else None
            if last and (last.get("author") or {}).get("accountId") == self.whoami() \
                    and last.get("updated") == f.get("updated"):
                closed.append(("jira:" + i["key"], None, "あなたがコメントしました"))
                continue
            lines = ["状態: %s / 期限: %s / 担当: %s" % (
                (f.get("status") or {}).get("name", "-"), f.get("duedate") or "なし",
                person((f.get("assignee") or {}).get("displayName")) or "なし")]
            for c in comments:
                lines.append("コメント %s: %s" % (person((c.get("author") or {}).get("displayName")) or "?",
                                              clip(adf_text(c.get("body")), JIRA_MAX)))
            lines.append("説明: " + clip(adf_text(f.get("description")), JIRA_MAX))
            it = self._issue(i, "jira:" + i["key"], f.get("updated", ""), "\n".join(lines), "更新あり", "jira.updated", ["updated"])
            it["sender"] = person(((last or {}).get("author") or {}).get("displayName"))
            it["at"] = when(f.get("updated"))
            items.append(it)
        # 期限は日付だけで分かるので AI を使わない
        for i in self.jql("%s AND assignee = currentUser() AND statusCategory != Done AND duedate <= %dd"
                          % (scope, self.c["due_within_days"]), "summary,duedate,status"):
            f = i["fields"]
            # 期限前と当日以降の2段階で知らせる
            stage = "due" if f["duedate"] <= time.strftime("%Y-%m-%d") else "soon"
            left = "期限切れ（%s）" % f["duedate"] if f["duedate"] < time.strftime("%Y-%m-%d") else \
                "今日が期限" if stage == "due" else "期限は %s" % f["duedate"]
            it = self._issue(i, "jira-due:" + i["key"], f["duedate"] + ":" + stage, left,
                             "期限が近い", "jira.due", [stage])
            it["meta"]["due"] = f["duedate"]
            items.append(it)
        yield items, closed, (key, now)

    def _issue(self, i, uid, version, body, why, kind, tags):
        project = i["key"].rsplit("-", 1)[0]
        return {"uid": uid, "version": version, "source": "jira", "kind": kind, "tags": tags,
                "place_id": project, "place": project,
                "title": clip("%s %s" % (i["key"], i["fields"].get("summary", "")), 100),
                "body": clip(body), "url": "%s/browse/%s" % (self.c["site"], i["key"]),
                "meta": {"why": why, "issue": i["key"]}}

    def _confluence(self):
        now, key = time.time(), "confluence"
        cql = 'space in (%s) AND mention = currentUser() AND lastmodified >= now("-%dm") ORDER BY lastmodified DESC' % (
            ",".join(_quote(s) for s in self.c["confluence_spaces"]), self._minutes(key, now))
        r = self.get("/wiki/rest/api/content/search", cql=cql, limit=25, expand="version,space,body.view")
        items = []
        for p in r.get("results", []):
            v = p.get("version") or {}
            if (v.get("by") or {}).get("accountId") == self.whoami():
                continue
            text = html_text(((p.get("body") or {}).get("view") or {}).get("value"))
            items.append({
                "uid": "confluence:" + str(p["id"]), "version": str(v.get("number", 1)), "source": "confluence",
                "kind": "confluence.mention", "tags": [], "place_id": (p.get("space") or {}).get("key", ""),
                "sender": person((v.get("by") or {}).get("displayName")), "at": when(v.get("when")),
                "place": person((p.get("space") or {}).get("name")) or "Confluence", "title": clip(p.get("title", ""), 100),
                "body": clip(text), "url": self.c["site"] + "/wiki" + (p.get("_links") or {}).get("webui", ""),
                "meta": {"why": "あなたへのメンション"}})
        yield items, [], (key, now)

    def send(self, meta, text):
        issue = meta.get("issue", "")
        if issue.rsplit("-", 1)[0] not in self.c["jira_projects"]:
            raise SourceError("許可リストにないプロジェクトには送れません")
        paras = [{"type": "paragraph", "content": [{"type": "text", "text": line}] if line else []}
                 for line in text.split("\n")]
        http_json("POST", "%s/rest/api/3/issue/%s/comment" % (self.c["site"], issue), self.h,
                  {"body": {"type": "doc", "version": 1, "content": paras}})

    def transition(self, meta, status):
        issue = meta.get("issue", "")
        if issue.rsplit("-", 1)[0] not in self.c["jira_projects"]:
            raise SourceError("許可リストにないプロジェクトは変更できません")
        ts = self.get("/rest/api/3/issue/%s/transitions" % issue).get("transitions", [])
        want = status.strip().lower()
        hit = [t for t in ts if want in (t.get("name", "").lower(), (t.get("to") or {}).get("name", "").lower())]
        if not hit:
            raise SourceError("「%s」には変更できません。いま選べるのは: %s" % (
                status, "、".join((t.get("to") or {}).get("name", t.get("name", "?")) for t in ts) or "なし"))
        http_json("POST", "%s/rest/api/3/issue/%s/transitions" % (self.c["site"], issue), self.h,
                  {"transition": {"id": hit[0]["id"]}})


# ---------- GitHub ----------

class GitHub:
    """通知 API を、許可したリポジトリごとに読む。許可していないリポジトリの通知は取りに行かない。"""
    name = "github"
    poll = True
    API = "https://api.github.com"
    REASONS = {"review_requested": "レビュー依頼", "mention": "メンション", "team_mention": "メンション", "comment": "コメント",
               "assign": "担当になった", "author": "自分のPR・Issueへの動き", "ci_activity": "CI の結果",
               "state_change": "状態の変化"}

    def __init__(self, conf, token, store):
        self.c, self.store = conf, store
        self.h = {"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json",
                  "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "andoon"}
        self.me = None

    def get(self, url, **params):
        if not url.startswith(self.API + "/"):
            raise SourceError("GitHub の応答に想定外の宛先がありました")
        return http_json("GET", url + ("?" + urllib.parse.urlencode(params) if params else ""), self.h)

    def whoami(self):
        if not self.me:
            self.me = self.get(self.API + "/user")["login"]
        return self.me

    def fetch(self):
        for repo in list(self.c["repos"]):
            now, key, items, closed = time.time(), "github:" + repo, [], []
            since = datetime.fromtimestamp(self.store.get(key, now - FIRST_LOOKBACK), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            for t in self.get("%s/repos/%s/notifications" % (self.API, repo), all="true", since=since, per_page=50):
                it = self._thread(repo, t)
                if it and it.pop("_closed", False):
                    closed.append((it["uid"], None, "PR・Issue が閉じられました"))
                elif it:
                    items.append(it)
            yield items, closed, (key, now - 60)

    def _thread(self, repo, t):
        sub, reason = t.get("subject") or {}, t.get("reason", "")
        tag = "mention" if reason == "team_mention" else reason
        detail = self.get(sub["url"]) if sub.get("url") else {}
        last = sub.get("latest_comment_url")
        comment = self.get(last) if last and last != sub.get("url") else {}
        actor = ((comment or detail).get("user") or {}).get("login", "")
        if actor == self.whoami() and reason != "ci_activity":
            return None  # 自分の操作で届いた通知
        actor = person(actor)  # 自分かどうかを比べたあとで伏せる
        number = detail.get("number")
        lines = ["種類: %s / 理由: %s" % ({"PullRequest": "プルリクエスト", "Issue": "Issue"}.get(sub.get("type"), sub.get("type", "?")),
                                       self.REASONS.get(reason, reason))]
        if detail.get("body"):
            lines.append("本文: " + clip(detail["body"], GITHUB_MAX))
        if comment.get("body"):
            lines.append("最新のコメント %s: %s" % (actor, clip(comment["body"], GITHUB_MAX)))
        return {"uid": "github:%s:%s" % (repo, t["id"]), "version": t.get("updated_at", ""), "source": "github",
                "kind": "github.notification", "tags": [tag], "place_id": repo, "place": repo, "sender": actor,
                "at": when(t.get("updated_at")), "_closed": detail.get("state") == "closed",
                "title": clip("%s%s %s" % (repo.split("/")[1], "#%s" % number if number else "", sub.get("title", "")), 100),
                "body": clip("\n".join(lines)),
                "url": comment.get("html_url") or detail.get("html_url") or "https://github.com/%s" % repo,
                "meta": {"why": self.REASONS.get(reason, reason), "repo": repo, "number": number}}

    def send(self, meta, text):
        if meta.get("repo") not in self.c["repos"]:
            raise SourceError("許可リストにないリポジトリには送れません")
        if not meta.get("number"):
            raise SourceError("この通知にはコメントできる先がありません")
        http_json("POST", "%s/repos/%s/issues/%s/comments" % (self.API, meta["repo"], meta["number"]), self.h, {"body": text})
