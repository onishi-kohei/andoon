"""features/*.feature のシナリオを、1つずつテストとして実行する。

@mac の印が付いたシナリオは、ビルド済みのアプリを実際に起動する。環境変数 ANDOON_APP に
実行ファイル（build/Andoon.app/Contents/MacOS/Andoon）の場所があるときだけ動かし、
ないときは「飛ばした」と表に出す（黙って通したことにしない）。
"""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)  # このファイルだけを指定して実行しても、隣の bdd と steps を読めるようにする

import bdd  # noqa: E402
import steps  # noqa: E402

FEATURES = os.path.join(HERE, "..", "features")


class FeatureTest(unittest.TestCase):
    pass


def _make(scenario):
    def test(self):
        if "mac" in scenario.tags and not os.environ.get("ANDOON_APP"):
            self.skipTest("@mac のシナリオは、ANDOON_APP にビルド済みのアプリの場所を入れたときだけ動かします")
        world = steps.World()
        self.addCleanup(world.close)
        scenario.run(world)
    test.__doc__ = "%s / %s" % (scenario.feature, scenario.name)
    return test


for _n, _s in enumerate(bdd.load(FEATURES), 1):
    setattr(FeatureTest, "test_%02d_%s" % (_n, _s.name), _make(_s))


class RunnerTest(unittest.TestCase):
    def test_scenarios_exist(self):
        self.assertGreater(len(bdd.load(FEATURES)), 10)

    def test_tags_are_read(self):
        tagged = [s for s in bdd.load(FEATURES) if "mac" in s.tags]
        self.assertTrue(tagged)
        self.assertTrue(all(s.feature == "画面の操作" for s in tagged))

    def test_tag_needs_a_scenario(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "x.feature"), "w", encoding="utf-8") as f:
                f.write("機能: f\n  @mac\n  前提 何か\n")
            with self.assertRaisesRegex(ValueError, "印"):
                bdd.load(d)

    def test_undefined_step_fails(self):
        s = bdd.Scenario("f", "s", "x.feature", 1)
        s.steps = [(2, "定義していないステップ")]
        with self.assertRaisesRegex(AssertionError, "ステップの定義がありません"):
            s.run(None)

    def test_failed_step_names_the_line(self):
        s = bdd.Scenario("f", "s", "x.feature", 1)
        s.steps = [(7, "確認待ちが 3 件ある")]
        world = steps.World()
        self.addCleanup(world.close)
        with self.assertRaisesRegex(AssertionError, r"x\.feature:7 .*確認待ちは 0 件でした"):
            s.run(world)


if __name__ == "__main__":
    unittest.main()
