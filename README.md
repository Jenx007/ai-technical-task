# AI Lead & Patient Intake Pipeline

End-to-end automation that ingests **sales leads** and **synthetic patient records**, runs a **multi-step AI agent** on each row, and delivers **structured JSON** to a mock CRM/CMS (webhook).

Built for the take-home assignment: two different data sources, one unified schema, agent reasoning logged per record, free-tier services only.

---

## Prerequisites

- **Python 3.11+** (3.14 tested)
- Free accounts/URLs:
  - [Groq](https://console.groq.com) API key (no credit card)
  - [webhook.site](https://webhook.site) unique URL (mock CMS)
- Assignment file: `data/mock_leads.csv` (included in repo)

---

## Setup

```bash
git clone https://github.com/Jenx007/ai-technical-task.git
cd ai-technical-task

python -m pip install -r requirements.txt
```

Create local secrets (never commit this file):

```bash
# Windows (PowerShell)
Copy-Item .env.example .env

# macOS / Linux
cp .env.example .env
```

Edit `.env`:

| Variable | Description |
|----------|-------------|
| `GROQ_API_KEY` | From Groq console → API Keys |
| `WEBHOOK_URL` | Your webhook.site inbox URL |
| `GROQ_MODEL` | Optional; default `llama-3.1-8b-instant` |
| `FHIR_PATIENT_COUNT` | Optional; default `20` (assignment minimum: 15) |
| `PIPELINE_LIMIT` | Optional; cap records for a quick test run |

---

## Run

```bash
python main.py
```

**Artifacts (local):**

| Path | Description |
|------|-------------|
| `output/processed_records.json` | Full run (gitignored) |
| `pipeline.log` | Step-by-step agent decisions (gitignored) |
| `submission/sample_output.json` | Committed sample (12 records + summary) |

After a successful run, open your webhook.site inbox to confirm POST payloads.

**Quick test (3 records):**

```powershell
# PowerShell
$env:PIPELINE_LIMIT="3"; python main.py
```

```bash
# bash
PIPELINE_LIMIT=3 python main.py
```

---

## Pipeline overview

```
mock_leads.csv  ──► leads_ingest.py  ──┐
                                       ├──► UnifiedRecord ──► agent.py ──► push.py ──► webhook.site
FHIR R4 API     ──► fhir_ingest.py  ──┘         (3 LLM steps)      (JSON contract)
```

### Stage 1 — Ingest

- **Leads:** `data/mock_leads.csv` (LinkedIn-style export columns).
- **Patients:** [SMART Health IT FHIR R4](https://r4.smarthealthit.org) — synthetic data, no auth.
- Both normalize to `UnifiedRecord` (`src/utils/schema.py`): `id`, `source`, `name`, `contact_info`, `context`, `priority_signal`, `raw_payload`.
- FHIR enrichment: related **Condition** and **Appointment** resources when available.

### Stage 2 — Agent

For each record, `src/agent/agent.py` runs **three** Groq calls (not one combined prompt):

1. **Classify** — lead temperature (HOT/WARM/COLD) or patient urgency (URGENT/ROUTINE/LOW_PRIORITY).
2. **Decide** — action, channel, urgency, with short rationale.
3. **Generate** — personalized outreach message (max ~3 sentences).

Reasoning is stored in `agent_reasoning` on each processed record.

### Stage 3 — Deliver

`src/deliver/push.py` POSTs a versioned JSON payload (`schema_version`, `ai_output`, `agent_reasoning`, `delivered_at`) to `WEBHOOK_URL`, with retry on timeout, 5xx, and **429 rate limits**, plus a short delay between batch posts.

If Stage 3 fails but `output/processed_records.json` exists, re-deliver without re-running the agent:

```bash
python repush.py
```

---

## Error handling & observability

| Layer | What can fail | How the pipeline handles it |
|-------|----------------|-----------------------------|
| **Ingest (FHIR)** | Timeout / HTTP error | One automatic retry, then skip entry and continue |
| **Ingest (FHIR)** | Malformed Patient (no name) | Logged warning, entry skipped — demo in logs |
| **Agent loop** | Invalid record (`BAD-RECORD-001`) | `validate()` rejects before LLM; listed in `errors`, run continues |
| **Agent loop** | Groq rate limit / timeout | One automatic retry with backoff |
| **Agent loop** | Unrecoverable LLM error | Caught per record, logged, added to `errors`, run continues |
| **Deliver (CMS)** | webhook.site 429 / 5xx / timeout | Up to 3 attempts with backoff; throttle between records |
| **Deliver (CMS)** | Missing `WEBHOOK_URL` | Stage 3 skipped; output file still saved |

- Invalid upstream record (`BAD-RECORD-001`) is rejected by validation and listed under `errors` without stopping the run.
- Malformed FHIR Patient (missing name) is demonstrated in logs during ingest.
- Console + `pipeline.log` show classify/decide/generate steps per record.

---

## Free services

| Service | Role |
|---------|------|
| Groq | LLM for agent steps |
| SMART Health IT FHIR sandbox | Synthetic Patient data |
| webhook.site | Mock downstream CMS |

---

## Design notes (assignment write-up)

**Why this shape:** One schema lets the same agent handle B2B leads and clinical-style records. Splitting classify / decide / generate makes prompts easier to tune and mirrors how you would wire separate steps in n8n or a queue worker.

**Scaling (~10k records/day):** Queue between ingest and agent (Redis/Celery or similar), parallel workers with rate limiting, paginated FHIR bundles, idempotent CMS writes by `record_id`, structured metrics on each stage.

**Real PHI / HIPAA:** Use de-identified tokens in LLM prompts, BAAs with the LLM and CRM vendors, audit logs for every PHI access, encrypt at rest, and never send production PHI to Groq or webhook.site. This repo uses only the provided CSV and the public synthetic FHIR sandbox.

---

## Repository layout

```
├── data/mock_leads.csv
├── submission/sample_output.json
├── main.py
├── requirements.txt
├── .env.example          # template only — copy to .env locally
├── src/
│   ├── ingest/
│   ├── agent/
│   ├── deliver/
│   └── utils/
└── README.md
```

**Git:** Commit code, `data/mock_leads.csv`, `submission/sample_output.json`, and `.env.example`. Do **not** commit `.env`, `output/`, or log files (see `.gitignore`).

---

## Sample output

See `submission/sample_output.json` for end-to-end examples: input context → classification → action → message → reasoning. Regenerate by running `python main.py` after setup.
