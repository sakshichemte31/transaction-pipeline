import logging

from fastapi import FastAPI

from app.database import init_db
from app.routers import jobs

logging.basicConfig(level=logging.INFO)

app = FastAPI(
    title="AI-Powered Transaction Processing Pipeline",
    description=(
        "Upload a dirty transactions CSV, process it asynchronously through a "
        "Celery/Redis job queue (clean -> detect anomalies -> LLM-classify -> "
        "LLM narrative), and poll for the structured results."
    ),
    version="1.0.0",
)


@app.on_event("startup")
def on_startup():
    init_db()
    import sys
    sys.stdout.write("\n" + "=" * 52 + "\n")
    sys.stdout.write("  🚀  API is ready!\n")
    sys.stdout.write("  📋  Docs / UI : http://localhost:8000/docs\n")
    sys.stdout.write("  ❤️   Health   : http://localhost:8000/health\n")
    sys.stdout.write("=" * 52 + "\n\n")
    sys.stdout.flush()


@app.get("/health", tags=["meta"])
def health():
    return {"status": "ok"}


app.include_router(jobs.router)
