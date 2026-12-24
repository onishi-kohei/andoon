#!/usr/bin/env python3
"""PR の本文から、マージで閉じる Issue の番号を抜き出す。

    gh api repos/OWNER/REPO/pulls/番号 --jq .body | python3 scripts/closing_issues.py

標準入力の本文を読み、番号を1行に1つずつ出す。自動マージ（.github/workflows/ci.yml）が使う。
GitHub Actions のトークンでマージすると、GitHub は「Closes #番号」の Issue を閉じてくれないため。
"""
import re
import sys

# GitHub が受け付ける言葉と同じにする。「encloses #3」のように、ほかの単語の一部になっているものは拾わない。
# 番号は「#」付きだけ。「owner/repo#3」のような、よそのリポジトリの指定は言葉の直後に「#」が来ないので拾わない。
_CLOSING = re.compile(
    r"(?<![A-Za-z0-9_-])(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?):?[ \t]+#([0-9]+)(?![A-Za-z0-9_])",
    re.IGNORECASE,
)


def closing_issues(body):
    """本文に「Closes #番号」などで挙がった Issue の番号を、出てきた順に、重複なく返す。"""
    numbers = []
    for found in _CLOSING.finditer(body or ""):
        number = int(found.group(1))
        if number > 0 and number not in numbers:
            numbers.append(number)
    return numbers


if __name__ == "__main__":
    # ランナーの文字コードの設定に左右されないよう、UTF-8 と決めて読む
    text = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    for n in closing_issues(text):
        print(n)
