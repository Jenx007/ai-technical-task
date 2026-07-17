"""Write reviewer-facing sample artifacts (safe to commit; no secrets)."""
import json
from pathlib import Path


def write_submission_sample(
    output: dict,
    *,
    records_to_include: int = 12,
    path: str = "submission/sample_output.json",
) -> None:
    """
    Persist a truncated JSON sample for GitHub submission (assignment asks for 10+ records).
    Full run output stays in output/ (gitignored).
    """
    processed = output.get("processed_records", [])
    sample = {
        "_readme": (
            "Truncated sample from a successful pipeline run. "
            "Regenerate with: python main.py (updates this file automatically)."
        ),
        "summary": output.get("summary", {}),
        "processed_records": processed[:records_to_include],
        "total_processed_in_full_run": len(processed),
        "errors": output.get("errors", []),
    }

    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with open(dest, "w", encoding="utf-8") as f:
        json.dump(sample, f, indent=2, ensure_ascii=False)
