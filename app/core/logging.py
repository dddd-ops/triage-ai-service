from loguru import logger
import sys


def _formatter(record) -> str:
    """
    ログの書式を組み立てる。

    このコードでは logger.error("Xxx failed", error=str(e)) のように
    例外の内容を error= で渡している。loguru はこれを record["extra"] に入れるため、
    書式に extra が無いと「失敗した」としか出力されず、原因が一切追えなくなる。
    （実際これが原因で、LLM分析が全滅していたことに長期間気づけなかった）
    そこで extra が入っている時だけ末尾に出す。
    """
    fmt = "{time:YYYY-MM-DD HH:mm:ss} | {level: <8} | {name}:{function}:{line} | {message}"
    if record["extra"]:
        fmt += " | {extra}"
    return fmt + "\n"


def configure_logging(level: str = "info") -> None:
    logger.remove()
    logger.add(sys.stdout, level=level.upper(), backtrace=False, diagnose=False,
               format=_formatter)


# import 時に既定設定を当てる。
# create_app() 以外の入口（test_manual.py など）から使われた場合でも
# extra が出る状態にしておくため。level は create_app 側で上書きされる。
configure_logging()
