#!/usr/bin/env python3
"""PR の本文から、マージで閉じる Issue の番号を抜き出す。

    gh api repos/OWNER/REPO/pulls/番号 --jq .body | python3 scripts/closing_issues.py

標準入力の本文を読み、番号を1行に1つずつ出す。自動マージ（.github/workflows/ci.yml）が使う。
GitHub Actions のトークンでマージすると、GitHub は「Closes #番号」の Issue を閉じてくれないため。

コードの書式（バッククォートで囲んだ部分と、``` や ~~~ で囲んだコードブロック）の中は拾わない。
説明の例として書いた言葉で、関係のない Issue を閉じないため。
"""
import re
import sys

# GitHub が受け付ける言葉と同じにする。「encloses #3」のように、ほかの単語の一部になっているものは拾わない。
# 番号は「#」付きだけ。「owner/repo#3」のような、よそのリポジトリの指定は言葉の直後に「#」が来ないので拾わない。
_CLOSING = re.compile(
    r"(?<![A-Za-z0-9_-])(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?):?[ \t]+#([0-9]+)(?![A-Za-z0-9_])",
    re.IGNORECASE,
)


_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})(.*)")
_TICKS = re.compile(r"`+")
_BLANK_LINE = re.compile(r"\n[ \t\r]*\n")


def _inline_code(text, begin, end, spans):
    """text の begin から end までにあるインラインコードの範囲を spans に足す。"""
    runs = [m for m in _TICKS.finditer(text, begin, end)]
    i = 0
    while i < len(runs):
        opener = runs[i]
        width = opener.end() - opener.start()
        for j in range(i + 1, len(runs)):
            closer = runs[j]
            # 空行で段落が切れたら、そこから先とは対にならない
            if _BLANK_LINE.search(text, opener.end(), closer.start()):
                break
            if closer.end() - closer.start() == width:
                spans.append((opener.start(), closer.end()))
                i = j
                break
        # 対がなければ、ただの文字。そのあとの言葉まで無視すると、閉じるはずの Issue が残る
        i += 1


def _code_spans(body):
    """コードの書式になっている範囲（始まり, 終わり）を返す。"""
    spans = []
    fence = None  # 開いているコードブロックの (記号, 長さ, 始まり)
    prose = 0  # 地の文の始まり
    pos = 0
    for line in body.splitlines(True):
        found = _FENCE.match(line.rstrip("\r\n"))
        if fence is None:
            # 開く行の「```」のあとにバッククォートがあれば、コードブロックではなくインラインコード
            if found and not (found.group(1)[0] == "`" and "`" in found.group(2)):
                _inline_code(body, prose, pos, spans)
                fence = (found.group(1)[0], len(found.group(1)), pos)
        elif found and found.group(1)[0] == fence[0] and len(found.group(1)) >= fence[1] and not found.group(2).strip():
            spans.append((fence[2], pos + len(line)))
            fence = None
            prose = pos + len(line)
        pos += len(line)
    if fence is None:
        _inline_code(body, prose, len(body), spans)
    else:
        # 閉じる行がなければ、本文の終わりまでコードブロック（GitHub の表示と同じ）
        spans.append((fence[2], len(body)))
    return spans


def closing_issues(body):
    """本文に「Closes #番号」などで挙がった Issue の番号を、出てきた順に、重複なく返す。"""
    body = body or ""
    spans = _code_spans(body)
    numbers = []
    for found in _CLOSING.finditer(body):
        if any(begin <= found.start() < end for begin, end in spans):
            continue
        number = int(found.group(1))
        if number > 0 and number not in numbers:
            numbers.append(number)
    return numbers


if __name__ == "__main__":
    # ランナーの文字コードの設定に左右されないよう、UTF-8 と決めて読む
    text = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    for n in closing_issues(text):
        print(n)
