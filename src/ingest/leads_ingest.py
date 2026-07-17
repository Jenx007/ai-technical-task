"""
Stage 1A — Ingest LinkedIn-style leads from mock_leads.csv.

Reads the provided CSV, maps each row into UnifiedRecord, and
applies a rule-based priority signal based on job title keywords.
"""
import csv
import logging
import uuid
from pathlib import Path

from src.utils.schema import ContactInfo, UnifiedRecord

logger = logging.getLogger(__name__)

# Keyword tiers for priority classification
_HIGH_TITLES = {"ceo", "cto", "coo", "cfo", "founder", "co-founder", "president",
                "vp", "vice president", "director", "head", "owner", "partner", "principal"}
_MEDIUM_TITLES = {"manager", "lead", "senior", "sr.", "supervisor", "superintendent",
                  "team lead", "specialist", "consultant", "associate director"}


def classify_lead_priority(row: dict) -> str:
    title = (
        row.get("job_title")
        or row.get("Title")
        or row.get("title")
        or ""
    ).lower()
    if any(kw in title for kw in _HIGH_TITLES):
        return "high"
    if any(kw in title for kw in _MEDIUM_TITLES):
        return "medium"
    return "low"


def ingest_leads(filepath: str) -> list[UnifiedRecord]:
    path = Path(filepath)
    if not path.exists():
        logger.error("CSV file not found: %s", filepath)
        return []

    records: list[UnifiedRecord] = []
    skipped = 0

    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for i, row in enumerate(reader):
            try:
                # Assignment CSV (lead_id, full_name, job_title, ...) + common export variants
                first = row.get("First Name", row.get("first_name", row.get("FirstName", ""))).strip()
                last  = row.get("Last Name",  row.get("last_name",  row.get("LastName",  ""))).strip()
                name  = row.get("full_name", "").strip() or f"{first} {last}".strip() or f"Lead-{i+1}"

                contact = ContactInfo(
                    email    = row.get("Email", row.get("email", "")).strip(),
                    phone    = row.get("Phone", row.get("phone", "")).strip(),
                    linkedin = row.get("LinkedIn URL", row.get("linkedin", "")).strip(),
                )

                title    = (row.get("job_title") or row.get("Title") or row.get("title") or "").strip()
                company  = (row.get("company") or row.get("Company") or "").strip()
                industry = row.get("industry", "").strip()
                location = row.get("location", "").strip()
                headline = row.get("linkedin_headline", "").strip()
                activity = row.get("recent_activity", "").strip()
                note     = row.get("connection_note", "").strip()

                parts = []
                if title or company:
                    parts.append(f"{title} at {company}".strip(" at "))
                if industry:
                    parts.append(f"Industry: {industry}")
                if location:
                    parts.append(f"Location: {location}")
                if headline:
                    parts.append(f"Headline: {headline}")
                if activity:
                    parts.append(f"Recent activity: {activity}")
                if note:
                    parts.append(f"Connection context: {note}")
                context = " | ".join(parts) if parts else "No context"

                record_id = row.get("lead_id", "").strip() or str(uuid.uuid4())

                record = UnifiedRecord(
                    id             = record_id,
                    source         = "linkedin_lead",
                    name           = name,
                    contact_info   = contact,
                    context        = context,
                    priority_signal= classify_lead_priority(row),
                    raw_payload    = dict(row),
                )

                errors = record.validate()
                if errors:
                    logger.warning("Lead row %d skipped — %s | row=%s", i + 1, errors, row)
                    skipped += 1
                    continue

                records.append(record)

            except Exception as exc:
                logger.error("Lead row %d failed unexpectedly: %s", i + 1, exc)
                skipped += 1

    logger.info("Leads ingest complete: %d loaded, %d skipped", len(records), skipped)
    return records
