"""SQLite。状態はすべてこの Mac の中だけに置く。"""
import contextlib
import json
import os
import sqlite3
import threading
import time
from datetime import datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS items(
  id INTEGER PRIMARY KEY, uid TEXT, version TEXT, source TEXT, kind TEXT, tags TEXT, place_id TEXT,
  place TEXT, sender TEXT, title TEXT, body TEXT, url TEXT, meta TEXT, at REAL, created REAL,
  UNIQUE(uid, version));
CREATE TABLE IF NOT EXISTS notices(
  id INTEGER PRIMARY KEY, item_id INTEGER, run_id INTEGER, wf_name TEXT, title TEXT, text TEXT,
  url TEXT, place TEXT, state TEXT DEFAULT 'open', created REAL);
CREATE TABLE IF NOT EXISTS runs(
  id INTEGER PRIMARY KEY, wf_id TEXT, wf_name TEXT, item_id INTEGER, title TEXT,
  state TEXT DEFAULT 'queued', step INTEGER DEFAULT 0, steps TEXT, ctx TEXT, trail TEXT DEFAULT '[]',
  pending TEXT, pending_label TEXT, note TEXT, error TEXT, always INTEGER DEFAULT 0,
  late INTEGER DEFAULT 0, test INTEGER DEFAULT 0, not_before REAL DEFAULT 0, created REAL, updated REAL);
CREATE TABLE IF NOT EXISTS usage(
  id INTEGER PRIMARY KEY, kind TEXT, usd REAL, settled INTEGER DEFAULT 0, day TEXT, created REAL);
CREATE TABLE IF NOT EXISTS log(id INTEGER PRIMARY KEY, created REAL, kind TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
"""


class BudgetError(Exception):
    pass


def today():
    return datetime.now().strftime("%Y-%m-%d")


class Store:
    def __init__(self, folder):
        for old in ("andoon.db", "andoon.db-journal"):  # 0.2 までのデータは形が違うので引き継がない
            try:
                os.remove(os.path.join(folder, old))
            except OSError:
                pass
        path = os.path.join(folder, "andoon3.db")
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA secure_delete=ON")
        self.db.executescript(SCHEMA)
        os.chmod(path, 0o600)

    def q(self, sql, *a):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, a).fetchall()]

    def one(self, sql, *a):
        rows = self.q(sql, *a)
        return rows[0] if rows else None

    def run(self, sql, *a):
        """変更した行数を返す。"""
        with self.lock:
            return self.db.execute(sql, a).rowcount

    def insert(self, sql, *a):
        with self.lock:
            return self.db.execute(sql, a).lastrowid

    @contextlib.contextmanager
    def together(self):
        """中の書き込みを、まとめて成功か失敗にする。途中で失敗したら、どれも残さない。"""
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield
                self.db.execute("COMMIT")
            except BaseException:
                if self.db.in_transaction:  # 空きがないときなどは、SQLite が先に取り消していることがある
                    self.db.execute("ROLLBACK")
                raise

    def get(self, k, default=None):
        r = self.one("SELECT v FROM kv WHERE k=?", k)
        return json.loads(r["v"]) if r else default

    def set(self, k, v):
        self.run("INSERT INTO kv VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                 k, json.dumps(v))

    def log(self, kind, text):
        self.run("INSERT INTO log(created,kind,text) VALUES(?,?,?)", time.time(), kind, text)

    def add_item(self, it):
        """新しければ行番号、すでにあれば None。"""
        with self.lock:
            if self.one("SELECT id FROM items WHERE uid=? AND version=?", it["uid"], it["version"]):
                return None
            return self.insert(
                "INSERT INTO items(uid,version,source,kind,tags,place_id,place,sender,title,body,url,meta,at,created)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                it["uid"], it["version"], it["source"], it["kind"], json.dumps(it.get("tags", [])),
                it.get("place_id", ""), it["place"], it.get("sender", ""), it["title"], it["body"], it["url"],
                json.dumps(it.get("meta", {}), ensure_ascii=False), it.get("at") or time.time(), time.time())

    def item(self, item_id):
        r = self.one("SELECT * FROM items WHERE id=?", item_id) if item_id else None
        if r:
            r["tags"], r["meta"] = json.loads(r["tags"] or "[]"), json.loads(r["meta"] or "{}")
        return r

    # 費用: 呼ぶ前に上限額を仮押さえし、終わったら実額に直す。
    # 途中で落ちても仮押さえが残るので、上限を超える側には倒れない。
    def reserve(self, kind, usd, daily, monthly):
        with self.lock:
            d, m = self.spent()
            if d + usd > daily + 1e-9:
                raise BudgetError("今日の上限 $%.2f に達しました" % daily)
            if m + usd > monthly + 1e-9:
                raise BudgetError("今月の上限 $%.2f に達しました" % monthly)
            return self.insert("INSERT INTO usage(kind,usd,day,created) VALUES(?,?,?,?)",
                               kind, usd, today(), time.time())

    def settle(self, rid, usd):
        self.run("UPDATE usage SET usd=?, settled=1 WHERE id=?", usd, rid)

    def spent(self):
        t = today()
        r = self.one("SELECT COALESCE(SUM(CASE WHEN day=? THEN usd END),0) d,"
                     " COALESCE(SUM(usd),0) m FROM usage WHERE substr(day,1,7)=?", t, t[:7])
        return r["d"], r["m"]

    def cleanup(self, days):
        """期限を過ぎた本文・知らせ・実行の記録を消す。重複を防ぐための識別子だけ残す。"""
        old = time.time() - days * 86400
        self.run("UPDATE items SET body='',title='',sender='',meta='{}' WHERE created<?", old)
        self.run("DELETE FROM notices WHERE created<?", old)
        self.run("DELETE FROM runs WHERE updated<? AND state<>'running'", old)
        self.run("DELETE FROM log WHERE created<?", old)
