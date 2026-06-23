import uuid
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict


class UploadResponse(BaseModel):
    job_id: uuid.UUID
    status: str


class JobListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    filename: str
    status: str
    row_count_raw: int
    row_count_clean: int
    created_at: datetime


class JobStatusResponse(BaseModel):
    job_id: uuid.UUID
    status: str
    row_count_raw: int
    row_count_clean: int
    created_at: datetime
    completed_at: Optional[datetime] = None
    error_message: Optional[str] = None
    summary: Optional[dict] = None


class TransactionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    txn_id: Optional[str] = None
    date: Optional[str] = None
    merchant: Optional[str] = None
    amount: Optional[float] = None
    currency: Optional[str] = None
    status: Optional[str] = None
    category: Optional[str] = None
    account_id: Optional[str] = None
    notes: Optional[str] = None
    is_anomaly: bool = False
    anomaly_reason: Optional[str] = None
    llm_category: Optional[str] = None
    llm_failed: bool = False


class JobResultsResponse(BaseModel):
    job_id: uuid.UUID
    transactions: list[TransactionOut]
    anomalies: list[TransactionOut]
    category_breakdown: dict
    summary: dict
