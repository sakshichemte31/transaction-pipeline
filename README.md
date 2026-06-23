# AI-Powered Transaction Processing Pipeline

A backend service that accepts a dirty CSV of financial transactions, processes it
asynchronously through a Celery/Redis job queue, uses an LLM to classify uncategorised
transactions and flag anomalies, and exposes a structured report through a polling API.

## Stack

| Concern         | Choice                                                                                      |
|-----------------|---------------------------------------------------------------------------------------------|
| API             | FastAPI                                                                                     |
| Database        | PostgreSQL (SQLAlchemy ORM)                                                                 |
| Job Queue       | Celery + Redis                                                                              |
| LLM             | Gemini 1.5 Flash (free tier) — with a built-in rule-based fallback so the system runs with **zero API key required** |
| Containerisation| Docker + Docker Compose                                                                     |

---

## Quickstart

```bash
git clone <your-repo-url>
cd transaction-pipeline
docker compose up --build
```

That's it — one command brings up Postgres, Redis, the API, and the Celery worker.
No manual migration step, no manual key setup. The API is live at `http://localhost:8000`
(interactive docs at `http://localhost:8000/docs`).

### LLM setup (optional)

By default `GEMINI_API_KEY` in `.env` is empty, so classification and the narrative
summary run on a deterministic rule-based provider (`MockLLMProvider` in `app/llm.py`) —
no spend, no signup, fully reproducible results.

To switch on real Gemini 1.5 Flash calls:

1. Get a free key at <https://aistudio.google.com/app/apikey>
2. Paste it into `.env` as `GEMINI_API_KEY=your_key_here`
3. `docker compose up --build` (or `docker compose restart api worker`)

No code changes needed — `get_llm_provider()` picks the provider based on whether the key is set.

---

## API Reference

### `POST /jobs/upload`

Upload a CSV file and receive a `job_id` immediately. Processing happens in the background.

```bash
curl -X POST http://localhost:8000/jobs/upload \
  -F "file=@sample_data/transactions.csv"
```

**Response (202 Accepted):**
```json
{ "job_id": "b3f1c2d4-...", "status": "pending" }
```

---

### `GET /jobs/{job_id}/status`

Poll until `status` is `completed` (or `failed`). When completed, a `summary` field is included.

```bash
curl http://localhost:8000/jobs/b3f1c2d4-.../status
```

**Response:**
```json
{
  "job_id": "b3f1c2d4-...",
  "status": "completed",
  "row_count_raw": 95,
  "row_count_clean": 85,
  "created_at": "2026-06-19T10:00:00Z",
  "completed_at": "2026-06-19T10:00:04Z",
  "error_message": null,
  "summary": {
    "total_spend_inr": 1032918.22,
    "total_spend_usd": 35219.20,
    "anomaly_count": 10,
    "risk_level": "medium"
  }
}
```

---

### `GET /jobs/{job_id}/results`

Full structured output: cleaned transactions, flagged anomalies, per-category spend breakdown,
and the LLM narrative.

```bash
curl http://localhost:8000/jobs/b3f1c2d4-.../results
```

**Response:**
```json
{
  "job_id": "b3f1c2d4-...",
  "transactions": [ ... ],
  "anomalies": [ ... ],
  "category_breakdown": { "Food": 24500.00, "Travel": 18200.50 },
  "summary": {
    "total_spend_inr": 1032918.22,
    "total_spend_usd": 35219.20,
    "top_merchants": [["Swiggy", 45200.0], ["Amazon", 38100.0], ["IRCTC", 22300.0]],
    "anomaly_count": 10,
    "narrative": "Spending was concentrated at Swiggy and Amazon across the period...",
    "risk_level": "medium"
  }
}
```

---

### `GET /jobs`

List all jobs with status, filename, row counts, and timestamp. Supports `?status=` filter.

```bash
curl http://localhost:8000/jobs
curl "http://localhost:8000/jobs?status=completed"
curl "http://localhost:8000/jobs?status=failed"
```

---

### `GET /health`

Health check.

```bash
curl http://localhost:8000/health
# {"status": "ok"}
```

---

## The Processing Pipeline

`app/tasks.py → process_job` executes these steps in order when a job is dequeued:

### ① Data Cleaning (`app/cleaning.py`)
- Normalise date formats to ISO 8601 (`DD-MM-YYYY` and `YYYY/MM/DD` both handled)
- Strip `$` and commas from amounts; drop rows where amount is unparseable
- Uppercase `status` and `currency` values
- Fill missing `category` with `'Uncategorised'`
- Generate `GEN-####` placeholder IDs for blank `txn_id` fields
- Remove exact duplicate rows (dedup key excludes `txn_id` — see design decisions below)

### ② Anomaly Detection (`app/anomaly.py`)
- Flag `amount > 3× account's median amount` as a statistical outlier (median is used, not mean, so it isn't skewed by the very outliers it's detecting)
- Flag `currency == USD` on domestic-only merchants (Swiggy, Ola, IRCTC, Zomato, etc.)
- Reasons stored in `anomaly_reason` field so the API response is self-explanatory

### ③ LLM Classification (`app/llm.py`, batched)
- Only rows still `Uncategorised` after cleaning are sent to the LLM
- Batched at `LLM_BATCH_SIZE` (default 20) — never one call per row
- Categories: Food, Shopping, Travel, Transport, Utilities, Cash Withdrawal, Entertainment, Other

### ④ LLM Narrative Summary
- Single LLM call producing: total spend by currency, top 3 merchants, anomaly count, 2–3 sentence narrative, and `risk_level` (low / medium / high)
- Stored as structured data in `job_summaries`

### ⑤ Retry & Resilience
- Each LLM call retries up to `LLM_MAX_RETRIES` (default 3) with exponential backoff (2 s → 4 s → 8 s)
- If a classification batch exhausts retries, those rows are marked `llm_failed=True` and the job **keeps going** — it does not fail outright
- If the narrative call fails, a stats-only fallback summary is used and the job still completes
- Uploaded CSV files are cleaned up from disk after processing

---

## Design Decisions

**Spend = SUCCESS transactions only.** A `FAILED` transaction didn't move money, so it's excluded from `total_spend_*` and category breakdown — but it's still present in the cleaned list and eligible for anomaly detection.

**Duplicate definition.** "Exact duplicate" means same `date/merchant/amount/currency/status/category/account_id`. `txn_id` is excluded from the dedup key — a blank ID shouldn't prevent two genuinely identical rows from being recognised as duplicates.

**Unparseable amounts are dropped, not zeroed.** A row with no usable amount can't be summed or compared to a median. Keeping it as `0` would silently corrupt the median-based anomaly check.

**Median, not mean** for the outlier threshold — robust to the very outliers it's trying to catch.

**Provider abstraction.** `MockLLMProvider` gives deterministic, reproducible results with no external dependency. `GeminiLLMProvider` is selected automatically when `GEMINI_API_KEY` is set.

---

## Data Model

```
Job            id (uuid PK), filename, status, row_count_raw, row_count_clean,
               created_at, completed_at, error_message

Transaction    id (int PK), job_id (FK → jobs.id),
               txn_id, date, merchant, amount, currency, status,
               category, account_id, notes,
               is_anomaly, anomaly_reason,
               llm_category, llm_raw_response, llm_failed

JobSummary     id (int PK), job_id (FK → jobs.id, unique),
               total_spend_inr, total_spend_usd,
               top_merchants (JSON), category_breakdown (JSON),
               anomaly_count, narrative, risk_level
```

Tables are created automatically on startup via `init_db()` with retry backoff — no separate migration step needed.

---

## Project Layout

```
app/
  main.py          FastAPI app + startup hook
  config.py        pydantic-settings (env-driven config)
  database.py      SQLAlchemy engine/session + init_db()
  models.py        Job, Transaction, JobSummary ORM models
  schemas.py       Pydantic response models
  cleaning.py      Stage ① — data normalisation
  anomaly.py       Stage ② — statistical + rule-based anomaly detection
  llm.py           Stages ③/④ — provider abstraction + retry logic
  celery_app.py    Celery instance + worker init hook
  tasks.py         process_job task — orchestrates stages ①–⑤
  routers/
    jobs.py        All 4 API endpoints

tests/
  test_cleaning.py  pytest unit tests for cleaning + anomaly logic (no DB/Redis needed)

sample_data/
  transactions.csv  The provided ~90-row dirty CSV for quick local testing

architecture.svg    System architecture diagram
docker-compose.yml  One-command full-stack startup
Dockerfile
requirements.txt
.env.example
```

---

## Running Tests

Tests run without Docker — no Postgres or Redis needed:

```bash
pip install -r requirements.txt
pytest tests/ -v
```

Expected output: **20 tests passing**.

---

## Bottlenecks & Scale (100× traffic)

### Where it breaks first

| Bottleneck | Detail |
|---|---|
| **DB connection pool** | `pool_size=10, max_overflow=20` — exhausted under concurrent uploads at scale |
| **Shared upload volume** | `uploads_data` is a local Docker volume; not durable across node failures, doesn't span hosts |
| **Single worker, `concurrency=2`** | CSV parsing + sequential LLM batch calls block a worker slot for the full pipeline duration |
| **No idempotency key on `process_job`** | Worker crash mid-task redelivers the message and can double-insert transactions |
| **Synchronous LLM calls inside the task** | No intra-job concurrency; a slow provider serialises the entire batch loop |

### Re-architecting for production

- **S3/GCS for uploads** — durable, multi-node, no shared volume
- **Celery chain/chord** — split the monolithic task into `clean → anomaly → classify → narrative` as separate tasks; classification gets its own worker pool with higher concurrency using `asyncio`/`httpx` for parallel batch calls
- **Idempotency keys** — `(job_id, stage)` uniqueness check before writing, so retries are safe
- **Read replicas** for Postgres once `/status` polling traffic dominates reads
- **Autoscale workers on queue depth** — KEDA / Cloud Run rather than a fixed `concurrency=2`
- **Trade-off:** all of this adds operational surface area (more queues, IAM, monitoring) in exchange for horizontal scalability — not justified at current single-tenant, ~90-row scale, but necessary well before 100×

---

## Architecture Diagram

See `architecture.svg` in the repo root. High-level flow:

```
Client
  │  POST /jobs/upload (multipart CSV)
  ▼
FastAPI ──── INSERT Job (status=pending) ────► PostgreSQL
  │                                                ▲
  │  ENQUEUE task (job_id, filepath)               │  bulk insert Transactions
  ▼                                                │  upsert JobSummary
Redis (Broker DB0) ─── DEQUEUE ──────────► Celery Worker
                                              ① Clean CSV
                                              ② Detect anomalies
                                              ③ LLM classify (batched, retry 3×)
                                              ④ LLM narrative (single call)
                                              ⑤ Persist + mark completed
                                                    │
                                                    └── Gemini 1.5 Flash (optional)
                                                        MockLLMProvider (default)

Client polls ◄─── GET /jobs/{id}/status  ◄─── FastAPI reads PostgreSQL
             ◄─── GET /jobs/{id}/results
```

---

## 3-Minute Video Script

**0:00 – 1:00 — System design & data flow**

Walk through `architecture.svg`:
- Client POSTs CSV → FastAPI validates columns, creates Job row in Postgres (`status=pending`), enqueues to Redis, returns `job_id` **immediately** (non-blocking 202)
- Celery worker picks up the task: runs clean → anomaly → LLM classify (batched) → LLM narrative
- Worker bulk-inserts Transaction rows, upserts JobSummary, flips `status=completed`
- Client polls `/jobs/{id}/status` until completed, then hits `/jobs/{id}/results`

Key choices: FastAPI for async HTTP, Celery+Redis for background work decoupled from the API lifecycle, Postgres for durable structured output, provider abstraction in `llm.py` so mock/Gemini swap with zero code changes.

**1:00 – 3:00 — Bottlenecks & scale**

Where it breaks at 100×: DB connection pool, single local upload volume, `concurrency=2` worker blocking end-to-end on slow LLM calls, no idempotency key.

Re-architecture: uploads → S3, monolithic task → Celery chain/chord (classify gets its own async worker pool), idempotency keys, read replicas, autoscale on queue depth. Trade-off: significant ops surface area in exchange for horizontal scalability — not worth it at current scale.
