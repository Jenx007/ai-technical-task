"""
Stage 2 — AI Agent loop.

For each UnifiedRecord the agent runs three sequential LLM calls:
  1. classify  — categorise the record and rate confidence
  2. decide    — pick the best action and channel
  3. generate  — write a short personalised message

All three results plus a reasoning summary are returned as a structured dict
so the delivery layer and output file can capture the full chain of thought.

LLM: Groq free tier (default model: llama-3.1-8b-instant, override with GROQ_MODEL).
"""
import json
import logging
import os
import time

from groq import Groq, APIError, APITimeoutError, RateLimitError

from src.utils.schema import UnifiedRecord

logger = logging.getLogger(__name__)

MODEL = os.getenv("GROQ_MODEL", "llama-3.1-8b-instant")
MAX_RETRIES = 2
RETRY_DELAY = 5  # seconds


def _llm(client: Groq, prompt: str, max_tokens: int = 200, temperature: float = 0.2) -> str:
    """Call Groq with one automatic retry on rate-limit or timeout."""
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            resp = client.chat.completions.create(
                model=MODEL,
                messages=[{"role": "user", "content": prompt}],
                temperature=temperature,
                max_tokens=max_tokens,
            )
            return resp.choices[0].message.content.strip()
        except RateLimitError:
            if attempt < MAX_RETRIES:
                logger.warning("Groq rate-limit hit — waiting %ds before retry %d", RETRY_DELAY, attempt + 1)
                time.sleep(RETRY_DELAY)
            else:
                raise
        except APITimeoutError:
            if attempt < MAX_RETRIES:
                logger.warning("Groq timeout — retrying %d/%d", attempt + 1, MAX_RETRIES)
                time.sleep(RETRY_DELAY)
            else:
                raise
        except APIError as exc:
            logger.error("Groq API error: %s", exc)
            raise


def _parse_json(raw: str, fallback: dict) -> dict:
    """Try to extract a JSON object from the LLM response; return fallback on failure."""
    # Strip markdown fences if the model wrapped the JSON
    cleaned = raw.strip().strip("```json").strip("```").strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        # Try to find the first {...} block
        start = cleaned.find("{")
        end   = cleaned.rfind("}") + 1
        if start != -1 and end > start:
            try:
                return json.loads(cleaned[start:end])
            except json.JSONDecodeError:
                pass
    logger.warning("JSON parse failed on LLM response — using fallback. Raw: %s", raw[:200])
    return fallback


# ─────────────────────────────────────────
# Step 1 — Classify
# ─────────────────────────────────────────

_CLASSIFY_FALLBACK = {"category": "WARM", "confidence": "low", "reason": "parse error fallback"}

def _classify(client: Groq, record: UnifiedRecord) -> dict:
    if record.source == "linkedin_lead":
        categories = "HOT, WARM, or COLD  (lead temperature)"
    else:
        categories = "URGENT, ROUTINE, or LOW_PRIORITY  (outreach urgency)"

    prompt = f"""You are a classification agent. Analyse this record and classify it.

Record details:
- Source: {record.source}
- Name: {record.name}
- Context: {record.context}
- Priority signal (rule-based pre-score): {record.priority_signal}

Task: classify as {categories}

Respond ONLY with valid JSON — no markdown, no explanation outside the JSON:
{{
  "category": "<value>",
  "confidence": "high | medium | low",
  "reason": "<one sentence explaining the classification>"
}}"""

    raw = _llm(client, prompt, max_tokens=150)
    result = _parse_json(raw, _CLASSIFY_FALLBACK)
    logger.debug("Classify result for %s: %s", record.id, result)
    return result


# ─────────────────────────────────────────
# Step 2 — Decide action
# ─────────────────────────────────────────

_DECIDE_FALLBACK = {
    "action": "send_email",
    "channel": "email",
    "urgency": "within_24h",
    "reasoning": "parse error fallback — defaulting to email outreach",
}

_LEAD_ACTIONS    = "send_linkedin_message | send_email | schedule_call | flag_for_review"
_PATIENT_ACTIONS = "send_appointment_reminder | send_health_tip | escalate_to_clinician | no_action"

def _decide(client: Groq, record: UnifiedRecord, classification: dict) -> dict:
    has_email    = bool(record.contact_info.email)
    has_linkedin = bool(record.contact_info.linkedin)
    has_phone    = bool(record.contact_info.phone)

    if record.source == "linkedin_lead":
        actions = _LEAD_ACTIONS
        channels = "email | linkedin | phone | internal"
    else:
        actions  = _PATIENT_ACTIONS
        channels = "email | phone | internal"

    prompt = f"""You are a decision-making agent. Choose the best next action for this record.

Record:
- Source: {record.source}
- Classification: {classification.get("category")} (confidence: {classification.get("confidence")})
- Classification reason: {classification.get("reason")}
- Contact available — email: {has_email}, linkedin: {has_linkedin}, phone: {has_phone}

Available actions: {actions}
Available channels: {channels}

Respond ONLY with valid JSON — no markdown:
{{
  "action": "<action>",
  "channel": "<channel>",
  "urgency": "immediate | within_24h | within_week",
  "reasoning": "<one sentence explaining why this action and channel>"
}}"""

    raw = _llm(client, prompt, max_tokens=150)
    result = _parse_json(raw, _DECIDE_FALLBACK)
    logger.debug("Decide result for %s: %s", record.id, result)
    return result


# ─────────────────────────────────────────
# Step 3 — Generate personalised message
# ─────────────────────────────────────────

def _personalize_message(message: str, record: UnifiedRecord) -> str:
    """Replace common LLM placeholders with the patient's actual name."""
    if not record.name or not record.name.strip():
        return message
    first_name = record.name.split()[0]
    for placeholder in ("[Patient's Name]", "[patient's name]", "[Patient Name]", "[Full Name]"):
        message = message.replace(placeholder, first_name)
    return message


def _generate(client: Groq, record: UnifiedRecord, classification: dict, action: dict) -> str:
    if record.source == "linkedin_lead":
        prompt = f"""Write a short, personalised outreach message for this lead.

Name: {record.name}
Context: {record.context}
Lead temperature: {classification.get("category")}
Channel: {action.get("channel")}

Rules:
- Exactly 3 sentences maximum
- Reference their specific role/company from the context
- End with a clear, low-friction call to action
- Professional but warm tone — not a cold template
- Write ONLY the message body; no subject line, no labels"""
    else:
        first_name = record.name.split()[0] if record.name.strip() else record.name
        prompt = f"""Write a short, empathetic outreach message for a patient.

Patient name: {record.name}
Patient context: {record.context}
Urgency: {classification.get("category")}
Action: {action.get("action")}

Rules:
- Exactly 3 sentences maximum
- Address the patient by their actual name in the greeting (e.g. "Dear {first_name}," or "Hi {first_name},")
- Do NOT use placeholders like [Patient's Name], [appointment date and time], or any bracketed text
- Warm, caring, clear tone
- HIPAA-safe: do NOT mention specific diagnoses or clinical details
- Tell the patient exactly what their next step is
- Write ONLY the message body; no labels"""

    message = _llm(client, prompt, max_tokens=220, temperature=0.7)
    if record.source == "fhir_patient":
        message = _personalize_message(message, record)
    return message


# ─────────────────────────────────────────
# Public entry point
# ─────────────────────────────────────────

def build_client() -> Groq:
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise EnvironmentError("GROQ_API_KEY not set in environment")
    return Groq(api_key=api_key)


def run_agent(record: UnifiedRecord, client: Groq) -> dict:
    """
    Run the 3-step agent loop for one record.
    Returns a fully structured output dict ready for delivery.
    Raises on unrecoverable LLM errors (caller should catch and log).
    """
    logger.info("Processing [%s] %s | source=%s | priority=%s",
                record.id[:8], record.name, record.source, record.priority_signal)

    # Step 1
    classification = _classify(client, record)
    logger.info("  Classify: %s (%s) - %s",
                classification.get("category"), classification.get("confidence"),
                classification.get("reason"))

    # Step 2
    action = _decide(client, record, classification)
    logger.info("  Decide: action=%s | channel=%s | urgency=%s",
                action.get("action"), action.get("channel"), action.get("urgency"))

    # Step 3
    message = _generate(client, record, classification, action)
    logger.info("  Generate: %d chars", len(message))

    return {
        "record_id":         record.id,
        "source":            record.source,
        "name":              record.name,
        "contact_info":      record.contact_info.to_dict() if hasattr(record.contact_info, "to_dict") else vars(record.contact_info),
        "classification":    classification,
        "action":            action,
        "generated_message": message,
        "agent_reasoning": {
            "priority_input":        record.priority_signal,
            "context_used":          record.context,
            "classification_result": classification.get("category"),
            "classification_reason": classification.get("reason"),
            "action_chosen":         action.get("action"),
            "channel_chosen":        action.get("channel"),
            "urgency":               action.get("urgency"),
            "action_reasoning":      action.get("reasoning"),
        },
    }
