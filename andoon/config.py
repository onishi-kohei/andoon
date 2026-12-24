"""設定と秘密情報。トークンは設定ファイルに書かず macOS キーチェーンに置く。"""
import copy
import json
import os
import re
import subprocess
import sys

SERVICE = "andoon"

DEFAULTS = {
    "about_me": "",
    "watch_seconds": 60,
    "gather_seconds": 20,
    "work_hours": ["09:00", "19:00"],
    "workdays": [0, 1, 2, 3, 4],
    "notify": True,
    "retention_days": 7,
    "claude_path": "claude",
    "keep_awake": False,
    "budget": {"daily_usd": 10.0, "monthly_usd": 150.0, "call_usd": 1.0, "tool_call_usd": 3.0},
    "slack": {"enabled": True, "channels": {}},
    "atlassian": {"enabled": True, "site": "", "email": "", "jira_projects": [],
                  "confluence_spaces": [], "due_within_days": 2},
    "github": {"enabled": True, "repos": []},
    "work_folders": {},
}

# 0.2 までの設定にあり、いまはワークフロー側で決める項目。読むときに捨てる
LEGACY = {"": ["remind_minutes", "brief_time", "allow_send", "models"],
          "budget": ["triage_call_usd", "work_call_usd", "auto_tasks_per_day"],
          "slack": ["keywords", "include_broadcast"]}


class ConfigError(Exception):
    pass


def data_dir():
    d = os.environ.get("ANDOON_HOME") or os.path.expanduser(
        "~/Library/Application Support/Andoon/data")
    os.makedirs(d, mode=0o700, exist_ok=True)
    os.chmod(d, 0o700)
    return d


def _merge(base, over, path=""):
    for k, v in over.items():
        if k not in base:
            raise ConfigError("設定に知らない項目があります: %s%s" % (path, k))
        free_form = path + k in ("slack.channels", "work_folders")
        if isinstance(base[k], dict) and not free_form:
            if not isinstance(v, dict):
                raise ConfigError("%s%s は {} の形で書いてください" % (path, k))
            _merge(base[k], v, path + k + ".")
        else:
            want = type(base[k])
            ok = (isinstance(v, (int, float)) and not isinstance(v, bool)
                  if want in (int, float) else isinstance(v, want))
            if not ok:
                raise ConfigError("%s%s の値の形が違います" % (path, k))
            base[k] = v
    return base


def hhmm(s, name="時刻"):
    try:
        h, m = s.split(":")
        h, m = int(h), int(m)
        assert 0 <= h < 24 and 0 <= m < 60
        return h * 60 + m
    except Exception:
        raise ConfigError("%s は 09:00 の形で書いてください" % name)


def parse(raw):
    c = _merge(copy.deepcopy(DEFAULTS), raw)
    if len(c["work_hours"]) != 2:
        raise ConfigError("勤務時間は開始と終了の2つです")
    c["_start"], c["_end"] = (hhmm(x, "勤務時間") for x in c["work_hours"])
    if c["_start"] >= c["_end"]:
        raise ConfigError("勤務時間は開始を終了より前にしてください")
    if c["watch_seconds"] < 60:
        raise ConfigError("Jira・Confluence・GitHub を見る間隔は60秒以上にしてください")
    if not 0 <= c["gather_seconds"] <= 600:
        raise ConfigError("待ち時間の値が正しくありません")
    if any(not 0 < v for v in c["budget"].values()):
        raise ConfigError("費用の上限は0より大きくしてください")
    if c["retention_days"] < 1:
        raise ConfigError("保存日数は1以上にしてください")
    site = c["atlassian"]["site"].rstrip("/")
    if site and not (site.startswith("https://") and site.endswith(".atlassian.net")):
        raise ConfigError("Atlassian のサイトは https://会社名.atlassian.net の形です")
    c["atlassian"]["site"] = site
    for r in c["github"]["repos"]:
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", r, re.A):
            raise ConfigError("GitHub のリポジトリは 持ち主/名前 の形です: %s" % r)
    return c


def path():
    return os.path.join(data_dir(), "config.json")


def load():
    if not os.path.exists(path()):
        return parse({})  # 見る場所が空なので、何も読まない
    try:
        with open(path(), encoding="utf-8") as f:
            raw = json.load(f)
        for where, keys in LEGACY.items():
            d = raw.get(where, {}) if where else raw
            for k in keys:
                d.pop(k, None)
    except (ValueError, AttributeError) as e:
        raise ConfigError("config.json の書式が正しくありません: %s" % e)
    return parse(raw)


def write_json(p, obj):
    tmp = p + ".tmp"
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, p)


def save(c):
    write_json(path(), {k: v for k, v in c.items() if not k.startswith("_")})


# キーチェーンの項目名と、それぞれのトークンの書き出し
SECRETS = {"slack": "xoxp-", "slack_app": "xapp-", "atlassian": "", "github": "ghp_"}


def secret(name):
    """Mac 以外（開発用）では環境変数だけを見る。"""
    env = os.environ.get("ANDOON_%s_TOKEN" % name.upper())
    if env:
        return env
    if sys.platform != "darwin":
        return ""
    r = subprocess.run(["/usr/bin/security", "find-generic-password", "-s", SERVICE, "-a", name, "-w"],
                       capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else ""


def set_secret(name, value):
    value = value.strip()
    if name not in SECRETS or not re.fullmatch(r"[\w=.+/-]{10,1000}", value, re.A):
        raise ConfigError("トークンの形が正しくありません")
    if not value.startswith(SECRETS[name]):
        raise ConfigError("ここには %s で始まるトークンを入れてください" % SECRETS[name])
    if sys.platform != "darwin":
        raise ConfigError("キーチェーンは Mac でだけ使えます")
    # 値を引数に置くと他のプロセスから見えるので、標準入力で渡す
    r = subprocess.run(["/usr/bin/security", "-i"], capture_output=True, text=True,
                       input='add-generic-password -U -s %s -a %s -w "%s"\n' % (SERVICE, name, value))
    if r.returncode or secret(name) != value:
        raise ConfigError("キーチェーンに保存できませんでした")
