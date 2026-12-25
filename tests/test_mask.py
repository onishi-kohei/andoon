"""伏せ字（sources.mask）と、切り詰め（sources.clip）。

安全の約束 3（保存と Claude への送信の前に伏せ字をかける）を確かめる。伏せる形を1つずつ挙げてあるほか、
はじめの実装の正規表現をそのまま OLD に残し、細かい入力をたくさん作って、結果が1字も変わらないことを見る。
"""
import ast
import itertools
import random
import re
import time
import unittest
from unittest import mock

from andoon import engine, sources

# はじめの実装（Issue #84 で直す前）。長い入力では遅いので、ここでは短い入力にだけ使う。
# 伏せ方を変えるときは、ここも合わせて変えることになる。それは安全の約束に触れる変更（.claude/rules/safety.md）。
OLD = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)", re.S), "[秘密鍵]"),
    (re.compile(r"\b(?:xox[a-z]-[\w-]{8,}|sk-[\w-]{16,}|gh[pousr]_\w{20,}|github_pat_\w{20,}|AKIA[0-9A-Z]{16}|ATATT[\w=-]{20,}|eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]*)"), "[認証情報]"),
    (re.compile(r"(?i)\b(password|passwd|secret|api[_-]?key|token)(\s*[:=]\s*)\S+"), r"\1\2[認証情報]"),
    (re.compile(r"(パスワード)(\s*(?:[:：=]|は)\s*)\S+"), r"\1\2[認証情報]"),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "[メール]"),
    (re.compile(r"(?<!\d)0\d{1,4}-\d{1,4}-\d{3,4}(?!\d)"), "[電話]"),
    (re.compile(r"(?<!\d)(?:\d{4}[ -]){3}\d{4}(?!\d)"), "[カード番号]"),
]


def old_mask(text):
    for rx, to in OLD:
        text = rx.sub(to, text)
    return text


JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
KEY = "-----BEGIN RSA PRIVATE KEY-----\nMIIEabc\n-----END RSA PRIVATE KEY-----"

# (入力, 伏せたあと)。伏せる形と、伏せない境目の両方を並べる
FORMS = [
    # メールアドレス
    ("連絡は tanaka@example.com まで", "連絡は [メール] まで"),
    ("tanaka.taro+work@mail.example.co.jp", "[メール]"),
    ("a@b.c+d@e.f", "[メール][メール]"),
    ("a@b.c..d@e.f", "[メール][メール]"),
    ("a@b.c@d.e", "[メール]@d.e"),
    ("<tanaka@example.com>", "<[メール]>"),
    ("mailto:a-b_c@x-y.example", "mailto:[メール]"),
    ("全角ａ＠example.com と 田中@例え.jp", "全角ａ＠example.com と [メール]"),
    ("a@b", "a@b"), ("a@b.", "a@b."), ("@example.com", "@example.com"),
    # 主なトークン
    ("xoxb-1234567890-abcdefghij", "[認証情報]"),
    ("xoxp-12345678", "[認証情報]"), ("xoxp-1234567", "xoxp-1234567"),
    ("xoxe.xoxp-1-abcdefghijk", "xoxe.[認証情報]"),
    ("(xoxa-12345678)", "([認証情報])"),
    ("foo-xoxp-12345678", "foo-[認証情報]"), ("fooxoxp-12345678", "fooxoxp-12345678"),
    ("sk-abcdefghijklmnop", "[認証情報]"), ("sk-abcdefghijklmno", "sk-abcdefghijklmno"),
    ("sk-ant-api03-abcdefghijklmnop_qrstu", "[認証情報]"),
    ("ghp_abcdefghijklmnopqrst", "[認証情報]"), ("ghp_abcdefghijklmnopqrs", "ghp_abcdefghijklmnopqrs"),
    ("gho_abcdefghijklmnopqrst ghu_abcdefghijklmnopqrst ghs_abcdefghijklmnopqrst ghr_abcdefghijklmnopqrst",
     "[認証情報] [認証情報] [認証情報] [認証情報]"),
    ("github_pat_11ABCDEFG0abcdefghij_klmnop", "[認証情報]"),
    ("AKIAIOSFODNN7EXAMPLE", "[認証情報]"), ("AKIAIOSFODNN7EXAMPL", "AKIAIOSFODNN7EXAMPL"),
    ("xAKIAIOSFODNN7EXAMPLE", "xAKIAIOSFODNN7EXAMPLE"),
    ("ATATT3xFfGF0abcdefghijklmnop=ABCD1234", "[認証情報]"),
    # JWT（3つの部分を . でつないだ形）
    (JWT, "[認証情報]"),
    ("Bearer %s です" % JWT, "Bearer [認証情報] です"),
    ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.", "[認証情報]"),
    ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0"),
    ("eyJhbGciOiJIUzI1NiJ9", "eyJhbGciOiJIUzI1NiJ9"),
    ("foo-" + JWT, "foo-[認証情報]"),
    ("eyJshort-" + JWT, "[認証情報]"),
    ("eyJhbGciOiJIUzI1NiJ9-xoxp-12345678.eyJzdWIiOiIxMjM0NTY3ODkwIn0.sig", "[認証情報]"),
    ("xoxp-eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.sig", "[認証情報].eyJzdWIiOiIxMjM0NTY3ODkwIn0.sig"),
    # 同じ並びの中で、JWT にならない eyJ のあとに、別のトークンや JWT が続く
    ("eyJabc-ghp_abcdefghijklmnopqrst-" + JWT, "[認証情報]"),
    ("eyJabc-eyJdef-xoxb-123456789 eyJhbGciOiJIUzI1NiJ9.short.sig",
     "eyJabc-eyJdef-[認証情報] eyJhbGciOiJIUzI1NiJ9.short.sig"),
    ("eyJabc-eyJdef-ghp_short-eyJxyz-sk-abcdefghijklmnop", "eyJabc-eyJdef-ghp_short-eyJxyz-[認証情報]"),
    ("eyJabcdefghijk-eyJabc.x " + JWT, "eyJabcdefghijk-eyJabc.x [認証情報]"),
    # 「password: …」の形
    ("password: hunter2", "password: [認証情報]"),
    ("Password=hunter2 次の語", "Password=[認証情報] 次の語"),
    ("PASSWD : hunter2", "PASSWD : [認証情報]"),
    ("secret=abc token:def api_key=ghi api-key = jkl apikey:mno",
     "secret=[認証情報] token:[認証情報] api_key=[認証情報] api-key = [認証情報] apikey:[認証情報]"),
    ("token", "token"), ("token = ", "token = "), ("my_token=abc", "my_token=abc"), ("tokens: abc", "tokens: abc"),
    ("パスワード: hunter2", "パスワード: [認証情報]"),
    ("パスワードは hunter2 です", "パスワードは [認証情報] です"),
    ("パスワード：hunter2", "パスワード：[認証情報]"),
    ("パスワード=hunter2", "パスワード=[認証情報]"),
    ("パスワード hunter2", "パスワード hunter2"),
    # 電話番号、カード番号
    ("電話は 03-1234-5678 です", "電話は [電話] です"),
    ("090-1234-5678", "[電話]"), ("0120-123-456", "[電話]"),
    ("03-1234-56789", "03-1234-56789"), ("103-1234-5678", "103-1234-5678"),
    ("1234 5678 9012 3456", "[カード番号]"), ("1234-5678-9012-3456", "[カード番号]"),
    ("1234 5678 9012 34567", "1234 5678 9012 34567"), ("11234 5678 9012 3456", "11234 5678 9012 3456"),
    ("1234  5678 9012 3456", "1234  5678 9012 3456"),
    # 秘密鍵
    (KEY + "\n後ろ", "[秘密鍵]\n後ろ"),
    ("-----BEGIN PRIVATE KEY-----\nMIIEabc 終わりの行がない", "[秘密鍵]"),
    ("-----BEGIN OPENSSH PRIVATE KEY-----\nb3Blbn\n-----END OPENSSH PRIVATE KEY----- と "
     "-----BEGIN EC PRIVATE KEY-----\nxyz\n-----END EC PRIVATE KEY-----", "[秘密鍵] と [秘密鍵]"),
    ("-----BEGIN PUBLIC KEY-----\nabc\n-----END PUBLIC KEY-----", "-----BEGIN PUBLIC KEY-----\nabc\n-----END PUBLIC KEY-----"),
    ("-----BEGIN rsa PRIVATE KEY-----", "-----BEGIN rsa PRIVATE KEY-----"),
    # 組み合わせ
    ("前 tanaka@example.com、token: xoxb-1234567890-abc、090-1234-5678、1234 5678 9012 3456 後",
     "前 [メール]、token: [認証情報] 5678 9012 3456 後"),
    ("password: a@b.c", "password: [認証情報]"), ("a@b.c:token=x", "[メール]:token=[認証情報]"),
    ("ふつうの文章です。何も伏せません。 https://example.com/path?x=1",
     "ふつうの文章です。何も伏せません。 https://example.com/path?x=1"),
    ("", ""),
]

# 伏せられる秘匿情報の見本（伏せたあとに、元の字が残らないもの）
SECRETS = ["tanaka@example.com", "xoxb-1234567890-abcdefghij", "sk-abcdefghijklmnop", "ghp_abcdefghijklmnopqrst",
           "github_pat_11ABCDEFG0abcdefghij_klmnop", "AKIAIOSFODNN7EXAMPLE", "ATATT3xFfGF0abcdefghijklmnop=ABCD1234",
           JWT, "090-1234-5678", "1234 5678 9012 3456", "1234-5678-9012-3456", KEY]


def core(s):
    """残っていたら漏れたことになる部分。秘密鍵は中身だけ（始まりの行の「-----BEGIN RSA」は、切れて残っても秘密ではない）。"""
    return "MIIEabc" if s == KEY else s


# 遅くなりやすい形を作るための部品。伏せ字の式に出てくる字と書き出しを、ひととおり入れてある
PARTS = ["a", "b", "Z", "0", "1", "1234", "-", ".", "@", "_", "+", "=", ":", " ", "\n", "eyJ", "eyJabcdefghijk", "xoxp-",
         "sk-", "ghp_", "github_pat_", "AKIA", "ATATT", "token", "password", "パスワード", "は", "：", "あ", "😀",
         "-----BEGIN ", "PRIVATE KEY-----", "-----END ", "A ", "abcdefghijklmnopqrst", "/", "<", ">"]


class MaskTest(unittest.TestCase):
    def test_each_form(self):
        for text, want in FORMS:
            self.assertEqual(sources.mask(text), want, text)

    def test_forms_are_what_the_first_implementation_did(self):
        """上の表が、直す前の伏せ方と同じであること（表を書き換えて伏せ方を弱めても、ここで分かる）。"""
        for text, want in FORMS:
            self.assertEqual(old_mask(text), want, text)

    def test_secrets_do_not_survive(self):
        for s in SECRETS:
            for text in (s, "前 %s 後" % s, "（%s）" % s, "x\n%s\ny" % s):
                got = sources.mask(text)
                for piece in (s, s[:12], s[-12:]):
                    self.assertNotIn(piece, got, text)

    def test_same_as_the_first_implementation_on_many_small_inputs(self):
        """部品をでたらめにつないだ短い入力で、直す前と結果が同じ。伏せる範囲を1字も変えていないことを見る。"""
        rnd = random.Random(84)
        for _ in range(30000):
            text = "".join(rnd.choice(PARTS) for _ in range(rnd.randint(1, 14)))
            self.assertEqual(sources.mask(text), old_mask(text), repr(text))

    def test_same_as_the_first_implementation_around_real_secrets(self):
        """本物の形の秘匿情報を、部品のあいだに置いたり、途中で切ったりしても、直す前と結果が同じ。"""
        rnd = random.Random(8484)
        for _ in range(6000):
            bits = []
            for _ in range(rnd.randint(1, 6)):
                if rnd.random() < 0.5:
                    s = rnd.choice(SECRETS)
                    a = rnd.randint(0, len(s)) if rnd.random() < 0.3 else 0
                    b = rnd.randint(a, len(s)) if rnd.random() < 0.3 else len(s)
                    bits.append(s[a:b])
                else:
                    bits.append(rnd.choice(PARTS))
            text = "".join(bits)
            self.assertEqual(sources.mask(text), old_mask(text), repr(text))


def slow_inputs(n):
    """空白がない、同じ種類の字が続く、書き出しだけが何度も出る、といった形。どれも n 字ほど。"""
    def rep(unit, head="", tail=""):
        return head + unit * (n // len(unit)) + tail
    out = {"a の並び": rep("a"), "英数字": rep("a1B2"), "数字": rep("1"), "@ の並び": rep("@"), "a@ の並び": rep("a@"),
           "a. の並び": rep("a."), "a@a. の並び": rep("a@a."), "数字とハイフン": rep("0123-"), "4桁とハイフン": rep("1234-"),
           "4桁と空白": rep("1234 "), "0- の並び": rep("0-"), "xoxp- の後ろが長い": rep("a", "xoxp-"),
           "xoxp- の並び": rep("xoxp-"), "sk- の並び": rep("sk-"), "ghp_ の並び": rep("ghp_"),
           "ghp_ と短い後ろ": rep("ghp_a-"), "github_pat_ の並び": rep("github_pat_"), "AKIA の並び": rep("AKIA"),
           "ATATT の並び": rep("ATATT"), "eyJ の後ろが長い": rep("a", "eyJ"),
           "JWT にならない eyJ の並び": rep("eyJabcdefghijk-"), "eyJ とトークンの書き出し": rep("eyJabcdefghijk-ghp_-"),
           "eyJ と . が1つ": rep("eyJabcdefghijk-", tail=".abcdefghijk"),
           "eyJ の並びのあとに . と eyJ の並び": rep("eyJabcdefghijk-") + "." + rep("eyJabcdefghijk-"),
           "eyJ.x の並び": rep("eyJabcdefghijk.x-"), "長い URL": rep("a/b-c_d.e?f=g&", "https://example.com/"),
           "絵文字": rep("😀"), "全角": rep("あ"), "全角の数字": rep("１"), "全角の英字": rep("ａ"),
           "BEGIN の並び": rep("-----BEGIN "), "BEGIN と大文字": rep("A ", "-----BEGIN "),
           "鍵の書き出しの並び": rep("-----BEGIN PRIVATE KEY-----"), "END の並び": rep("-----END ", "-----BEGIN PRIVATE KEY-----"),
           "END と大文字の並び": rep("-----END A A A ", "-----BEGIN PRIVATE KEY-----"),
           "password の並び": rep("password"), "password と空白": rep(" ", "password"), "password : の並び": rep("password : "),
           "token: と空白": rep(" ", "token:"), "token と空白の並び": rep("token \t"), "パスワードの並び": rep("パスワード"),
           "パスワードはの並び": rep("パスワードは"), "パスワードと空白": rep(" ", "パスワード"), "空白": rep(" "), "改行": rep("\n"),
           "- の並び": rep("-"), ". の並び": rep("."), "_ の並び": rep("_"), "+ の並び": rep("+"),
           "a- のあとに @": rep("a-", tail="@"), "a@ のあとに a-": rep("a-", "a@"), "@ のあとに a.": rep("a.", "@"),
           "a のあとに @ と b": rep("a")[:n // 2] + "@" + rep("b")[:n // 2], "a@a の並び": rep("a@a"),
           "メールアドレスの並び": rep("a@b.c"), "メールアドレスを + でつなぐ": rep("a@b.c+")}
    assert all(len(v) > n * 0.9 for v in out.values())
    return out


class MaskSpeedTest(unittest.TestCase):
    """直す前は、20万字で1つあたり1〜2分かかった形。上限の秒数には、遅い機械のための余裕を持たせてある。"""
    N, LIMIT = 200_000, 2.0

    def test_mask_takes_time_in_proportion_to_length(self):
        for name, text in slow_inputs(self.N).items():
            began = time.perf_counter()
            sources.mask(text)
            took = time.perf_counter() - began
            self.assertLess(took, self.LIMIT, "%s（%d 字）の伏せ字に %.1f 秒かかりました" % (name, len(text), took))

    def test_clip_is_fast_on_a_million_characters(self):
        for name, text in slow_inputs(1_000_000).items():
            began = time.perf_counter()
            got = sources.clip(text)
            took = time.perf_counter() - began
            self.assertLess(took, self.LIMIT, "%s（%d 字）の切り詰めに %.1f 秒かかりました" % (name, len(text), took))
            self.assertLessEqual(len(got), sources.BODY_MAX + len("…（以下省略）"))


class ClipTest(unittest.TestCase):
    TAIL = "…（以下省略）"

    def test_short_text_is_masked_and_kept_whole(self):
        self.assertEqual(sources.clip("  連絡は tanaka@example.com まで \n"), "連絡は [メール] まで")
        self.assertEqual(sources.clip(None), "")

    def test_masks_before_cutting_to_length(self):
        """切る位置をまたぐ秘匿情報が、半分だけ残らない。"""
        for s in SECRETS:
            for back in (1, 5, len(s) // 2, len(s) - 1):
                text = "あ" * (sources.BODY_MAX - back - 1) + " " + s + " うしろ"
                got = sources.clip(text)
                want = old_mask(text)
                self.assertEqual(got, want if len(want) <= sources.BODY_MAX else want[:sources.BODY_MAX] + self.TAIL, s)
                self.assertNotIn(s[:max(back, 4)], got, s)

    def test_same_as_before_up_to_the_scan_limit(self):
        rnd = random.Random(1)
        for _ in range(300):
            text = " ".join(rnd.choice(SECRETS + PARTS + ["ふつうの文"]) for _ in range(rnd.randint(1, 400)))
            for n in (80, 100, 120, sources.BODY_MAX):
                want = old_mask(text.strip())
                self.assertEqual(sources.clip(text, n), want if len(want) <= n else want[:n] + self.TAIL)

    def test_secret_across_the_scan_limit_does_not_leak(self):
        """読む上限（SCAN_MAX）をまたぐ秘匿情報。上限で切った残りを捨てても、切れ端が伏せられないまま出てこない。"""
        fillers = {
            # 伏せたあとが短くなる前置き。上限の近くの字が、返す範囲の先頭に入ってくる
            "秘密鍵で埋める": lambda k: "-----BEGIN PRIVATE KEY-----\n" + "A" * k + "\n-----END PRIVATE KEY-----",
            "ふつうの文で埋める": lambda k: ("あ" * 99 + " ") * (k // 100),
            "空白のない文で埋める": lambda k: "あ" * k}
        known = "-----BEGIN PRIVATE KEY-----\nAAAAAAAAAAAA\n-----END PRIVATE KEY----- token: x：。"
        for limit in (1000,):
            with mock.patch.object(sources, "SCAN_MAX", limit):
                for label, fill in fillers.items():
                    for s in SECRETS:
                        pieces = {core(s)[i:i + size] for size in (4, 6, 9) for i in range(len(core(s)) - size + 1)}
                        pieces = [x for x in pieces if x not in known]
                        self.assertTrue(pieces)
                        for inside in sorted({1, 2, 4, 8, 9, 12, 13, 16, 19, 20, 21, len(s) // 2, len(s) - 2} & set(range(1, len(s)))):
                            for gap, pad in itertools.product(("", "x ", "：", "token: ", "。", "\n"),
                                                              ("う", "7070 ", "う\n")):
                                room = limit - inside - len(gap)
                                body = fill(room - 200)
                                head = body + " うう " + pad * ((room - len(body) - 5) // len(pad)) + " "
                                head = head.ljust(room, " ") + gap
                                text = head + s + " そのあとの文 " + "い" * 3000
                                self.assertEqual(text[limit - inside:limit - inside + len(s)], s)
                                got = sources.clip(text, 10 ** 7)
                                where = (label, s, inside, gap, pad, got[-80:])
                                self.assertTrue(got.endswith(self.TAIL), where)
                                for piece in pieces:
                                    self.assertNotIn(piece, got, where)
                                self.assertNotIn("そのあとの文", got, where)
                                self.assertNotIn("い", got, where)

    def test_secret_across_the_real_scan_limit_does_not_leak(self):
        for s in SECRETS:
            for inside in (1, 9, len(s) // 2, len(s) - 1):
                text = "あ " * ((sources.SCAN_MAX - inside) // 2) + " " * ((sources.SCAN_MAX - inside) % 2) + s + " うしろ"
                self.assertEqual(text[sources.SCAN_MAX - inside:][:len(s)], s)
                got = sources.clip(text, 10 ** 7)
                self.assertTrue(got.endswith(self.TAIL), (s, inside))
                self.assertIn(got.replace("あ", "").replace(" ", "")[:-len(self.TAIL)], ("", "[秘密鍵]", "-----BEGIN", "-----BEGINRSA"), (s, inside))

    def test_cut_at_the_scan_limit_falls_on_whitespace_but_not_inside_a_card_number(self):
        with mock.patch.object(sources, "SCAN_MAX", 50):
            for text, want in (
                    ("あ" * 30 + " " + "い" * 30 + " う", "あ" * 30),               # 上限より前の、最後の空白まで
                    ("あ" * 49 + " " + "い" * 30, "あ" * 49),
                    ("あ" * 50 + " " + "い" * 30, "あ" * 50),                       # ちょうど上限の所が空白
                    ("あ" * 30 + "\n" + "い" * 30 + " う", "あ" * 30),
                    ("あ" * 30 + "\u3000" + "い" * 30, "あ" * 30),                 # 全角の空白
                    ("あ" * 20 + " 1234 5678 9012 3456 い " + "う" * 30, "あ" * 20 + " [カード番号] い"),
                    ("あ" * 30 + " 1234 5678 9012 3456 い", "あ" * 30),             # カード番号の途中では切らない
                    ("あ" * 30 + " １２３４ ５６７８ ９０１２ ３４５６ い", "あ" * 30),
                    ("あ" * 30 + " 1234\t5678 9012 3456 9999 い", "あ" * 30),
                    ("あ" * 30 + "\n1234\n5678 9012 3456 い", "あ" * 30 + "\n1234"),  # 改行はカード番号をまたがない
                    ("1234 5678 9012 3456 7890 1234 5678 9012 3456 7890 1234 5678", ""),
                    ("あ" * 80, ""), ("あ" * 80 + " い", "")):                      # 切ってよい所がなければ、何も読まない
                self.assertEqual(sources.clip(text, 10 ** 7), want + self.TAIL, text)
                self.assertEqual(sources.clip(text, 5), want[:5] + self.TAIL, text)

    def test_text_before_the_cut_is_masked_as_before(self):
        rnd = random.Random(2)
        with mock.patch.object(sources, "SCAN_MAX", 150):
            for _ in range(1500):
                text = "".join(rnd.choice(SECRETS + PARTS + [" ", " ", "\n", "ふつうの文", "1234 "]) for _ in range(rnd.randint(8, 40)))
                text = text.strip()
                got = sources.clip(text, 10 ** 7)
                if len(text) <= 150:
                    self.assertEqual(got, old_mask(text), repr(text))
                    continue
                # 上限から前へ、切ってよい空白を探す（式を使わない、別の書き方で確かめる）
                at = next((k for k in range(150, 0, -1)
                           if text[k] in "\n\r" or text[k].isspace() and not text[k - 1].isdigit()), 0)
                self.assertEqual(got, old_mask(text[:at]) + self.TAIL, repr(text))  # そこまでを、直す前と同じに伏せたもの
                for s in SECRETS:                                 # 元の文に丸ごとあった秘匿情報の切れ端が、増えていない
                    for piece in (core(s)[:9], core(s)[-9:]):
                        self.assertLessEqual(got.count(piece), old_mask(text).count(piece), repr(text))

    def test_nothing_after_the_scan_limit_is_returned(self):
        text = "あ " * (sources.SCAN_MAX // 2) + "ここから先は読まない tanaka@example.com"
        got = sources.clip(text, 10 ** 7)
        self.assertNotIn("読まない", got)
        self.assertNotIn("tanaka", got)
        self.assertTrue(got.endswith(self.TAIL))
        self.assertGreater(len(got), sources.SCAN_MAX - 100)

    def test_text_at_the_scan_limit_is_not_cut(self):
        text = ("あ" * 9 + " ") * (sources.SCAN_MAX // 10)
        self.assertEqual(len(text), sources.SCAN_MAX)
        self.assertEqual(sources.clip(text, 10 ** 7), text.strip())
        self.assertTrue(sources.clip(text + "x い", 10 ** 7).endswith(self.TAIL))


class Received(unittest.TestCase):
    """本物の受信側に、代役の応答を読ませて、出来事を1つ作る。"""

    def slack(self, text, new="OK"):
        def fake(method, url, headers, data=None):
            return {"ok": True, "user_id": "ME", "user": {"profile": {"display_name": "佐藤"}}}
        s = sources.Slack({"channels": {"C1": "dev"}}, "t", None)
        with mock.patch.object(sources, "http_json", fake):
            return s.build("C1", {"ts": "2.0", "thread_ts": "1.0", "user": "U", "text": new},
                           [{"ts": "1.0", "user": "U", "text": text}], [])

    def jira(self, **fields):
        def fake(method, url, headers, data=None):
            if "myself" in url:
                return {"accountId": "ME"}
            return {"issues": []} if "duedate+%3C%3D" in url else {"issues": [{"key": "PAY-1", "fields": dict({"summary": "直す"}, **fields)}]}
        conf = {"site": "https://a.atlassian.net", "email": "e", "jira_projects": ["PAY"], "confluence_spaces": [], "due_within_days": 2}
        with mock.patch.object(sources, "http_json", fake):
            (items, _, _), = sources.Atlassian(conf, "t", mock.Mock(get=lambda k, d: d)).fetch()
        return items[0]

    def confluence(self, by=None, **page):
        def fake(method, url, headers, data=None):
            return {"accountId": "ME"} if "myself" in url else {"results": [dict({"id": 1, "title": "x", "version": {"by": by}}, **page)]}
        conf = {"site": "https://a.atlassian.net", "email": "e", "jira_projects": [], "confluence_spaces": ["DEV"]}
        with mock.patch.object(sources, "http_json", fake):
            (items, _, _), = sources.Atlassian(conf, "t", mock.Mock(get=lambda k, d: d)).fetch()
        return items[0]

    def github(self, body="", comment="", title="x"):
        def fake(method, url, headers, data=None):
            return {"login": "me"} if url.endswith("/user") else {"number": 1, "body": comment if "comments" in url else body}
        api = "https://api.github.com/repos/o/r/"
        with mock.patch.object(sources, "http_json", fake):
            return sources.GitHub({"repos": ["o/r"]}, "t", None)._thread("o/r", {
                "id": "1", "reason": "comment", "subject": {"title": title, "url": api + "issues/1", "latest_comment_url": api + "issues/comments/2"}})


class CutAfterMaskTest(Received):
    """本文に載せる前に短くする所（それまでの会話、コメント、説明など）でも、伏せてから切る。"""

    def places(self):
        return {"Slack の前の会話": (sources.CONTEXT_MAX, self.slack),
                "Jira のコメント": (sources.JIRA_MAX, lambda t: self.jira(comment={"comments": [{"author": {}, "body": t}]})),
                "Jira の説明": (sources.JIRA_MAX, lambda t: self.jira(description=t)),
                "GitHub の本文": (sources.GITHUB_MAX, lambda t: self.github(body=t)),
                "GitHub のコメント": (sources.GITHUB_MAX, lambda t: self.github(comment=t))}

    def test_no_piece_of_a_secret_is_left_wherever_the_cut_falls(self):
        for name, (limit, build) in self.places().items():
            for s in SECRETS:
                for inside in range(1, len(s) + 1):
                    text = "あ" * (limit - inside - 1) + " " + s + " うしろ"
                    body = build(text)["body"]
                    self.assertIn("ああああ", body, name)
                    for i in range(len(core(s)) - 3):
                        self.assertNotIn(core(s)[i:i + 4], body, (name, s, inside))

    def test_titles_and_whole_bodies_are_masked_before_the_cut_too(self):
        """題名と、本文全体を短くする所。前に付く字（名前、課題の番号など）があるので、切れ目の前後を広めにずらす。"""
        for name, (limit, field, build) in {
                "Slack の題名": (80, "title", lambda t: self.slack("前", new=t)),
                "Slack の本文": (sources.BODY_MAX, "body", lambda t: self.slack("前", new=t)),
                "Jira の題名": (100, "title", lambda t: self.jira(summary=t)),
                "Confluence の題名": (100, "title", lambda t: self.confluence(title=t)),
                "Confluence の本文": (sources.BODY_MAX, "body", lambda t: self.confluence(body={"view": {"value": t}})),
                "GitHub の題名": (100, "title", lambda t: self.github(title=t))}.items():
            cuts = 0
            for s in SECRETS:
                for inside in range(1, len(s) + 40):
                    text = "あ" * (limit - inside - 1) + " " + s + " うしろ" + "い" * 300
                    got = build(text)[field]
                    self.assertTrue(got.endswith("…（以下省略）"), name)
                    cuts += "い" not in got
                    for i in range(len(core(s)) - 3):
                        self.assertNotIn(core(s)[i:i + 4], got, (name, s, inside))
            self.assertGreater(cuts, 100, name)

    def test_each_part_is_still_shortened(self):
        for name, (limit, build) in self.places().items():
            body = build("い" * 5000)["body"]
            self.assertEqual(body.count("い"), limit, name)
            self.assertIn("い…（以下省略）", body, name)

    def test_long_parts_do_not_take_long(self):
        for name, (_, build) in self.places().items():
            began = time.perf_counter()
            build("a" * 1_000_000 + " " + "a@" * 500_000)
            self.assertLess(time.perf_counter() - began, MaskSpeedTest.LIMIT, name)

    def test_text_from_outside_is_shortened_only_in_clip(self):
        """伏せる前の文章を扱うファイルでは、先頭の何字かを取る書き方（x[:n]）を clip の中だけに限る。
        順番を間違えた所（切ってから伏せる）を、新しく足したときに気づくため。"""
        for module in (sources, engine):
            with open(module.__file__, encoding="utf-8") as f:
                tree = ast.parse(f.read())
            allowed = {id(x) for fn in ast.walk(tree) if isinstance(fn, ast.FunctionDef) and fn.name == "clip" for x in ast.walk(fn)}
            cuts = [x.lineno for x in ast.walk(tree) if isinstance(x, ast.Slice) and x.upper and not x.lower and id(x) not in allowed]
            self.assertEqual(cuts, [], "%s: x[:n] ではなく clip(x, n) を使ってください（伏せてから切るため）" % module.__name__)


class PersonTest(Received):
    """人の名前も、出来事にする前に伏せる（受信側ごと）。"""
    NAMES = {"tanaka@example.com": "[メール]", "田中 tanaka@example.com": "田中 [メール]", "090-1234-5678": "[電話]",
             "xoxb-1234567890-abcdef": "[認証情報]"}
    PLAIN = ["佐藤", "Hana Sato", "佐藤 Hana（PdM）/ 決済_2 😀", "sato-h.2", "@sato", "O'Neil, J.", " 前後に空白 ", "token 係", "田中＠大阪"]

    def slack_item(self, name, text="はい", me="自分"):
        def fake(method, url, headers, data=None):
            return {"ok": True, "user_id": "ME", "user": {"profile": {"display_name": me if "user=ME" in url else name}}}
        s = sources.Slack({"channels": {"C1": "dev"}}, "t", None)
        with mock.patch.object(sources, "http_json", fake):
            return s.build("C1", {"ts": "2.0", "thread_ts": "1.0", "user": "U", "text": text}, [{"ts": "1.0", "user": "U", "text": "前"}], [])

    def items(self, name):
        who = {"accountId": "A", "displayName": name}

        def github(method, url, headers, data=None):
            return {"login": "me"} if url.endswith("/user") else {"number": 1, "body": "x", "user": {"login": name}}
        api = "https://api.github.com/repos/o/r/issues/"
        out = {"slack": self.slack_item(name), "jira": self.jira(assignee=who, comment={"comments": [{"author": who, "body": "x"}]})}
        out["confluence"] = self.confluence(by=who, space={"key": "DEV", "name": name})
        with mock.patch.object(sources, "http_json", github):
            out["github"] = sources.GitHub({"repos": ["o/r"]}, "t", None)._thread("o/r", {
                "id": "1", "reason": "comment", "subject": {"title": "x", "url": api + "1", "latest_comment_url": api + "comments/2"}})
        return out

    def test_names_are_masked_everywhere_in_the_item(self):
        for name, want in self.NAMES.items():
            for service, it in self.items(name).items():
                self.assertEqual(it["sender"], want, service)
                for piece in ("tanaka", "example.com", "1234"):
                    self.assertNotIn(piece, repr(it), (service, name))

    def test_plain_names_do_not_change(self):
        for name in self.PLAIN:
            for service, it in self.items(name).items():
                self.assertEqual(it["sender"], name, service)
            self.assertIn("佐藤" if name == "佐藤" else name.strip(), self.items(name)["jira"]["body"])

    def test_missing_names_have_the_same_words_as_before(self):
        got = self.items(None)
        self.assertEqual([got[k]["sender"] for k in ("jira", "confluence")], ["", ""])
        self.assertEqual(got["confluence"]["place"], "Confluence")
        self.assertIn("担当: なし", got["jira"]["body"])
        self.assertIn("コメント ?: x", got["jira"]["body"])
        self.assertEqual(got["slack"]["sender"], "U")

    def test_mention_joined_to_other_letters_does_not_leave_a_piece(self):
        self.assertNotIn("example", self.slack_item("tanaka.t@example.com", "x.y<@U>")["body"])
        node = {"type": "paragraph", "content": [{"type": "text", "text": "x.y"}, {"type": "mention", "attrs": {"text": "@tanaka.t@example.com"}}]}
        self.assertNotIn("example", self.jira(description=node)["body"])

    def test_name_does_not_change_who_acted_or_where_to_reply(self):
        """自分と相手の名前が、伏せると同じになっても、ID で見分ける。返信の宛先も名前によらない。"""
        def fake(method, url, headers, data=None):
            return {"ok": True, "user_id": "ME", "messages": [],
                    "user": {"profile": {"display_name": "me@example.com" if "user=ME" in url else "you@example.com"}}}
        s = sources.Slack({"channels": {"C1": "dev"}}, "t", None)
        with mock.patch.object(sources, "http_json", fake):
            mine, theirs = (s.on_message({"type": "message", "channel": "C1", "user": u, "text": "x", "ts": "2.0"})[0] for u in ("ME", "U"))
        self.assertEqual((mine, [i["sender"] for i in theirs]), ([], ["[メール]"]))
        for service, it in self.items("tanaka@example.com").items():
            plain = self.items("佐藤")[service]
            self.assertEqual([it[k] for k in ("uid", "version", "place_id", "tags", "url", "meta")],
                             [plain[k] for k in ("uid", "version", "place_id", "tags", "url", "meta")], service)

    def test_names_are_read_only_through_person(self):
        """受信側で人の名前を読む所と、sender に入れる所は、どれも person を通す。サービスを足したときの漏れに気づくため。"""
        with open(sources.__file__, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        ok = {id(x) for c in ast.walk(tree) if isinstance(c, ast.Call) and getattr(c.func, "id", "") == "person" for x in ast.walk(c)}
        keys = ("displayName", "display_name", "real_name")
        raw = [x.lineno for x in ast.walk(tree) if isinstance(x, ast.Constant) and x.value in keys and id(x) not in ok]
        self.assertEqual(raw, [], "人の名前は person(…) を通して読んでください")
        sent = [v for d in ast.walk(tree) if isinstance(d, ast.Dict) for k, v in zip(d.keys, d.values) if getattr(k, "value", "") == "sender"]
        sent += [a.value for a in ast.walk(tree) if isinstance(a, ast.Assign) for t in a.targets
                 if isinstance(t, ast.Subscript) and getattr(t.slice, "value", "") == "sender"]
        self.assertGreaterEqual(len(sent), 4)
        # 変数で渡す2つ（Slack の who、GitHub の actor）は、名前を決めてある。上の2つのテストが中身を確かめている
        self.assertEqual([v.lineno for v in sent if id(v) not in ok and getattr(v, "id", "") not in ("who", "actor")], [],
                         "sender には person(…) を入れてください")


if __name__ == "__main__":
    unittest.main()
