import os
import uuid
import shutil
import logging

import pandas as pd
from fastapi import APIRouter, UploadFile, File, HTTPException, Depends, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Job, Transaction
from app import schemas
from app.celery_app import celery_app
from app.config import settings

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/jobs", tags=["jobs"])

REQUIRED_COLUMNS = {"txn_id", "date", "merchant", "amount", "currency", "status", "category", "account_id", "notes"}


@router.post("/upload", response_model=schemas.UploadResponse, status_code=202)
def upload_csv(file: UploadFile = File(...), db: Session = Depends(get_db)):
    if not file.filename.lower().endswith(".csv"):
        raise HTTPException(400, "Only .csv files are accepted.")

    os.makedirs(settings.UPLOAD_DIR, exist_ok=True)
    job_id = uuid.uuid4()
    dest_path = os.path.join(settings.UPLOAD_DIR, f"{job_id}.csv")

    with open(dest_path, "wb") as f:
        shutil.copyfileobj(file.file, f)

    try:
        df = pd.read_csv(dest_path)
    except Exception:
        os.remove(dest_path)
        raise HTTPException(400, "Uploaded file is not a valid CSV.")

    missing_cols = REQUIRED_COLUMNS - {c.strip() for c in df.columns}
    if missing_cols:
        os.remove(dest_path)
        raise HTTPException(400, f"CSV is missing required columns: {sorted(missing_cols)}")

    job = Job(id=job_id, filename=file.filename, status="pending", row_count_raw=len(df))
    db.add(job)
    db.commit()

    # Queue immediately and return -- the API never blocks on processing.
    celery_app.send_task("process_job", args=[str(job_id), dest_path])

    return schemas.UploadResponse(job_id=job_id, status="pending")


@router.get("", response_model=list[schemas.JobListItem])
def list_jobs(status: str | None = Query(default=None), db: Session = Depends(get_db)):
    q = db.query(Job)
    if status:
        q = q.filter(Job.status == status)
    return q.order_by(Job.created_at.desc()).all()


@router.get("/{job_id}/status", response_model=schemas.JobStatusResponse)
def job_status(job_id: uuid.UUID, db: Session = Depends(get_db)):
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job:
        raise HTTPException(404, "Job not found.")

    summary = None
    if job.status == "completed" and job.summary:
        summary = {
            "total_spend_inr": job.summary.total_spend_inr,
            "total_spend_usd": job.summary.total_spend_usd,
            "anomaly_count": job.summary.anomaly_count,
            "risk_level": job.summary.risk_level,
        }

    return schemas.JobStatusResponse(
        job_id=job.id,
        status=job.status,
        row_count_raw=job.row_count_raw,
        row_count_clean=job.row_count_clean,
        created_at=job.created_at,
        completed_at=job.completed_at,
        error_message=job.error_message,
        summary=summary,
    )


@router.get("/{job_id}/results", response_model=schemas.JobResultsResponse)
def job_results(job_id: uuid.UUID, db: Session = Depends(get_db)):
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job:
        raise HTTPException(404, "Job not found.")
    if job.status != "completed":
        raise HTTPException(409, f"Job is not completed yet (current status: {job.status}).")

    transactions = db.query(Transaction).filter(Transaction.job_id == job_id).all()
    anomalies = [t for t in transactions if t.is_anomaly]

    return schemas.JobResultsResponse(
        job_id=job.id,
        transactions=transactions,
        anomalies=anomalies,
        category_breakdown=job.summary.category_breakdown if job.summary else {},
        summary={
            "total_spend_inr": job.summary.total_spend_inr if job.summary else 0,
            "total_spend_usd": job.summary.total_spend_usd if job.summary else 0,
            "top_merchants": job.summary.top_merchants if job.summary else [],
            "anomaly_count": job.summary.anomaly_count if job.summary else 0,
            "narrative": job.summary.narrative if job.summary else None,
            "risk_level": job.summary.risk_level if job.summary else None,
        },
    )
