"""設定と秘密情報。トークンは設定ファイルに書かず macOS キーチェーンに置く。"""
import copy
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time

SERVICE = "andoon"
# アプリの名前が「見回り番（Mimawari）」だったころの置き場所。初回の起動で引き継ぐために読む（legacy.py）
OLD_SERVICE = "mimawari"
OLD_DIR = "~/Library/Application Support/Mimawari/data"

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


def old_dir():
    """以前の名前の保存先。保存先を差し替えているとき（開発・テスト）は、こちらも明示されたときだけ見る。
    そうしないと、テストが本人の以前の設定やキーチェーンに触れてしまう。"""
    if os.environ.get("ANDOON_LEGACY_HOME"):
        return os.environ["ANDOON_LEGACY_HOME"]
    return None if os.environ.get("ANDOON_HOME") else os.path.expanduser(OLD_DIR)


def _finite(v):
    """無限大と NaN は、大小の比べ方をすり抜ける（見る間隔なら、次に見る時刻が来なくなる）。"""
    try:
        return math.isfinite(v)
    except OverflowError:  # 桁の多すぎる整数。小数にできないので、使う所で計算が止まる
        return False


def _whole(v):
    """整数にして返す。整数と言えなければ None。

    90.0 は 90 にする。書いた人の意図も、画面の読み方も同じなので、直させる理由がない。90.5 は丸めない（どちらに倒すかを
    勝手に決めることになる）。64 ビットに入らない数は、画面が読めない（1つでもあると、設定画面が開かない）。
    """
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not _finite(v) or v != int(v):
        return None
    return int(v) if -2 ** 63 <= int(v) < 2 ** 63 else None


def _merge(base, over, path="", skipped=None):
    """skipped を渡すと、読めない項目で止まらずに、その項目だけ飛ばして名前と理由を控える。"""
    for k, v in over.items():
        try:
            if k not in base:
                raise ConfigError("設定に知らない項目があります: %s%s" % (path, k))
            free_form = path + k in ("slack.channels", "work_folders")
            if isinstance(base[k], dict) and not free_form:
                if not isinstance(v, dict):
                    raise ConfigError("%s%s は {} の形で書いてください" % (path, k))
                _merge(base[k], v, path + k + ".", skipped)
            else:
                want = type(base[k])
                ok = (isinstance(v, (int, float)) and not isinstance(v, bool)
                      if want in (int, float) else isinstance(v, want))
                if not ok:
                    raise ConfigError("%s%s の値の形が違います" % (path, k))
                if want in (int, float) and not _finite(v):
                    raise ConfigError("%s%s は限りのある数にしてください" % (path, k))
                if want is int:
                    v = _whole(v)
                    if v is None:
                        raise ConfigError("%s%s は、大きすぎない整数にしてください" % (path, k))
                base[k] = v
        except ConfigError as e:
            if skipped is None:
                raise
            skipped.append("%s%s（%s）" % (path, k, e))
            if k == "enabled" and isinstance(base.get(k), bool):
                base[k] = False  # オンかオフか読めないサービスは、読みに行かない側に倒す。もとからない場所には足さない
    return base


def hhmm(s, name="時刻"):
    try:
        h, m = s.split(":")
        h, m = int(h), int(m)
        assert 0 <= h < 24 and 0 <= m < 60
        return h * 60 + m
    except Exception:
        raise ConfigError("%s は 09:00 の形で書いてください" % name)


def _hours(v):
    if len(v) != 2:
        raise ConfigError("勤務時間は開始と終了の2つです")
    if hhmm(v[0], "勤務時間") >= hhmm(v[1], "勤務時間"):
        raise ConfigError("勤務時間は開始を終了より前にしてください")


def _watch(v):
    if v < 60:
        raise ConfigError("Jira・Confluence・GitHub を見る間隔は60秒以上にしてください")


def _gather(v):
    if not 0 <= v <= 600:
        raise ConfigError("待ち時間の値が正しくありません")


def _usd(v):
    if not 0 < v:
        raise ConfigError("費用の上限は0より大きくしてください")


def _days(v):
    if v < 1:
        raise ConfigError("保存日数は1以上にしてください")


BAD_DAYS = "曜日は 0（月）から 6（日）の整数で書いてください"


# ここへメールアドレスと API トークンを付けて送るので、形をすべて決めておく。「https:// で始まり .atlassian.net で終わる」
# だけを見ると、パス・?・#・@ の後ろに .atlassian.net を置いた、ほかのホストを指す値が通ってしまう
_SITE = re.compile(r"https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.atlassian\.net")


def _tidy_site(v):
    """大文字と、末尾の / 1つだけをそろえる。ほかは直さず、検査（_site）で断る。"""
    if not v.isascii():
        return v  # lower() で ASCII の字に化ける字（K など）を、通る形に直してしまわない
    v = v.lower()
    return v[:-1] if v.endswith("/") and v != "/" else v  # 「/」だけの値を、空（未設定）に化けさせない


def _site(v):
    if v and not _SITE.fullmatch(v):
        raise ConfigError("Atlassian のサイトは https://会社名.atlassian.net の形で入れてください"
                          "（会社名は英数字とハイフン。後ろにパスなどは付けません）")


def _repos(v):
    for r in v:
        if not isinstance(r, str) or not re.fullmatch(r"[\w.-]+/[\w.-]+", r, re.A):
            raise ConfigError("GitHub のリポジトリは 持ち主/名前 の形です: %s" % r)


# 項目ごとの値の検査。項目を分けてあるのは、1つが読めなくても、ほかの項目を生かすため
CHECKS = [(("work_hours",), _hours), (("watch_seconds",), _watch), (("gather_seconds",), _gather)] + [
    (("budget", k), _usd) for k in DEFAULTS["budget"]] + [
    (("retention_days",), _days), (("atlassian", "site"), _site), (("github", "repos"), _repos)]


def parse(raw, skipped=None):
    """skipped を渡すと、読めない項目だけ初期値にして、その名前と理由を控える（ファイルを読むとき用）。"""
    c = _merge(copy.deepcopy(DEFAULTS), raw, skipped=skipped)
    c["atlassian"]["site"] = _tidy_site(c["atlassian"]["site"])
    days = [_whole(x) for x in c["workdays"]]
    if not all(x is not None and 0 <= x <= 6 for x in days):
        if skipped is None:
            raise ConfigError(BAD_DAYS)
        # 初期値（月〜金）には戻さない。書いていない曜日にまで動き出すため
        skipped.append("workdays（%s。読めた曜日だけを使います）" % BAD_DAYS)
        days = [x for x in days if x is not None and 0 <= x <= 6]
    c["workdays"] = days
    for keys, check in CHECKS:
        at, default = c, DEFAULTS
        for k in keys[:-1]:
            at, default = at[k], default[k]
        try:
            check(at[keys[-1]])
        except ConfigError as e:
            if skipped is None:
                raise
            skipped.append("%s（%s）" % (".".join(keys), e))
            at[keys[-1]] = copy.deepcopy(default[keys[-1]])
    c["_start"], c["_end"] = (hhmm(x, "勤務時間") for x in c["work_hours"])
    return c


def path():
    return os.path.join(data_dir(), "config.json")


def _raw():
    with open(path(), encoding="utf-8") as f:
        raw = json.load(f)
    if not isinstance(raw, dict):
        raise ValueError("全体を {} の形で書いてください")
    for where, keys in LEGACY.items():
        d = raw.get(where, {}) if where else raw
        for k in keys if isinstance(d, dict) else ():
            d.pop(k, None)
    return raw


def load():
    """厳しく読む。読めない項目が1つでもあれば失敗にする。"""
    if not os.path.exists(path()):
        return parse({})  # 見る場所が空なので、何も読まない
    try:
        raw = _raw()
    except ValueError as e:
        raise ConfigError("config.json の書式が正しくありません: %s" % e)
    return parse(raw)


# 保存日数を読めなかった、という印。「_」で始まるので、ファイルにも画面の設定にも入らず、保存した設定には付かない
KEEP = "_retention_unread"


def _unreadable(raw, key):
    if key not in raw:
        return False
    try:
        parse({key: raw[key]})
    except ConfigError:
        return True
    return False


def read():
    """起動のときの読み方。（設定, 利用者に見せる問題）を返す。

    読めない項目が1つあるだけで全体を初期値に戻すと、そのまま「保存」を押したときに、
    受け取る場所などの設定がまるごと消える。読めた項目は生かし、元のファイルは別名で残す。
    """
    if not os.path.exists(path()):
        return parse({}), []
    skipped = []
    try:
        raw = _raw()
        unread = _unreadable(raw, "retention_days")
    except ValueError as e:
        raw, unread = {}, True
        skipped.append("全体（書式が正しくありません: %s）" % e)
    c = parse(raw, skipped)
    if not skipped:
        return c, []
    text = "config.json に読めないところがありました: %s。そこだけ%sで動かしています。%s" % (
        "、".join(skipped), "初期値（曜日は読めた分）" if any(BAD_DAYS in x for x in skipped) else "初期値", kept(path()))
    if unread:
        # 本人がもっと長い日数を書いていたかもしれない。消した記録は戻せないので、日数を決めて保存するまで消さない
        c[KEEP] = True
        text += "。本文を消すまでの日数が分からないので、古い記録は消していません。設定で日数を確かめて保存すると、また消し始めます"
    return c, [text]


def backup(p):
    """読めなかったファイルを、上書きされる前に別名（.bak）で残す。残した名前を返す。

    前の退避と中身が違うときは、前の退避を日時つきの名前に移してから置く。同じ名前に重ねると、
    読めない状態が2回続いたとき（別の版を行き来する、手で直そうとして書き間違える）に、最初の退避がなくなる。
    """
    bak, tmp = p + ".bak", p + ".bak.tmp"
    with open(p, "rb") as f:
        body = f.read()
    try:
        with open(bak, "rb") as f:
            if f.read() == body:
                return os.path.basename(bak)  # 同じ中身なら増やさない。起動のたびに退避がたまらないように
        previous = True
    except FileNotFoundError:
        previous = False
    try:
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
            f.write(body)
        if previous:
            _set_aside(bak)
        os.replace(tmp, bak)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return os.path.basename(bak)


def _set_aside(bak):
    """前の退避に、退避した日時の名前を付ける。すでにある名前は使わない。"""
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(os.stat(bak).st_mtime))
    os.chmod(bak, 0o600)  # 手で置かれた退避でも、本人だけが読めるようにしてから残す
    for n in range(1, 1000):
        try:
            # rename は、同じ名前があると黙って置き換える。link は、あれば失敗するので、置き換えが起きない
            os.link(bak, "%s.%s%s" % (bak, stamp, "-%d" % n if n > 1 else ""))
            return
        except FileExistsError:
            continue
    raise OSError("前の退避に付ける名前が空いていません")


def kept(p):
    """問題の知らせの末尾に付ける、元のファイルをどこに残したかの文。

    退避に失敗しても、起動は止めない。止めると、空きがないだけで画面が何も出せなくなる。
    """
    try:
        return "元のファイルは %s に残しました" % backup(p)
    except OSError as e:
        return ("元のファイルを別名で残せませんでした（%s）。このまま保存すると、読めなかったところは元に戻せません。"
                "先に %s を別の場所へ写してください" % (e, os.path.basename(p)))


def write_json(p, obj):
    # 書きかけの名前は、書くたびに別にする。同じ名前だと、重なった書き込みが混ざったまま本物と置き換わる。
    # mkstemp は、本人だけが読める（0600）ファイルを作る
    fd, tmp = tempfile.mkstemp(prefix=os.path.basename(p) + ".", suffix=".tmp", dir=os.path.dirname(p))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())  # 電源が落ちても、置き換えたあとのファイルが空にならないようにする
        os.replace(tmp, p)
    except BaseException:
        os.remove(tmp)
        raise


# 書きかけの名前。前の版（いつも同じ名前）と、write_json（mkstemp が付ける8文字入り）のもの。ほかの .tmp には触らない
_UNFINISHED = re.compile(r"(config|workflows)\.json(\.bak|\.[a-z0-9_]{8})?\.tmp")


def tidy(folder):
    """書いている途中で止まったときに残ったファイルを消す。置き換える前のものなので、本物は別にある。

    名前が毎回変わるので、消さないとたまる。ほかに書いている人がいない、起動のときにだけ呼ぶ。片づけられなかった理由を返す。
    """
    problems = []
    for name in os.listdir(folder):
        if _UNFINISHED.fullmatch(name):
            try:
                os.remove(os.path.join(folder, name))
            except OSError as e:
                problems.append("書きかけのファイル %s を消せませんでした: %s" % (name, e.strerror or type(e).__name__))
    return problems


def save(c):
    write_json(path(), {k: v for k, v in c.items() if not k.startswith("_")})


# キーチェーンの項目名と、それぞれのトークンの書き出し
SECRETS = {"slack": "xoxp-", "slack_app": "xapp-", "atlassian": "", "github": "ghp_"}


NOT_FOUND = 44  # security コマンドが「その項目はない」ときに返す値


def secret(name, service=SERVICE):
    """Mac 以外（開発用）では環境変数だけを見る。"""
    env = os.environ.get("ANDOON_%s_TOKEN" % name.upper()) if service == SERVICE else ""
    if env:
        return env
    if sys.platform != "darwin":
        return ""
    r = subprocess.run(["/usr/bin/security", "find-generic-password", "-s", service, "-a", name, "-w"],
                       capture_output=True, text=True)
    if r.returncode not in (0, NOT_FOUND):
        # 「未登録」と見分けがつくように、error.log に残す。出力にトークンは含まれない（失敗時は標準出力を使わない）
        print("キーチェーンから %s を読めませんでした（%d）: %s" % (name, r.returncode, r.stderr.strip()), file=sys.stderr)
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
