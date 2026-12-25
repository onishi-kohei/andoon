#!/usr/bin/env python3
"""PR の本文から、マージで閉じる Issue の番号を抜き出す。

    gh api repos/OWNER/REPO/pulls/番号 --jq .body | python3 scripts/closing_issues.py

標準入力の本文を読み、番号を1行に1つずつ出す。自動マージ（.github/workflows/ci.yml）が使う。
GitHub Actions のトークンでマージすると、GitHub は「Closes #番号」の Issue を閉じてくれないため。

コードの書式（バッククォートで囲んだ部分と、``` や ~~~ で囲んだコードブロック）の中は拾わない。
説明の例として書いた言葉で、関係のない Issue を閉じないため。どこがコードか迷う形では、拾う。
"""
import re
import sys

# GitHub が受け付ける言葉と同じにする。「encloses #3」のように、ほかの単語の一部になっているものは拾わない。
# 番号は「#」付きだけ。「owner/repo#3」のような、よそのリポジトリの指定は言葉の直後に「#」が来ないので拾わない。
_CLOSING = re.compile(
    r"(?<![A-Za-z0-9_-])(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?):?[ \t]+#([0-9]+)(?![A-Za-z0-9_])",
    re.IGNORECASE,
)

# これより長い番号の Issue はない。Python は 4300 桁を超える数字を整数にできずに落ちるので、整数にする前に除く
_MAX_DIGITS = 10

# 開く行は、箇条書きの記号と同じ行にあってもよい（「- ```sh」）
_OPEN = re.compile(r"([ \t]*(?:(?:[-*+]|[0-9]{1,9}[.)])[ \t]+)*)(`{3,}(?=[^`]*$)|~{3,})")
_CLOSE = re.compile(r"([ \t]*)(`{3,}|~{3,})[ \t\r]*$")
_QUOTE = re.compile(r" {0,3}> ?")
_TICKS = re.compile(r"`+")
# この行の前で、インラインコードは必ず切れる
_NEW_BLOCK = re.compile(r"[ \t>]*(?:$|[-*+][ \t]|#{1,6}[ \t])")


def _strip_quotes(line, limit=None):
    """行頭の引用の記号を limit 個まで（なければ全部）外し、(外した数, 残り) を返す。"""
    depth = pos = 0
    while limit is None or depth < limit:
        found = _QUOTE.match(line, pos)
        if not found:
            break
        depth += 1
        pos = found.end()
    return depth, line[pos:]


def _width(space):
    return len(space.expandtabs(4))


def _fenced_lines(lines):
    """コードブロックの行の番号を返す。囲みの行が1つでもそろわなければ、空を返す。

    そろわない本文では、閉じる行を開く行と取り違えて、地の文をコードとみなすおそれがある。
    閉じ忘れは気づきにくいので、迷ったら何も除かず、拾う側に倒す。
    """
    fenced = set()
    fence = None  # 開いているコードブロックの (記号, 引用の深さ, 字下げ, 行の番号)
    comment = False
    for n, line in enumerate(lines):
        if fence:
            mark, depth, indent, start = fence
            quotes, rest = _strip_quotes(line, depth)
            text = rest.strip()
            if quotes < depth or (text and _width(rest[:len(rest) - len(rest.lstrip())]) < indent):
                return set()  # 閉じる行がないまま、引用や箇条書きの項目が終わった
            found = _CLOSE.match(rest)
            if found and found.group(2).startswith(mark) and _width(found.group(1)) < indent + 4:
                fenced.update(range(start, n + 1))
                fence = None
            continue
        depth, rest = _strip_quotes(line)
        # HTML コメントの中の囲みの行は、コードブロックを始めない
        comment = comment or rest.lstrip().startswith("<!--")
        if comment:
            comment = "-->" not in line
            continue
        found = _OPEN.match(rest)
        if found:
            fence = (found.group(2), depth, _width(found.group(1)), n)
    return set() if fence else fenced


def _hide_inline_code(line):
    """行の中で対になるバッククォートの範囲を伏せ、(伏せた行, 対にならないものが残ったか) を返す。"""
    runs = [(m.start(), m.end()) for m in _TICKS.finditer(line)]
    last = {end - start: i for i, (start, end) in enumerate(runs)}
    parts = []
    done = i = 0
    unpaired = False
    while i < len(runs):
        start, end = runs[i]
        before = line[done:start]
        if (len(before) - len(before.rstrip("\\"))) % 2:
            start += 1  # 「\」で打ち消した1つめは、ただの文字
        width = end - start
        if width and last.get(width, -1) > i:
            i += 1
            while runs[i][1] - runs[i][0] != width:
                i += 1
            # 前後の文字がつながって別の言葉にならないよう、同じ長さの記号に置き換える
            parts += [line[done:start], "`" * (runs[i][1] - start)]
            done = runs[i][1]
        elif width:
            unpaired = True
        i += 1
    return "".join(parts) + line[done:], unpaired


def _without_code(body):
    """本文から、コードの書式の中の文字を取り除く。"""
    lines = body.split("\n")
    fenced = _fenced_lines(lines)
    kept = []
    unpaired = False
    for n, line in enumerate(lines):
        if n in fenced:
            unpaired = False
            continue
        if _NEW_BLOCK.match(line.rstrip("\r")):
            unpaired = False
        # 対にならないものが前の行にあると、この行のどこがコードかは決められないので、伏せない
        if not unpaired:
            line, unpaired = _hide_inline_code(line)
        kept.append(line)
    return "\n".join(kept)


def closing_issues(body):
    """本文に「Closes #番号」などで挙がった Issue の番号を、出てきた順に、重複なく返す。"""
    numbers = []
    for found in _CLOSING.finditer(_without_code(body or "")):
        digits = found.group(1).lstrip("0")
        if not 0 < len(digits) <= _MAX_DIGITS:
            continue
        number = int(digits)
        if number not in numbers:
            numbers.append(number)
    return numbers


if __name__ == "__main__":
    # ランナーの文字コードの設定に左右されないよう、UTF-8 と決めて読む
    text = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    for n in closing_issues(text):
        print(n)
