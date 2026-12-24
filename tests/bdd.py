"""日本語のシナリオ（features/*.feature）を読み、ステップの定義と結びつける小さな道具。

外部ライブラリを足さない決まりなので、必要な分だけを自前で持つ。
"""
import glob
import os
import re

KEYWORDS = ("前提", "もし", "ならば", "かつ", "しかし")
STEPS = []


def step(pattern):
    """ステップの定義を登録する。「」や数字の部分は、正規表現のグループで受け取る。"""
    def register(fn):
        STEPS.append((re.compile(pattern + r"\Z"), fn))
        return fn
    return register


class Scenario:
    def __init__(self, feature, name, path, line):
        self.feature, self.name, self.path, self.line, self.steps = feature, name, path, line, []

    def run(self, world):
        for n, text in self.steps:
            hits = [(rx.match(text), fn) for rx, fn in STEPS]
            hits = [(m, fn) for m, fn in hits if m]
            where = "%s:%d" % (os.path.basename(self.path), n)
            if not hits:
                raise AssertionError("%s ステップの定義がありません: %s" % (where, text))
            if len(hits) > 1:
                raise AssertionError("%s ステップの定義が複数当てはまります: %s" % (where, text))
            m, fn = hits[0]
            try:
                fn(world, *m.groups())
            except AssertionError as e:
                raise AssertionError("%s 「%s」: %s" % (where, text, e)) from None


def load(folder):
    out = []
    for path in sorted(glob.glob(os.path.join(folder, "*.feature"))):
        feature, current = "", None
        with open(path, encoding="utf-8") as f:
            for n, raw in enumerate(f, 1):
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("機能:"):
                    feature = line[3:].strip()
                elif line.startswith("シナリオ:"):
                    current = Scenario(feature, line[5:].strip(), path, n)
                    out.append(current)
                elif current and line.split(" ", 1)[0] in KEYWORDS and " " in line:
                    current.steps.append((n, line.split(" ", 1)[1].strip()))
                elif current:
                    raise ValueError("%s:%d 読めない行です: %s" % (path, n, line))
        if not feature:
            raise ValueError("%s に「機能:」がありません" % path)
    for s in out:
        if not s.steps:
            raise ValueError("%s:%d シナリオにステップがありません" % (s.path, s.line))
    return out
