"""Stage (b) of the pipeline: anomaly detection.

Two independent rules, applied per row, with the matched reason(s) recorded
so the API response can explain *why* something was flagged rather than
just a boolean:

  1. Statistical outlier: amount > median_multiplier x that account's
     median transaction amount. Median (not mean) is used deliberately --
     it isn't dragged around by the very outliers we're trying to detect.
  2. Currency/merchant mismatch: currency == USD but the merchant is a
     brand that only operates domestically (e.g. Swiggy, Ola, IRCTC),
     which is a strong signal of a data/currency entry error or fraud.
"""
import pandas as pd

# Brands explicitly named in the spec (Swiggy, Ola, IRCTC) plus a couple of
# other India-only services present in the sample data. Easy to extend.
DOMESTIC_ONLY_MERCHANTS = {
    "swiggy",
    "ola",
    "irctc",
    "zomato",
    "jio recharge",
    "hdfc atm",
}


def detect_anomalies(df: pd.DataFrame, median_multiplier: float = 3.0) -> pd.DataFrame:
    df = df.copy()

    medians = df.groupby("account_id")["amount"].median()

    reasons_col = []
    for _, row in df.iterrows():
        row_reasons = []

        median = medians.get(row["account_id"])
        if pd.notna(median) and median > 0 and row["amount"] > median_multiplier * median:
            row_reasons.append("amount_exceeds_3x_account_median")

        merchant = (row["merchant"] or "").strip().lower()
        if row["currency"] == "USD" and merchant in DOMESTIC_ONLY_MERCHANTS:
            row_reasons.append("usd_currency_domestic_only_merchant")

        reasons_col.append(",".join(row_reasons) if row_reasons else None)

    df["anomaly_reason"] = reasons_col
    df["is_anomaly"] = df["anomaly_reason"].notna()
    return df
