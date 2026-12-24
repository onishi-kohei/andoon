"""Slack Socket Mode。こちらからつなぎに行くので、Mac を外部に公開しない。

標準ライブラリだけで動かすための、必要最小限の WebSocket クライアントを含む。
"""
import base64
import hashlib
import http.client
import json
import os
import socket
import ssl
import struct
import threading
import time
import urllib.parse
import urllib.request

MAX_MESSAGE = 4 * 1024 * 1024


class WSClosed(Exception):
    pass


class WebSocket:
    def __init__(self, url, timeout=60):
        u = urllib.parse.urlsplit(url)
        secure = u.scheme == "wss"
        port = u.port or (443 if secure else 80)
        proxy = None if urllib.request.proxy_bypass(u.hostname) else urllib.request.getproxies().get("https" if secure else "http")
        host, hport = u.hostname, port
        if proxy:
            p = urllib.parse.urlsplit(proxy if "://" in proxy else "http://" + proxy)
            host, hport = p.hostname, p.port or 80
        conn = (http.client.HTTPSConnection(host, hport, timeout=timeout, context=ssl.create_default_context())
                if secure else http.client.HTTPConnection(host, hport, timeout=timeout))
        if proxy:
            conn.set_tunnel(u.hostname, port)
        conn.connect()
        self.sock = conn.sock
        self.lock = threading.Lock()
        key = base64.b64encode(os.urandom(16)).decode()
        path = (u.path or "/") + ("?" + u.query if u.query else "")
        self.sock.sendall(("GET %s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                           "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n" % (path, u.netloc, key)).encode())
        head = b""
        while not head.endswith(b"\r\n\r\n"):
            head += self._read(1)
            if len(head) > 16384:
                raise WSClosed("接続の応答が長すぎます")
        want = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest())
        lines = head.split(b"\r\n")
        got = dict((ln.split(b":", 1)[0].strip().lower(), ln.split(b":", 1)[1].strip()) for ln in lines[1:] if b":" in ln)
        if b" 101 " not in lines[0] + b" " or got.get(b"sec-websocket-accept") != want:
            self.close()
            raise WSClosed("接続できません: " + lines[0].decode("latin1"))

    def _read(self, n):
        out = b""
        while len(out) < n:
            chunk = self.sock.recv(n - len(out))
            if not chunk:
                raise WSClosed("切断されました")
            out += chunk
        return out

    def _send(self, op, data):
        n, key = len(data), os.urandom(4)
        head = bytes([0x80 | op])
        head += bytes([0x80 | n]) if n < 126 else bytes([0xFE]) + struct.pack(">H", n) if n < 65536 else bytes([0xFF]) + struct.pack(">Q", n)
        with self.lock:
            self.sock.sendall(head + key + bytes(b ^ key[i % 4] for i, b in enumerate(data)))

    def send(self, text):
        self._send(1, text.encode())

    def recv(self):
        parts = b""
        while True:
            a, b = self._read(2)
            op, n = a & 15, b & 127
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            if n + len(parts) > MAX_MESSAGE:
                raise WSClosed("受信データが大きすぎます")
            mask = self._read(4) if b & 128 else None
            data = self._read(n)
            if mask:
                data = bytes(x ^ mask[i % 4] for i, x in enumerate(data))
            if op == 8:
                raise WSClosed("相手が切断しました")
            if op == 9:
                self._send(10, data)
            elif op in (0, 1, 2):
                parts += data
                if a & 128:
                    return parts.decode("utf-8", "replace")

    def close(self):
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()


class SocketMode:
    """つながっている間 on_event(event) を呼ぶ。切れたら自分でつなぎ直す。"""

    def __init__(self, open_url, on_event, on_connect):
        self.open_url, self.on_event, self.on_connect = open_url, on_event, on_connect
        self.state, self.error, self.ws = "connecting", None, None
        self._stop, self._kick = threading.Event(), threading.Event()

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()
        return self

    def stop(self):
        self._stop.set()
        self.kick()

    def kick(self):
        """いまの接続を捨てて、すぐつなぎ直す（スリープ復帰時など）。"""
        self._kick.set()
        if self.ws:
            self.ws.close()

    def _run(self):
        wait = 1
        while not self._stop.is_set():
            self._kick.clear()
            began = time.time()
            try:
                self.state = "connecting"
                self.ws = WebSocket(self.open_url())
                self._listen()
            except Exception as e:  # 通信の失敗は種類を問わず、つなぎ直す
                self.error = str(e) or type(e).__name__
            finally:
                if self.ws:
                    self.ws.close()
                    self.ws = None
            if self._stop.is_set():
                break
            self.state = "connecting" if time.time() - began > 60 else "error"
            wait = 1 if time.time() - began > 60 else min(wait * 2, 120)
            self._kick.wait(wait)
        self.state = "off"

    def _listen(self):
        while not self._stop.is_set():
            m = json.loads(self.ws.recv())
            if m.get("envelope_id"):
                self.ws.send(json.dumps({"envelope_id": m["envelope_id"]}))  # 3秒以内に受領を返す
            if m.get("type") == "hello":
                self.state, self.error = "connected", None
                self.on_connect()
            elif m.get("type") == "disconnect":
                self.error = m.get("reason")
                if m.get("reason") == "link_disabled":
                    raise WSClosed("Slack アプリの Socket Mode がオフです")
                return
            elif m.get("type") == "events_api":
                self.on_event((m.get("payload") or {}).get("event") or {})
