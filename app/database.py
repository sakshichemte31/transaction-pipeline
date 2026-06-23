import time
import logging

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

from app.config import settings

logger = logging.getLogger(__name__)

# pool_pre_ping avoids handing out dead connections after Postgres restarts;
# pool_size/max_overflow are deliberately modest defaults -- see README
# "Bottlenecks & Scale" section for how this would change under load.
engine = create_engine(
    settings.DATABASE_URL,
    pool_pre_ping=True,
    pool_size=10,
    max_overflow=20,
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db(retries: int = 15, delay: int = 2) -> None:
    """Create tables, retrying while Postgres finishes starting up.

    Both the API and the worker call this on boot. create_all is idempotent,
    so it's safe to call from both processes without coordination.
    """
    from app import models  # noqa: F401  (ensures models are registered on Base)

    last_err = None
    for attempt in range(1, retries + 1):
        try:
            Base.metadata.create_all(bind=engine)
            logger.info("Database tables ready.")
            return
        except Exception as e:  # noqa: BLE001
            last_err = e
            logger.warning("DB not ready (attempt %s/%s): %s", attempt, retries, e)
            time.sleep(delay)
    raise RuntimeError(f"Could not connect to the database after {retries} retries") from last_err
