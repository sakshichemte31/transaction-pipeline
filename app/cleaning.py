"""Stage (a) of the pipeline: normalise the dirty CSV.

Design decisions worth knowing for the video review:
  - Dates: only DD-MM-YYYY and YYYY/MM/DD are documented in the spec, so
    those are tried first (explicitly, not guessed) before falling back to
    a dayfirst-aware parse for anything unexpected.
  - Amounts: '$' and ',' are stripped; anything left that still can't be
    parsed as a float is treated as unusable and the row is dropped (a
    transaction with no parseable amount can't be summed or compared
    anyway). This is logged so the row counts are auditable.
  - txn_id: blank IDs are not dropped, they're assigned a deterministic
    GEN-#### placeholder so every row remains traceable through anomaly
    detection and LLM classification.
  - Duplicates: 'exact duplicate' is interpreted as same date/merchant/
    amount/currency/status/category/account_id -- txn_id is excluded from
    the dedup key because a blank txn_id shouldn't prevent two genuinely
    identical rows from being recognised as duplicates.
"""
import logging
from datetime import datetime

import pandas as pd

logger = logging.getLogger(__name__)

DATE_FORMATS = ["%d-%m-%Y", "%Y/%m/%d", "%Y-%m-%d", "%d/%m/%Y"]

DEDUP_COLUMNS = ["date", "merchant", "amount", "currency", "status", "category", "account_id"]


def normalize_date(value) -> str | None:
    if pd.isna(value):
        return None
    text = str(value).strip()
    if not text:
        return None
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    try:
        return pd.to_datetime(text, dayfirst=True, errors="raise").date().isoformat()
    except Exception:
        logger.warning("Could not parse date value: %r", text)
        return None


def normalize_amount(value) -> float | None:
    if pd.isna(value):
        return None
    text = str(value).replace("$", "").replace(",", "").strip()
    if not text:
        return None
    try:
        return round(float(text), 2)
    except ValueError:
        logger.warning("Could not parse amount value: %r", value)
        return None


def clean_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df.columns = [c.strip() for c in df.columns]

    def _clean_text_col(col: str) -> pd.Series:
        # fillna BEFORE astype(str): pandas' string-dtype handling of NaN
        # under astype(str) is not consistent across versions (2.x turns it
        # into the literal "nan", 3.x leaves it as NA) -- fillna("") first
        # sidesteps that entirely.
        return df[col].fillna("").astype(str).str.strip()

    df["date"] = df["date"].apply(normalize_date)
    df["amount"] = df["amount"].apply(normalize_amount)

    df["status"] = _clean_text_col("status").str.upper().replace({"": None})
    df["currency"] = _clean_text_col("currency").str.upper().replace({"": None})

    df["merchant"] = _clean_text_col("merchant").replace({"": None})
    df["account_id"] = _clean_text_col("account_id").replace({"": None})
    df["notes"] = _clean_text_col("notes")

    df["category"] = _clean_text_col("category").replace({"": "Uncategorised"})

    df["txn_id"] = _clean_text_col("txn_id")
    missing_mask = df["txn_id"] == ""
    n_missing = int(missing_mask.sum())
    if n_missing:
        df.loc[missing_mask, "txn_id"] = [f"GEN-{i + 1:04d}" for i in range(n_missing)]
        logger.info("Generated placeholder IDs for %s rows with a blank txn_id.", n_missing)

    before_amount_filter = len(df)
    df = df.dropna(subset=["amount"])
    dropped = before_amount_filter - len(df)
    if dropped:
        logger.warning("Dropped %s row(s) with an unparseable amount.", dropped)

    before_dedup = len(df)
    df = df.drop_duplicates(subset=DEDUP_COLUMNS, keep="first")
    logger.info("Removed %s exact duplicate row(s).", before_dedup - len(df))

    df = df.reset_index(drop=True)
    return df
