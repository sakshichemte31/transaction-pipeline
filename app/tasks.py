import logging
import os
from datetime import datetime, timezone

import pandas as pd

from app.celery_app import celery_app
from app.database import SessionLocal
from app.models import Job, Transaction, JobSummary
from app.cleaning import clean_dataframe
from app.anomaly import detect_anomalies
from app.llm import get_llm_provider, CATEGORIES
from app.config import settings

logger = logging.getLogger(__name__)

VALID_CATEGORIES = set(CATEGORIES)


@celery_app.task(bind=True, name="process_job")
def process_job(self, job_id: str, filepath: str):
    db = SessionLocal()
    try:
        job = db.query(Job).filter(Job.id == job_id).first()
        if not job:
            logger.error("Job %s not found in DB, aborting task.", job_id)
            return

        job.status = "processing"
        db.commit()

        # --- a) clean ---
        df = pd.read_csv(filepath)
        df = clean_dataframe(df)

        # --- b) anomalies ---
        df = detect_anomalies(df, settings.ANOMALY_MEDIAN_MULTIPLIER)

        df["llm_category"] = None
        df["llm_raw_response"] = None
        df["llm_failed"] = False

        provider = get_llm_provider()

        # --- c) LLM classification, batched, only for rows still 'Uncategorised' ---
        needs_llm = df[df["category"] == "Uncategorised"]
        if not needs_llm.empty:
            batch_size = settings.LLM_BATCH_SIZE
            keys = needs_llm["txn_id"].tolist()
            for start in range(0, len(keys), batch_size):
                batch_keys = keys[start:start + batch_size]
                batch_df = needs_llm[needs_llm["txn_id"].isin(batch_keys)]
                rows = [
                    {"row_key": r["txn_id"], "merchant": r["merchant"], "amount": r["amount"], "notes": r["notes"]}
                    for _, r in batch_df.iterrows()
                ]
                try:
                    mapping, raw = provider.classify_batch(rows)
                    returned_keys = set(mapping.keys())
                    for txn_id, category in mapping.items():
                        category = category if category in VALID_CATEGORIES else "Other"
                        mask = df["txn_id"] == txn_id
                        df.loc[mask, "llm_category"] = category
                        df.loc[mask, "category"] = category
                        df.loc[mask, "llm_raw_response"] = raw[:2000]
                    # any row the LLM didn't return a key for still gets a category
                    for missing_key in set(batch_keys) - returned_keys:
                        mask = df["txn_id"] == missing_key
                        df.loc[mask, "category"] = "Other"
                        df.loc[mask, "llm_category"] = "Other"
                except Exception as e:  # noqa: BLE001
                    logger.error("LLM classification batch failed after retries: %s", e)
                    df.loc[df["txn_id"].isin(batch_keys), "llm_failed"] = True

        # --- persist cleaned + classified transactions ---
        for _, r in df.iterrows():
            db.add(Transaction(
                job_id=job.id,
                txn_id=r.get("txn_id"),
                date=r.get("date"),
                merchant=r.get("merchant"),
                amount=r.get("amount"),
                currency=r.get("currency"),
                status=r.get("status"),
                category=r.get("category"),
                account_id=r.get("account_id"),
                notes=r.get("notes"),
                is_anomaly=bool(r.get("is_anomaly")),
                anomaly_reason=r.get("anomaly_reason"),
                llm_category=r.get("llm_category"),
                llm_raw_response=r.get("llm_raw_response"),
                llm_failed=bool(r.get("llm_failed")),
            ))

        # --- aggregate stats (spend = SUCCESS transactions only) ---
        success_df = df[df["status"] == "SUCCESS"]
        total_inr = float(success_df.loc[success_df["currency"] == "INR", "amount"].sum())
        total_usd = float(success_df.loc[success_df["currency"] == "USD", "amount"].sum())

        top_merchants_series = (
            success_df.groupby("merchant")["amount"].sum().sort_values(ascending=False).head(3)
        )
        top_merchants_list = [[m, round(v, 2)] for m, v in top_merchants_series.items()]

        anomaly_count = int(df["is_anomaly"].sum())

        category_breakdown = success_df.groupby("category")["amount"].sum().round(2).to_dict()

        stats = {
            "txn_count": len(df),
            "total_inr": total_inr,
            "total_usd": total_usd,
            "top_merchants": top_merchants_list,
            "anomaly_count": anomaly_count,
        }

        # --- d) single LLM call for narrative summary ---
        narrative_failed = False
        try:
            narrative_data = provider.generate_summary(stats)
        except Exception as e:  # noqa: BLE001
            logger.error("LLM narrative generation failed after retries: %s", e)
            narrative_failed = True
            narrative_data = {
                "top_merchants": top_merchants_list,
                "narrative": "Narrative generation failed after multiple retries; see statistics for details.",
                "risk_level": "medium" if anomaly_count > 0 else "low",
            }

        summary = JobSummary(
            job_id=job.id,
            total_spend_inr=total_inr,
            total_spend_usd=total_usd,
            top_merchants=narrative_data.get("top_merchants", top_merchants_list),
            anomaly_count=anomaly_count,
            narrative=narrative_data.get("narrative"),
            risk_level=narrative_data.get("risk_level"),
            category_breakdown=category_breakdown,
        )
        db.add(summary)

        job.row_count_clean = len(df)
        job.status = "completed"
        job.completed_at = datetime.now(timezone.utc)
        if narrative_failed:
            job.error_message = "narrative_llm_failed: used fallback summary"
        db.commit()
        logger.info("Job %s completed: %s clean rows, %s anomalies.", job_id, len(df), anomaly_count)

    except Exception as e:  # noqa: BLE001
        logger.exception("Job %s failed: %s", job_id, e)
        db.rollback()
        job = db.query(Job).filter(Job.id == job_id).first()
        if job:
            job.status = "failed"
            job.error_message = str(e)[:1000]
            db.commit()
    finally:
        # Clean up the uploaded CSV after processing to avoid unbounded disk growth
        try:
            if os.path.exists(filepath):
                os.remove(filepath)
                logger.info("Cleaned up upload file: %s", filepath)
        except OSError as e:
            logger.warning("Could not remove upload file %s: %s", filepath, e)
        db.close()
