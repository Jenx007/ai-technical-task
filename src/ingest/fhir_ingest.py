"""
Stage 1B — Ingest synthetic Patient resources from the SMART Health IT FHIR R4 sandbox.

Endpoint: https://r4.smarthealthit.org/Patient?_count=N
No authentication required — public sandbox with synthetic data only.

Handles:
  - Timeout with one automatic retry
  - Malformed / incomplete FHIR entries (skipped with warning)
  - Age-based priority signal
  - Enrichment: Condition + Appointment resources per patient (best-effort)
"""
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Optional

import requests

from src.utils.schema import ContactInfo, UnifiedRecord

logger = logging.getLogger(__name__)

FHIR_BASE = "https://r4.smarthealthit.org"
DEFAULT_TIMEOUT = 15


def _get(url: str, params: dict | None = None, attempt: int = 1) -> dict | None:
    """GET with one automatic retry on timeout or server error."""
    try:
        resp = requests.get(url, params=params, timeout=DEFAULT_TIMEOUT)
        resp.raise_for_status()
        return resp.json()
    except requests.exceptions.Timeout:
        if attempt == 1:
            logger.warning("FHIR request timed out (%s) — retrying in 5 s...", url)
            time.sleep(5)
            return _get(url, params, attempt=2)
        logger.error("FHIR request timed out twice — giving up: %s", url)
        return None
    except requests.exceptions.HTTPError as exc:
        logger.error("FHIR HTTP error %s: %s", exc.response.status_code, url)
        return None
    except Exception as exc:
        logger.error("FHIR request failed (%s): %s", url, exc)
        return None


def _extract_name(patient: dict) -> str:
    names = patient.get("name", [])
    if not names:
        return ""
    n = names[0]
    given = " ".join(n.get("given", []))
    family = n.get("family", "")
    return f"{given} {family}".strip()


def _extract_contact(patient: dict) -> ContactInfo:
    telecoms = patient.get("telecom", [])
    phone = next((t.get("value", "") for t in telecoms if t.get("system") == "phone"), "")
    email = next((t.get("value", "") for t in telecoms if t.get("system") == "email"), "")
    return ContactInfo(email=email, phone=phone, linkedin="")


def _calc_age(birthdate: str) -> Optional[int]:
    try:
        birth = datetime.strptime(birthdate[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
        today = datetime.now(tz=timezone.utc)
        return (today - birth).days // 365
    except Exception:
        return None


def _age_priority(patient: dict) -> str:
    age = _calc_age(patient.get("birthDate", ""))
    if age is None:
        return "low"
    if age >= 65:
        return "high"
    if age >= 40:
        return "medium"
    return "low"


def _fetch_conditions(patient_id: str) -> list[str]:
    bundle = _get(f"{FHIR_BASE}/Condition", params={"patient": patient_id, "_count": 5})
    if not bundle:
        return []
    conditions = []
    for entry in bundle.get("entry", []):
        resource = entry.get("resource", {})
        cc = resource.get("code", {})
        display = (
            cc.get("text")
            or next((c.get("display", "") for c in cc.get("coding", [])), "")
        )
        if display:
            conditions.append(display)
    return conditions


def _fetch_appointments(patient_id: str) -> list[str]:
    """Best-effort upcoming/recent appointment summary for agent context."""
    bundle = _get(f"{FHIR_BASE}/Appointment", params={"patient": patient_id, "_count": 3})
    if not bundle:
        return []
    summaries = []
    for entry in bundle.get("entry", []):
        appt = entry.get("resource", {})
        if appt.get("resourceType") != "Appointment":
            continue
        status = appt.get("status", "unknown")
        start = appt.get("start", "")
        appt_type = (
            appt.get("appointmentType", {}).get("text")
            or next(
                (c.get("display", "") for c in appt.get("appointmentType", {}).get("coding", [])),
                "",
            )
            or "appointment"
        )
        if start:
            summaries.append(f"{appt_type} ({status}) @ {start[:10]}")
        else:
            summaries.append(f"{appt_type} ({status})")
    return summaries


def _entry_to_unified_record(
    entry: dict,
    index: int,
    *,
    enrich_clinical: bool,
) -> UnifiedRecord | None:
    """Parse one FHIR bundle entry into UnifiedRecord, or None if skipped."""
    try:
        patient = entry.get("resource", {})
        if patient.get("resourceType") != "Patient":
            logger.warning("Entry %d is not a Patient resource — skipping", index)
            return None

        patient_id = patient.get("id") or str(uuid.uuid4())
        name = _extract_name(patient)
        if not name:
            logger.warning("Patient %s has no name — skipping malformed/incomplete entry", patient_id)
            return None

        contact = _extract_contact(patient)
        gender = patient.get("gender", "unknown")
        birthdate = patient.get("birthDate", "unknown")
        age = _calc_age(birthdate)
        age_str = f"{age}y" if age is not None else "age unknown"

        conditions: list[str] = []
        appointments: list[str] = []
        if enrich_clinical:
            conditions = _fetch_conditions(patient_id)
            appointments = _fetch_appointments(patient_id)

        cond_str = ", ".join(conditions) if conditions else "none recorded"
        appt_str = ", ".join(appointments) if appointments else "none scheduled"

        context = (
            f"Patient | Gender: {gender} | Age: {age_str} | DOB: {birthdate} | "
            f"Conditions: {cond_str} | Appointments: {appt_str}"
        )

        record = UnifiedRecord(
            id=patient_id,
            source="fhir_patient",
            name=name,
            contact_info=contact,
            context=context,
            priority_signal=_age_priority(patient),
            raw_payload=patient,
        )

        errors = record.validate()
        if errors:
            logger.warning("Patient %s validation errors %s — skipping", patient_id, errors)
            return None

        return record

    except Exception as exc:
        logger.error("FHIR entry %d failed unexpectedly: %s", index, exc)
        return None


def _demo_malformed_fhir_entry(enrich_clinical: bool) -> None:
    """Assignment: show visible handling of a malformed FHIR Patient (no name)."""
    logger.info("FHIR error-handling demo: ingesting intentionally malformed Patient entry...")
    fake = {"resource": {"resourceType": "Patient", "id": "MALFORMED-FHIR-DEMO"}}
    result = _entry_to_unified_record(fake, -1, enrich_clinical=enrich_clinical)
    if result is None:
        logger.info("FHIR error-handling demo: malformed entry rejected (pipeline continues)")
    else:
        logger.warning("FHIR error-handling demo: unexpected success for malformed entry")


def ingest_fhir_patients(count: int = 20, enrich_clinical: bool = True) -> list[UnifiedRecord]:
    logger.info("Fetching %d patients from FHIR sandbox...", count)
    bundle = _get(f"{FHIR_BASE}/Patient", params={"_count": count})

    if bundle is None:
        logger.error("FHIR patient fetch returned nothing — skipping FHIR stage")
        _demo_malformed_fhir_entry(enrich_clinical)
        return []

    entries = bundle.get("entry", [])
    if not entries:
        logger.warning("FHIR bundle contained 0 entries")
        _demo_malformed_fhir_entry(enrich_clinical)
        return []

    records: list[UnifiedRecord] = []
    skipped = 0

    for i, entry in enumerate(entries):
        record = _entry_to_unified_record(entry, i, enrich_clinical=enrich_clinical)
        if record is None:
            skipped += 1
        else:
            records.append(record)

    _demo_malformed_fhir_entry(enrich_clinical)

    logger.info("FHIR ingest complete: %d loaded, %d skipped", len(records), skipped)
    return records
