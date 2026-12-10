"""回答案に含まれる具体情報（電話番号・URL・金額・絶対日付）を抽出し、
根拠本文（検索結果の本文＋顧客の問合せ文）に無いものを列挙する。
LLM を使わない純粋ロジック。根拠：簡易RAG_仕様.md 6.4 節。

なぜ必要か：ナレッジが無い状態で回答案を生成すると、架空の電話番号が出た
（実行ログ 20260905_044326.md、バックログ No.59）。担当者が編集する前提でも見逃すと事故になる。
"""

import re

# 全角数字・全角ハイフン類を半角に寄せる（比較は正規化後の文字列で行う）
_FULLWIDTH = str.maketrans("０１２３４５６７８９－‐―ー", "0123456789----")

# 絶対日付。「2026年9月20日」「2026/9/20」「2026-09-20」「9月20日」
_DATE_FULL = re.compile(r"(\d{4})\s?[年/\-.]\s?(\d{1,2})\s?[月/\-.]\s?(\d{1,2})\s?日?")
_DATE_MD = re.compile(r"(?<!\d)(\d{1,2})\s?月\s?(\d{1,2})\s?日")
# 電話番号。「0120-456-789」「03-1234-5678」「012 3456 7890」。先頭 0、区切りはハイフン類か空白
_PHONE = re.compile(r"(?<!\d)0\d{1,4}[-\s]\d{1,4}[-\s]\d{3,4}(?!\d)")
# URL。末尾の句読点・閉じ括弧は含めない
_URL = re.compile(r"(?:https?://|www\.)[^\s、。）)」』]+")
# 金額。「¥50,000」「50,000円」「9,800 円」に加え、「50万円」「1億円」「¥50万」のような
# 万・億単位も許容する（円は¥側では省略可）。「1億2,000万円」のような複合単位は対象外
_MONEY = re.compile(r"[¥￥]\s?\d[\d,]*\s?(?:万|億)?円?|\d[\d,]*\s?(?:万|億)?円")


def _norm(text: str) -> str:
    return text.translate(_FULLWIDTH)


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


def _money_value(raw: str) -> int:
    """金額の原文を円換算した整数値にする。万・億は位取りを掛け直す
    （「50万円」500000 と「50,000円」50000 を区別するため）。"""
    n = _norm(raw)
    m = re.search(r"\d[\d,]*", n)
    base = int(m.group().replace(",", ""))
    if "億" in n:
        return base * 100_000_000
    if "万" in n:
        return base * 10_000
    return base


def extract_specifics(text: str) -> list[tuple[str, str]]:
    """(種別, 原文) を出現順に返す。種別: phone / url / money / date。
    URL を最初に抽出してマスクし、その後に日付・電話番号・金額を探す
    （URL のパスに含まれる日付形式の断片を、日付として二重に拾わないため）。
    日付は年ありパターンを先に確定させてマスクしてから年なしパターンを探す
    （「2026年9月20日」から「9月20日」を二重に拾わないため）。"""
    found: list[tuple[int, str, str]] = []
    t = _norm(text)
    masked = list(t)

    for m in _URL.finditer(t):
        found.append((m.start(), "url", text[m.start() : m.end()]))
        for i in range(m.start(), m.end()):
            masked[i] = " "
    t_after_url = "".join(masked)

    for m in _DATE_FULL.finditer(t_after_url):
        found.append((m.start(), "date", text[m.start() : m.end()]))
        for i in range(m.start(), m.end()):
            masked[i] = " "
    t_after_full_date = "".join(masked)

    for m in _DATE_MD.finditer(t_after_full_date):
        found.append((m.start(), "date", text[m.start() : m.end()]))
        for i in range(m.start(), m.end()):
            masked[i] = " "
    t3 = "".join(masked)

    for m in _PHONE.finditer(t3):
        found.append((m.start(), "phone", text[m.start() : m.end()]))
    for m in _MONEY.finditer(t3):
        found.append((m.start(), "money", text[m.start() : m.end()]))

    found.sort(key=lambda f: f[0])
    return [(kind, raw) for _, kind, raw in found]


def _key(kind: str, raw: str) -> str:
    """比較用のキー。区切りや年の有無の違いを吸収する。"""
    n = _norm(raw)
    if kind == "phone":
        return f"{kind}:{_digits(n)}"
    if kind == "money":
        return f"money:{_money_value(n)}"
    if kind == "url":
        return f"url:{n.rstrip('.,。、/')}"
    if kind == "date":
        m = _DATE_FULL.search(n) or _DATE_MD.search(n)
        groups = m.groups()
        month, day = groups[-2], groups[-1]  # 年は比較に使わない（「9月20日」と「2026年9月20日」を同一視）
        return f"date:{int(month)}-{int(day)}"
    return f"{kind}:{n}"


def find_ungrounded_specifics(text: str, grounding_text: str) -> list[str]:
    """text に含まれる具体情報のうち、grounding_text に無いものの原文を返す（重複除去・出現順）。"""
    grounded_keys = {_key(k, r) for k, r in extract_specifics(grounding_text)}
    out: list[str] = []
    seen: set[str] = set()
    for kind, raw in extract_specifics(text):
        key = _key(kind, raw)
        if key in grounded_keys or key in seen:
            continue
        seen.add(key)
        out.append(raw)
    return out
