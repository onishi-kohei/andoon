"""アプリの名前が「見回り番（Mimawari）」だったころの設定を、初回の起動で一度だけ引き継ぐ。

名前を変えたときに保存先とキーチェーンの項目名も変わり、以前の設定が見えなくなった。
元のデータは消さない（写すだけ）。出来事や実行の記録（データベース）は引き継がない。
"""
import os
import shutil

from . import config

FILES = {"config.json": "設定", "workflows.json": "ワークフロー"}
DONE = "legacy_checked"


def take_over(folder, store):
    """利用者に見せる問題を返す。引き継いだものは記録に残す（トークンは名前だけ。値は書かない）。"""
    if store.get(DONE):
        return []
    store.set(DONE, True)  # 失敗しても繰り返さない。あとから消した設定が、次の起動で戻らないように
    old = config.old_dir()
    if not old:
        return []
    moved, problems = [], []
    # ファイルは、新しい側にどちらもないときだけ。片方だけ写すと、いまの設定と以前のワークフローが混ざる
    if os.path.isdir(old) and not any(os.path.exists(os.path.join(folder, n)) for n in FILES):
        for name, label in FILES.items():
            src, dst = os.path.join(old, name), os.path.join(folder, name)
            if not os.path.isfile(src):
                continue
            try:
                with open(src, "rb") as f, os.fdopen(os.open(dst + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as g:
                    shutil.copyfileobj(f, g)
                os.replace(dst + ".tmp", dst)
                moved.append(label)
            except OSError as e:
                problems.append("以前の%sを引き継げませんでした: %s" % (label, e.strerror or type(e).__name__))
    tokens = []
    for name in config.SECRETS:
        value = "" if config.secret(name) else config.secret(name, service=config.OLD_SERVICE)
        if not value:
            continue
        try:
            config.set_secret(name, value)
            tokens.append(name)
        except config.ConfigError as e:
            problems.append("以前のトークン（%s）を引き継げませんでした。設定で入れ直してください: %s" % (name, e))
    if tokens:
        moved.append("トークン（%s）" % "、".join(tokens))
    if moved:
        store.log("legacy", "以前の名前（Mimawari）の設定から引き継ぎました: %s。元のデータは残してあります" % "、".join(moved))
    return problems
