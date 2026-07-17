"""
AI Agent Pipeline — main entry point.

Runs all three stages:
  1. Ingest  — CSV leads + FHIR patients → unified schema
  2. Agent   — classify, decide, generate message per record
  3. Deliver — push structured payloads to webhook.site (mock CMS)

Usage:
  python main.py
"""
import json
import logging
import os
import uuid
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()  # load .env before any module reads os.getenv()

from src.utils.logger import setup_logging
from src.ingest.leads_ingest import ingest_leads
from src.ingest.fhir_ingest import ingest_fhir_patients
from src.agent.agent import build_client, run_agent
from src.deliver.push import push_batch
from src.utils.schema import ContactInfo, UnifiedRecord
from src.utils.submission import write_submission_sample

setup_logging("pipeline.log")
logger = logging.getLogger(__name__)

Path("output").mkdir(exist_ok=True)


# ──────────────────────────────────────────────
# Deliberate bad-record injection
# Required by the assignment to demonstrate error handling.
# This simulates a corrupted/incomplete record arriving from an upstream system.
# ──────────────────────────────────────────────
def _bad_record() -> UnifiedRecord:
    return UnifiedRecord(
        id             = "BAD-RECORD-001",
        source         = "unknown_source",   # invalid source
        name           = "",                 # empty name
        contact_info   = ContactInfo(),      # no contact at all
        context        = None,               # None will break prompt formatting
        priority_signal= "invalid",          # not in allowed set
        raw_payload    = {},
    )


def run_pipeline() -> None:
    logger.info("=" * 60)
    logger.info("PIPELINE START")
    logger.info("=" * 60)

    # ── Stage 1: Ingest ──────────────────────────────────────────
    logger.info("--- Stage 1: Ingest ---")

    leads = ingest_leads("data/mock_leads.csv")
    logger.info("Leads loaded: %d", len(leads))

    patients = ingest_fhir_patients(
        count=int(os.getenv("FHIR_PATIENT_COUNT", "20")),
        enrich_clinical=True,
    )
    logger.info("FHIR patients loaded: %d", len(patients))

    all_records: list[UnifiedRecord] = leads + patients

    # Inject deliberate bad record at a mid-point to prove error handling
    all_records.insert(len(leads), _bad_record())
    logger.info("Injected 1 intentionally bad record for error-handling demonstration")
    logger.info("Total records to process: %d", len(all_records))

    limit = os.getenv("PIPELINE_LIMIT", "").strip()
    if limit.isdigit() and int(limit) > 0:
        cap = int(limit)
        all_records = all_records[:cap]
        logger.info("PIPELINE_LIMIT=%d — processing first %d records only (demo mode)", cap, cap)

    # ── Stage 2: Agent ───────────────────────────────────────────
    logger.info("--- Stage 2: Agent ---")

    try:
        groq_client = build_client()
    except EnvironmentError as exc:
        logger.critical("Cannot start agent: %s", exc)
        raise SystemExit(1) from exc

    processed: list[dict] = []
    errors:    list[dict] = []

    for i, record in enumerate(all_records, start=1):
        label = f"[{i}/{len(all_records)}]"

        # Validate before sending to LLM
        validation_errors = record.validate()
        if validation_errors:
            logger.warning("%s Record %s failed validation: %s - skipping agent",
                           label, record.id, validation_errors)
            errors.append({
                "record_id": record.id,
                "source":    record.source,
                "name":      record.name,
                "error":     f"Validation failed: {validation_errors}",
            })
            continue

        try:
            result = run_agent(record, groq_client)
            processed.append(result)
        except Exception as exc:
            logger.error("%s Agent failed for %s (%s): %s",
                         label, record.id[:8], record.name, exc)
            errors.append({
                "record_id": record.id,
                "source":    record.source,
                "name":      record.name,
                "error":     str(exc),
            })

    logger.info("Agent complete: %d processed | %d errors", len(processed), len(errors))

    # ── Stage 3: Deliver ─────────────────────────────────────────
    logger.info("--- Stage 3: Deliver ---")

    webhook_set = bool(os.getenv("WEBHOOK_URL", "").strip())
    if not webhook_set:
        logger.warning("WEBHOOK_URL not set - skipping CMS push. "
                       "Add it to .env and rerun to see live delivery.")
        pushed = failed = 0
    else:
        pushed, failed = push_batch(processed)
        logger.info("CMS push: %d succeeded | %d failed", pushed, failed)

    # ── Save output ──────────────────────────────────────────────
    output = {
        "summary": {
            "total_ingested": len(all_records),
            "agent_processed": len(processed),
            "agent_errors": len(errors),
            "cms_pushed": pushed if webhook_set else "skipped (no WEBHOOK_URL)",
            "cms_failed": failed if webhook_set else "skipped (no WEBHOOK_URL)",
        },
        "processed_records": processed,
        "errors": errors,
    }

    out_path = "output/processed_records.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)
    logger.info("Output saved to %s", out_path)
    write_submission_sample(output)

    # ── Final summary ────────────────────────────────────────────
    logger.info("=" * 60)
    logger.info("PIPELINE COMPLETE")
    logger.info("  Ingested  : %d records (%d leads + %d patients + 1 bad)",
                len(all_records), len(leads), len(patients))
    logger.info("  Processed : %d", len(processed))
    logger.info("  Errors    : %d (see output/processed_records.json -> errors)", len(errors))
    if webhook_set:
        logger.info("  CMS push  : %d OK / %d failed", pushed, failed)
    else:
        logger.info("  CMS push  : skipped - set WEBHOOK_URL in .env")
    logger.info("  Log file  : pipeline.log")
    logger.info("=" * 60)


if __name__ == "__main__":
    run_pipeline()
