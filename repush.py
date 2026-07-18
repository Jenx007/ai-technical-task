"""
Re-deliver saved pipeline output to webhook.site without re-running the agent.

Use after a full run when Stage 3 failed (e.g. HTTP 429 rate limit) but
output/processed_records.json already contains processed records.

Usage:
  python repush.py
"""
import json
import logging
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from src.utils.logger import setup_logging
from src.deliver.push import push_batch

setup_logging("pipeline.log")
logger = logging.getLogger(__name__)


def main() -> None:
    path = Path("output/processed_records.json")
    if not path.exists():
        logger.error("No saved output at %s — run python main.py first", path)
        raise SystemExit(1)

    with path.open(encoding="utf-8") as f:
        data = json.load(f)

    records = data.get("processed_records", [])
    if not records:
        logger.error("No processed_records in %s", path)
        raise SystemExit(1)

    logger.info("=" * 60)
    logger.info("CMS RE-PUSH START (%d records)", len(records))
    logger.info("=" * 60)

    pushed, failed = push_batch(records)

    logger.info("=" * 60)
    logger.info("CMS RE-PUSH COMPLETE")
    logger.info("  Pushed : %d", pushed)
    logger.info("  Failed : %d", failed)
    logger.info("=" * 60)

    raise SystemExit(0 if failed == 0 else 1)


if __name__ == "__main__":
    main()
