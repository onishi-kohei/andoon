#!/usr/bin/env python3
"""CI と開発で使う道具（いまは ruff だけ）のロックファイル requirements-ci.txt を作る。

    python3 scripts/lock-ci.py                  # いまの版のまま、PyPI からハッシュを取り直して書き直す
    python3 scripts/lock-ci.py ruff==0.17.8     # 版を上げる・道具を足す（名前==版 を並べる）
    python3 scripts/lock-ci.py --installed      # 手元に入っている版が、ロックファイルと同じかを確かめる

アプリ（andoon/、macos/）は外部ライブラリを使わない。このファイルが扱うのは、CI と手元のチェックの道具だけ。
終了コード: 0 … 成功・同じ版 / 1 … 手元の版が違う・入っていない / 2 … 作れない・読めない
"""
import json
import os
import re
import sys
import urllib.request

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
LOCK = os.path.join(ROOT, "requirements-ci.txt")
INDEX = "https://pypi.org/pypi/%s/%s/json"

# CI が使う環境（.github/workflows/ci.yml の runs-on）。ここにない環境の配布物は、ロックファイルに入れない
PLATFORMS = [
    ("ubuntu-latest（Linux x86_64）", re.compile(r"^manylinux\S*_x86_64$")),
    ("macos-15（macOS arm64）", re.compile(r"^macosx_\d+_\d+_(arm64|universal2)$")),
]

HEADER = """\
# CI と手元のチェックで使う道具の、版とハッシュ。アプリには入らない（アプリは外部ライブラリを使わない）。
# 手で書き換えない。python3 scripts/lock-ci.py 名前==版 で作り直す（.claude/rules/python.md）。
# 入れ方: python3 -m pip install --require-hashes --only-binary :all: -r requirements-ci.txt
"""

NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
VERSION = re.compile(r"^\d+(\.\d+)*$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")


class LockError(Exception):
    pass


def parse(text):
    """ロックファイルを [(名前, 版, [ハッシュ])] にする。版かハッシュのない行があれば LockError。"""
    joined, buf = [], ""
    for raw in text.split("\n"):
        if raw.strip().startswith("#"):
            continue
        line = raw.rstrip()
        if line.endswith("\\"):
            buf += line[:-1] + " "
            continue
        if buf and not line.strip():
            raise LockError("行の続き（\\）のあとに、何もありません")
        buf += line
        if buf.strip():
            joined.append(buf.strip())
        buf = ""
    if buf.strip():
        raise LockError("行の続き（\\）のあとに、何もありません")
    out = []
    for line in joined:
        parts = line.split()
        m = re.match(r"^([^=<>!~;\[\s]+)==([^=\s]+)$", parts[0])
        if not m or not NAME.match(m.group(1)) or not VERSION.match(m.group(2)):
            raise LockError("「名前==版」の形ではありません: %s" % parts[0])
        hashes = []
        for p in parts[1:]:
            if not p.startswith("--hash=sha256:") or not SHA256.match(p[len("--hash=sha256:"):]):
                raise LockError("%s: 「--hash=sha256:64桁」以外のものがあります: %s" % (m.group(1), p))
            hashes.append(p[len("--hash=sha256:"):])
        if not hashes:
            raise LockError("%s: ハッシュがありません" % m.group(1))
        out.append((m.group(1), m.group(2), hashes))
    names = [n.lower() for n, _, _ in out]
    if len(set(names)) != len(names):
        raise LockError("同じ名前が2回あります")
    return out


def fetch(name, version, opener=urllib.request.urlopen):
    """PyPI から、その版の配布物の一覧を取る。"""
    if not NAME.match(name) or not VERSION.match(version):
        raise LockError("「名前==版」の形ではありません: %s==%s" % (name, version))
    try:
        with opener(INDEX % (name, version), timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))
    except (OSError, ValueError) as e:
        raise LockError("PyPI から %s %s の情報を取れませんでした: %s" % (name, version, e))


def pick(name, version, data, locked):
    """CI が使う環境で入る配布物を [(ファイル名, ハッシュ)] で返す。足りない・危ないときは LockError。"""
    for req in data.get("info", {}).get("requires_dist") or []:
        if "extra ==" in req.replace("'", '"').replace('extra=="', 'extra == "'):
            continue
        dep = re.split(r"[\s;<>=!~\[(]", req.strip(), maxsplit=1)[0]
        if dep.lower().replace("_", "-") not in locked:
            raise LockError("%s %s は %s に依存しています。%s==版 も一緒に指定してください" % (name, version, dep, dep))
    files = []
    for label, pattern in PLATFORMS:
        found = []
        for u in data.get("urls") or []:
            if u.get("packagetype") != "bdist_wheel" or not u["filename"].endswith(".whl"):
                continue
            tags = u["filename"][:-len(".whl")].split("-")
            python, platforms = tags[-3], tags[-1].split(".")
            if not any(pattern.match(p) or p == "any" for p in platforms):
                continue
            if "py3" not in python.split("."):
                # Python の版ごとに分かれた配布物（cp39 など）は、3.9・3.10・3.13 のどれで入るかの判定が要る
                raise LockError("%s は Python の版ごとの配布物です。このスクリプトはまだ扱えません" % u["filename"])
            if u.get("yanked"):
                raise LockError("%s は取り下げられています（yanked）。別の版にしてください" % u["filename"])
            digest = (u.get("digests") or {}).get("sha256", "")
            if not SHA256.match(digest):
                raise LockError("%s のハッシュが取れませんでした" % u["filename"])
            found.append((u["filename"], digest))
        if not found:
            raise LockError("%s %s には、%s で入る配布物（wheel）がありません" % (name, version, label))
        files += [f for f in found if f not in files]
    return sorted(files)


def render(entries):
    """[(名前, 版, [(ファイル名, ハッシュ)])] をロックファイルの文にする。"""
    out = [HEADER]
    for name, version, files in sorted(entries, key=lambda e: e[0].lower()):
        # pip は行の続きの途中の注記を読めないので、ファイル名は上にまとめて書く
        out.append("\n".join("#   %s  %s" % (digest[:12], filename) for filename, digest in files))
        out.append(" \\\n".join(["%s==%s" % (name, version)] + ["    --hash=sha256:%s" % d for _, d in files]))
    return "\n".join(out) + "\n"


def installed_version(name):
    """いま動いている Python に入っている版。入っていなければ None。"""
    try:
        from importlib import metadata
    except ImportError:  # 3.7 以下
        return None
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def check_installed(path, version_of=installed_version):
    """手元の版がロックファイルと違うものを、知らせる文の一覧で返す。"""
    with open(path, encoding="utf-8") as f:
        entries = parse(f.read())
    out = []
    for name, version, _ in entries:
        have = version_of(name)
        if have is None:
            out.append("%s が入っていません（CI は %s）" % (name, version))
        elif have != version:
            out.append("%s の版が CI と違います（手元 %s、CI %s）" % (name, have, version))
    return out


def main(argv, path=LOCK, opener=urllib.request.urlopen, version_of=installed_version):
    try:
        if argv == ["--installed"]:
            problems = check_installed(path, version_of)
            for p in problems:
                print(p)
            if problems:
                print("合わせるには: python3 -m pip install --require-hashes --only-binary :all: -r requirements-ci.txt")
            return 1 if problems else 0
        if any(a.startswith("-") for a in argv):
            print(__doc__, file=sys.stderr)
            return 2
        wanted = {}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                wanted = {name: version for name, version, _ in parse(f.read())}
        for a in argv:
            m = re.match(r"^([^=]+)==([^=]+)$", a)
            if not m:
                raise LockError("「名前==版」の形で指定してください: %s" % a)
            wanted = {k: v for k, v in wanted.items() if k.lower() != m.group(1).lower()}
            wanted[m.group(1)] = m.group(2)
        if not wanted:
            raise LockError("ロックファイルがありません。名前==版 を指定してください")
        locked = {n.lower().replace("_", "-") for n in wanted}
        entries = [(n, v, pick(n, v, fetch(n, v, opener), locked)) for n, v in wanted.items()]
        text = render(entries)
        parse(text)  # 書く前に、自分で読める形かを確かめる
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        for n, v, files in entries:
            print("%s==%s（配布物 %d 個）" % (n, v, len(files)))
        return 0
    except LockError as e:
        print("NG: %s" % e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
