"""
Stage 3 — Deliver processed records to the mock CMS (webhook.site).

Sends a structured JSON payload for each record.
Retries on timeout, 5xx, and 429 rate-limit responses.
"""
import logging
import os
import time
from datetime import datetime, timezone

import requests

logger = logging.getLogger(__name__)

SCHEMA_VERSION    = "1.0"
MAX_RETRIES       = 3
RETRY_DELAY       = 4    # seconds — server errors / timeouts
RATE_LIMIT_DELAY  = 10   # seconds — webhook.site 429 backoff
BATCH_DELAY       = float(os.getenv("CMS_PUSH_DELAY", "1.5"))


def _webhook_url() -> str:
    url = os.getenv("WEBHOOK_URL", "").strip()
    if not url:
        raise EnvironmentError("WEBHOOK_URL not set in environment")
    return url


def _build_payload(processed: dict) -> dict:
    """
    Convert the agent output into a clean, schema-versioned CMS payload.
    Downstream consumers should rely only on these top-level keys.
    """
    return {
        "schema_version": SCHEMA_VERSION,
        "delivered_at": datetime.now(tz=timezone.utc).isoformat(),
        "record_id":      processed["record_id"],
        "source":         processed["source"],
        "name":           processed["name"],
        "contact":        processed["contact_info"],
        "ai_output": {
            "classification": processed["classification"].get("category"),
            "confidence":     processed["classification"].get("confidence"),
            "action":         processed["action"].get("action"),
            "channel":        processed["action"].get("channel"),
            "urgency":        processed["action"].get("urgency"),
            "message":        processed["generated_message"],
        },
        "agent_reasoning": processed["agent_reasoning"],
    }


def _retry_wait(resp: requests.Response, default: int) -> int:
    """Use Retry-After header when present; otherwise fall back to default."""
    raw = resp.headers.get("Retry-After", "").strip()
    if raw.isdigit():
        return max(int(raw), 1)
    return default


def push_to_cms(processed: dict) -> bool:
    """
    Push one processed record to webhook.site.
    Returns True on success, False on failure (never raises).
    """
    try:
        url     = _webhook_url()
        payload = _build_payload(processed)
    except Exception as exc:
        logger.error("Cannot build CMS payload for %s: %s", processed.get("record_id"), exc)
        return False

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            resp = requests.post(
                url,
                json=payload,
                timeout=12,
                headers={"Content-Type": "application/json", "X-Schema-Version": SCHEMA_VERSION},
            )
            if resp.status_code == 200:
                logger.info("  CMS push OK: %s", processed["record_id"][:8])
                return True
            if resp.status_code == 429 and attempt < MAX_RETRIES:
                wait = _retry_wait(resp, RATE_LIMIT_DELAY)
                logger.warning(
                    "  CMS rate limited (429) — waiting %ds before retry %d/%d",
                    wait, attempt + 1, MAX_RETRIES,
                )
                time.sleep(wait)
                continue
            if resp.status_code >= 500 and attempt < MAX_RETRIES:
                logger.warning(
                    "  CMS server error %d — retrying %d/%d",
                    resp.status_code, attempt + 1, MAX_RETRIES,
                )
                time.sleep(RETRY_DELAY)
                continue

            logger.error(
                "  CMS push failed: HTTP %d for %s",
                resp.status_code, processed["record_id"][:8],
            )
            return False

        except requests.exceptions.Timeout:
            if attempt < MAX_RETRIES:
                logger.warning("  CMS push timeout — retrying %d/%d", attempt + 1, MAX_RETRIES)
                time.sleep(RETRY_DELAY)
            else:
                logger.error("  CMS push timed out after %d attempts for %s",
                             MAX_RETRIES, processed["record_id"][:8])
                return False
        except Exception as exc:
            logger.error("  CMS push error for %s: %s", processed["record_id"][:8], exc)
            return False

    return False


def push_batch(processed_records: list[dict]) -> tuple[int, int]:
    """Push a list of records. Returns (success_count, failure_count)."""
    success = failure = 0
    total = len(processed_records)
    for index, record in enumerate(processed_records):
        if push_to_cms(record):
            success += 1
        else:
            failure += 1
        if index < total - 1:
            time.sleep(BATCH_DELAY)
    return success, failure
