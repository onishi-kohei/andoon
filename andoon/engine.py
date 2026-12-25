"""Claude Code を部品として呼ぶ。

AI には外部サービスへの接続もツールも渡さない。見せるのは標準入力で渡した文字だけ。
（本人が頼んだフォルダ調査のときだけ、そのフォルダの読み取りを許す）
"""
import json
import os
import shutil
import subprocess
import sys

from .sources import clip

ERROR_MAX = 200  # 記録に残す、失敗の文の長さ
FLAGS = ["--safe-mode", "--strict-mcp-config", "--no-session-persistence",
         "--disable-slash-commands", "--max-budget-usd", "--json-schema", "--tools",
         "--restricted", "--system-prompt", "--permission-mode", "--allowedTools"]

# やることごとの権限。text はツールなし、read は読むだけ、edit はそのフォルダでの編集とコマンド実行まで
TOOLS = {"read": ["--restricted", "--tools", "Read,Grep,Glob"],
         "edit": ["--restricted", "--tools", "Read,Grep,Glob,Edit,Write,Bash", "--permission-mode", "acceptEdits"]}
TIMEOUT = {"text": 240, "read": 600, "edit": 900}


class EngineError(Exception):
    pass


def find_claude(name):
    """アプリから起動すると PATH が最小限になるので、よくある場所とログインシェルも探す。"""
    if os.path.isabs(name):
        return name
    home = os.path.expanduser("~")
    path = os.pathsep.join([os.environ.get("PATH", ""), home + "/.local/bin", home + "/.claude/local",
                            "/opt/homebrew/bin", "/usr/local/bin"])
    found = shutil.which(name, path=path)
    if not found and sys.platform == "darwin":
        try:
            r = subprocess.run(["/bin/zsh", "-ilc", 'command -v -- "$0"', name], capture_output=True, text=True,
                               timeout=15, stdin=subprocess.DEVNULL)
            line = (r.stdout.strip().splitlines() or [""])[-1]
            found = line if os.path.isabs(line) else None
        except (OSError, subprocess.TimeoutExpired):
            pass
    return found or name


class Claude:
    def __init__(self, conf, store, folder):
        self.c, self.store = conf, store
        self.empty = os.path.join(folder, "empty")  # 何も置かない作業場所
        os.makedirs(self.empty, exist_ok=True)
        self._found = {}

    @property
    def path(self):
        name = self.c["claude_path"]
        if name not in self._found:
            p = find_claude(name)
            if not os.path.isabs(p):
                return p  # 見つからない間は、次に呼ばれたときに探し直す
            self._found[name] = p
        return self._found[name]

    def env(self):
        # claude と同じ場所にある node も見つかるようにする
        return dict(os.environ, PATH=os.path.dirname(self.path) + os.pathsep + os.environ.get("PATH", "/usr/bin:/bin"))

    def command(self, system, schema, model, cap, access="text", connectors=""):
        cmd = [self.path, "-p", "--output-format", "json", "--no-session-persistence", "--disable-slash-commands",
               "--model", model, "--max-budget-usd", str(cap), "--system-prompt", system,
               "--json-schema", json.dumps(schema, ensure_ascii=False)]
        cmd += TOOLS[access] if access != "text" else ["--tools", ""]
        allow = ["Read", "Grep", "Glob", "Edit", "Write", "Bash"] if access == "edit" else []
        if connectors:
            # 本人の Claude Code に入っているコネクタを読み込み、名前を挙げたものだけ使わせる
            allow += ["mcp__" + name for name in connectors.split(",")]
        else:
            cmd += ["--safe-mode", "--strict-mcp-config"]
        return cmd + (["--allowedTools", ",".join(allow)] if allow else [])

    def ask(self, kind, system, prompt, schema, access="text", folder=None, model="haiku", connectors=""):
        b = self.c["budget"]
        cap = b["call_usd"] if access == "text" and not connectors else b["tool_call_usd"]
        rid = self.store.reserve(kind, cap, b["daily_usd"], b["monthly_usd"])
        try:
            r = subprocess.run(self.command(system, schema, model, cap, access, connectors),
                               input=prompt, capture_output=True, text=True, encoding="utf-8",
                               timeout=TIMEOUT[access], cwd=folder if access != "text" else self.empty, env=self.env())
        except subprocess.TimeoutExpired:
            raise EngineError("Claude Code の応答が時間内に返りませんでした")  # 実額不明なので仮押さえのまま
        except OSError as e:
            self.store.settle(rid, 0)
            raise EngineError("Claude Code を起動できません: %s" % e)
        try:
            out = json.loads(r.stdout)
            assert isinstance(out, dict)
        except (ValueError, AssertionError):
            raise EngineError("Claude Code: " + clip(r.stderr or r.stdout or "応答なし", ERROR_MAX))
        if isinstance(out.get("total_cost_usd"), (int, float)):
            self.store.settle(rid, out["total_cost_usd"])
        if out.get("is_error") or "structured_output" not in out:
            raise EngineError("Claude Code: " + clip(str(out.get("result") or out.get("subtype") or "結果なし"), ERROR_MAX))
        return out["structured_output"]

    def check(self):
        """足りないフラグを返す。古い Claude Code では隔離できないので起動させない。"""
        try:
            h = subprocess.run([self.path, "--help"], capture_output=True, text=True, timeout=30, env=self.env()).stdout
        except (OSError, subprocess.TimeoutExpired) as e:
            raise EngineError("Claude Code を起動できません: %s" % e)
        return [f for f in FLAGS if f not in h]
