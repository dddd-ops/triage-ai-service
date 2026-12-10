r"""git フック（コミット前チェック）を導入・修復するスクリプト。

使い方:
    .venv\Scripts\python.exe scripts\install_hooks.py

なぜ専用スクリプトが要るか:
pre-commit install が生成するフックには、venv の python への絶対パスが
Windows 形式（円記号区切り）で埋め込まれる。このリポジトリの置き場所には
日本語（01_題材_トリアージAI）が含まれるため、git がフックを実行する
sh からはそのパスを解決できず、毎回「pre-commit not found」で失敗する。
そこで install 直後に、リポジトリ直下からの相対パス（スラッシュ区切り）へ
書き換える。pre-commit install をやり直したときは、このスクリプトを
実行し直すこと。
"""

import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
HOOK = REPO / ".git" / "hooks" / "pre-commit"
VENV_PYTHON_POSIX = ".venv/Scripts/python.exe"


def main() -> int:
    subprocess.run(
        [sys.executable, "-m", "pre_commit", "install"],
        cwd=REPO,
        check=True,
    )

    text = HOOK.read_text(encoding="utf-8", errors="surrogateescape")
    patched, n = re.subn(
        r"^INSTALL_PYTHON=.*$",
        f"INSTALL_PYTHON='{VENV_PYTHON_POSIX}'",
        text,
        count=1,
        flags=re.MULTILINE,
    )
    if n != 1:
        print("INSTALL_PYTHON 行が見つからない。フックの形式が変わった可能性がある。")
        return 1

    HOOK.write_text(patched, encoding="utf-8", errors="surrogateescape", newline="")
    print(f"フックを相対パスへ書き換えた: {HOOK}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
