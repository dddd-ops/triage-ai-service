# app パッケージの入口。
# 各モジュールは loguru を直接 import しているため、ログ書式の設定を
# main.py 経由でしか当てられていなかった（test_manual.py などでは既定書式のまま）。
# ここで一度読み込むことで、app 配下を import した時点で書式が有効になる。
from app.core import logging as _logging  # noqa: F401
