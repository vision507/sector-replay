from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("SECTOR_REPLAY_DATA_DIR", APP_DIR / "data"))
CACHE_DIR = DATA_DIR / "cache"
DEMO_DIR = DATA_DIR / "demo"

# Only bars on/after this date are kept / downloaded. Default = last ~1 year.
KEEP_SINCE = os.environ.get("SECTOR_REPLAY_KEEP_SINCE") or (date.today() - timedelta(days=365)).isoformat()

REQUEST_SLEEP = float(os.environ.get("SECTOR_REPLAY_SLEEP", "0.4"))
MAX_RETRIES = int(os.environ.get("SECTOR_REPLAY_RETRIES", "4"))
REQUEST_TIMEOUT = float(os.environ.get("SECTOR_REPLAY_TIMEOUT", "60"))
DOWNLOAD_WORKERS = int(os.environ.get("SECTOR_REPLAY_WORKERS", "3"))
# Legacy Shenwan gap-fill window (unused when only 同花顺 datasets are active).
GAPFILL_DAYS = int(os.environ.get("SECTOR_REPLAY_GAPFILL_DAYS", "400"))

TUSHARE_TOKEN = os.environ.get("TUSHARE_TOKEN", "").strip()


@dataclass(frozen=True)
class Dataset:
    key: str
    label: str
    provider: str  # "sw" | "em" | "ths" | "ocr"
    level: int | None = None
    ths_kind: str | None = None  # "industry" | "concept"


DATASETS: dict[str, Dataset] = {
    "ths_industry": Dataset("ths_industry", "同花顺一级行业", "ths", ths_kind="industry"),
    "ths_concept": Dataset("ths_concept", "同花顺概念", "ths", ths_kind="concept"),
}

BAR_COLUMNS = ["code", "name", "date", "open", "high", "low", "close", "volume", "amount"]


def ensure_dirs() -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    DEMO_DIR.mkdir(parents=True, exist_ok=True)
