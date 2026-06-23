import pandas as pd
import pytest

from app.cleaning import clean_dataframe, normalize_date, normalize_amount
from app.anomaly import detect_anomalies


# ─── normalize_date ────────────────────────────────────────────────────────────

def test_normalize_date_dd_mm_yyyy():
    assert normalize_date("04-09-2024") == "2024-09-04"

def test_normalize_date_yyyy_slash_mm_slash_dd():
    assert normalize_date("2024/02/05") == "2024-02-05"

def test_normalize_date_iso():
    assert normalize_date("2024-03-15") == "2024-03-15"

def test_normalize_date_empty_string():
    assert normalize_date("") is None

def test_normalize_date_none():
    assert normalize_date(None) is None

def test_normalize_date_unparseable():
    assert normalize_date("not-a-date") is None


# ─── normalize_amount ─────────────────────────────────────────────────────────

def test_normalize_amount_dollar_prefix():
    assert normalize_amount("$11325.79") == 11325.79

def test_normalize_amount_comma_thousands():
    assert normalize_amount("1,234.50") == 1234.5

def test_normalize_amount_plain_float():
    assert normalize_amount("6874.1") == 6874.1

def test_normalize_amount_integer_string():
    assert normalize_amount("500") == 500.0

def test_normalize_amount_none():
    assert normalize_amount(None) is None

def test_normalize_amount_empty():
    assert normalize_amount("") is None

def test_normalize_amount_unparseable_returns_none():
    assert normalize_amount("abc") is None

def test_normalize_amount_dollar_with_commas():
    assert normalize_amount("$1,000.00") == 1000.0


# ─── clean_dataframe ─────────────────────────────────────────────────────────

def _make_row(**overrides):
    base = {
        "txn_id": "TXN001",
        "date": "04-09-2024",
        "merchant": "Swiggy",
        "amount": "500",
        "currency": "inr",
        "status": "success",
        "category": "Food",
        "account_id": "ACC1",
        "notes": "",
    }
    base.update(overrides)
    return base


def test_clean_fills_blank_category_with_uncategorised():
    df = pd.DataFrame([_make_row(category=None)])
    out = clean_dataframe(df)
    assert out.loc[0, "category"] == "Uncategorised"


def test_clean_generates_txn_id_for_blank_rows():
    df = pd.DataFrame([_make_row(txn_id=None)])
    out = clean_dataframe(df)
    assert out.loc[0, "txn_id"] == "GEN-0001"


def test_clean_uppercases_currency():
    df = pd.DataFrame([_make_row(currency="inr")])
    out = clean_dataframe(df)
    assert out.loc[0, "currency"] == "INR"


def test_clean_uppercases_status():
    df = pd.DataFrame([_make_row(status="success")])
    out = clean_dataframe(df)
    assert out.loc[0, "status"] == "SUCCESS"


def test_clean_normalises_date():
    df = pd.DataFrame([_make_row(date="04-09-2024")])
    out = clean_dataframe(df)
    assert out.loc[0, "date"] == "2024-09-04"


def test_clean_strips_dollar_from_amount():
    df = pd.DataFrame([_make_row(amount="$750.00")])
    out = clean_dataframe(df)
    assert out.loc[0, "amount"] == 750.0


def test_clean_drops_rows_with_unparseable_amount():
    rows = [_make_row(txn_id="T1", amount="N/A"), _make_row(txn_id="T2", amount="200")]
    df = pd.DataFrame(rows)
    out = clean_dataframe(df)
    assert len(out) == 1
    assert out.loc[0, "txn_id"] == "T2"


def test_clean_drops_exact_duplicates():
    row = _make_row()
    row2 = dict(row, txn_id="TXN002")  # same data, different id → still a dup
    df = pd.DataFrame([row, row2])
    out = clean_dataframe(df)
    assert len(out) == 1


def test_clean_keeps_non_duplicate_rows():
    row1 = _make_row(txn_id="T1", amount="100")
    row2 = _make_row(txn_id="T2", amount="200")  # different amount → not a dup
    df = pd.DataFrame([row1, row2])
    out = clean_dataframe(df)
    assert len(out) == 2


def test_clean_generates_sequential_placeholder_ids():
    rows = [_make_row(txn_id=None), _make_row(txn_id=None, amount="300")]
    df = pd.DataFrame(rows)
    out = clean_dataframe(df)
    assert set(out["txn_id"].tolist()) == {"GEN-0001", "GEN-0002"}


# ─── detect_anomalies ─────────────────────────────────────────────────────────

def _txn(txn_id, merchant, amount, currency, account_id="ACC1"):
    return {"txn_id": txn_id, "merchant": merchant, "amount": float(amount),
            "currency": currency, "account_id": account_id}


def test_anomaly_flags_usd_domestic_merchant():
    df = pd.DataFrame([_txn("T1", "Swiggy", 100, "USD")])
    out = detect_anomalies(df)
    assert out.loc[0, "is_anomaly"]
    assert "usd_currency_domestic_only_merchant" in out.loc[0, "anomaly_reason"]


def test_anomaly_does_not_flag_usd_international_merchant():
    df = pd.DataFrame([_txn("T1", "Amazon", 100, "USD")])
    out = detect_anomalies(df)
    assert not out.loc[0, "is_anomaly"]


def test_anomaly_does_not_flag_inr_domestic_merchant():
    df = pd.DataFrame([_txn("T1", "Swiggy", 100, "INR")])
    out = detect_anomalies(df)
    assert not out.loc[0, "is_anomaly"]


def test_anomaly_flags_statistical_outlier():
    df = pd.DataFrame([
        _txn("T1", "Merchant", 100, "INR"),
        _txn("T2", "Merchant", 110, "INR"),
        _txn("T3", "Merchant", 5000, "INR"),
    ])
    out = detect_anomalies(df)
    assert out.loc[2, "is_anomaly"]
    assert "amount_exceeds_3x_account_median" in out.loc[2, "anomaly_reason"]


def test_anomaly_does_not_flag_normal_amounts():
    df = pd.DataFrame([
        _txn("T1", "Merchant", 100, "INR"),
        _txn("T2", "Merchant", 110, "INR"),
        _txn("T3", "Merchant", 120, "INR"),
    ])
    out = detect_anomalies(df)
    assert not out["is_anomaly"].any()


def test_anomaly_flags_both_reasons_simultaneously():
    df = pd.DataFrame([
        _txn("T1", "Swiggy", 100, "INR"),
        _txn("T2", "Swiggy", 110, "INR"),
        _txn("T3", "Swiggy", 9000, "USD"),  # outlier + domestic USD
    ])
    out = detect_anomalies(df)
    assert out.loc[2, "is_anomaly"]
    reasons = out.loc[2, "anomaly_reason"]
    assert "amount_exceeds_3x_account_median" in reasons
    assert "usd_currency_domestic_only_merchant" in reasons


def test_anomaly_uses_per_account_median():
    # ACC1 has high median, so T3 at 5000 is NOT an outlier for ACC1
    # ACC2 has low median, so T4 at 5000 IS an outlier for ACC2
    df = pd.DataFrame([
        _txn("T1", "M", 4000, "INR", "ACC1"),
        _txn("T2", "M", 4500, "INR", "ACC1"),
        _txn("T3", "M", 5000, "INR", "ACC1"),
        _txn("T4", "M", 100,  "INR", "ACC2"),
        _txn("T5", "M", 110,  "INR", "ACC2"),
        _txn("T6", "M", 5000, "INR", "ACC2"),
    ])
    out = detect_anomalies(df)
    assert not out.loc[2, "is_anomaly"]   # 5000 is normal for ACC1
    assert out.loc[5, "is_anomaly"]        # 5000 is an outlier for ACC2


def test_anomaly_case_insensitive_merchant_check():
    df = pd.DataFrame([_txn("T1", "SWIGGY", 100, "USD")])
    out = detect_anomalies(df)
    assert out.loc[0, "is_anomaly"]


def test_anomaly_irctc_and_ola_flagged():
    rows = [
        _txn("T1", "IRCTC", 200, "USD"),
        _txn("T2", "Ola", 150, "USD"),
    ]
    df = pd.DataFrame(rows)
    out = detect_anomalies(df)
    assert out.loc[0, "is_anomaly"]
    assert out.loc[1, "is_anomaly"]
