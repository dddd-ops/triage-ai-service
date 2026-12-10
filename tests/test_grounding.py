"""根拠のない具体情報（電話番号・URL・金額・絶対日付）の検知テスト（API 不要）。
拾うべき例と、拾ってはいけない例の両方を置く。"""

from app.core.grounding import extract_specifics, find_ungrounded_specifics

KB = (
    "サポート窓口の案内\n電話: 0120-456-789（受付 9:00〜18:00）\n"
    "詳細は https://support.example.com/contact を参照。\n"
    "初期費用は 50,000円 です。次回メンテナンスは 2026年9月20日 です。"
)


def test_根拠にある電話番号は拾わない():
    assert find_ungrounded_specifics("窓口は 0120-456-789 です。", KB) == []


def test_根拠にない電話番号は拾う():
    assert find_ungrounded_specifics("窓口は 012-3456-7890 です。", KB) == ["012-3456-7890"]


def test_区切りが違っても同じ番号なら根拠ありと見なす():
    assert find_ungrounded_specifics("窓口は 0120 456 789 です。", KB) == []


def test_根拠にないURLは拾う():
    got = find_ungrounded_specifics("こちら https://example.com/help をご覧ください。", KB)
    assert got == ["https://example.com/help"]


def test_根拠にあるURLは末尾の句点があっても拾わない():
    assert find_ungrounded_specifics("詳細は https://support.example.com/contact。", KB) == []


def test_根拠にない金額は拾う():
    assert find_ungrounded_specifics("月額は 9,800円 です。", KB) == ["9,800円"]


def test_根拠にある金額は拾わない():
    assert find_ungrounded_specifics("初期費用は ¥50,000 です。", KB) == []


def test_相対日付は対象外():
    assert find_ungrounded_specifics("本日中に確認し、来週ご連絡します。翌営業日にも再確認します。", KB) == []


def test_根拠にない絶対日付は拾う():
    assert find_ungrounded_specifics("2026年10月1日に対応します。", KB) == ["2026年10月1日"]


def test_根拠にある日付は年の有無が違っても拾わない():
    assert find_ungrounded_specifics("9月20日にメンテナンスがあります。", KB) == []


def test_問合せ文にある情報は根拠として扱える():
    ticket = "チケット#1234 の件です。03-1234-5678 に折り返してください。"
    assert find_ungrounded_specifics("03-1234-5678 へお電話します。", KB + "\n" + ticket) == []


def test_日付の一部を電話番号と誤認しない():
    assert find_ungrounded_specifics("2026年9月20日に実施。", KB) == []
    kinds = [k for k, _ in extract_specifics("2026-09-20 に実施")]
    assert kinds == ["date"]


def test_複数の未根拠を出現順で重複なく返す():
    text = "電話 012-3456-7890、URL https://a.example/x、再度 012-3456-7890。"
    assert find_ungrounded_specifics(text, KB) == ["012-3456-7890", "https://a.example/x"]


def test_日付形式のパスを含むURLは全体を1件のURLとして拾い日付とは誤認しない():
    text = "こちら https://support.example.com/articles/2026/09/20/maintenance-notice をご覧ください。"
    got = extract_specifics(text)
    assert got == [("url", "https://support.example.com/articles/2026/09/20/maintenance-notice")]


def test_万円単位の金額は根拠の円表記と数値が違えば拾う():
    assert find_ungrounded_specifics("初期費用は50万円です。", "初期費用は50,000円です。") == ["50万円"]


def test_万円単位の金額は根拠の円表記と数値が同じなら拾わない():
    assert find_ungrounded_specifics("初期費用は50万円です。", "初期費用は500,000円です。") == []


def test_年ありの全角日付は年なしパターンと二重に拾わない():
    got = extract_specifics("次回メンテナンスは 2026年9月20日 です。")
    assert got == [("date", "2026年9月20日")]
