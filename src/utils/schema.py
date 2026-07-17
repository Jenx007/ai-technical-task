"""
Unified record schema shared across all pipeline stages.
Both LinkedIn leads and FHIR patients are normalized into UnifiedRecord
before the agent or delivery layers ever touch them.
"""
from dataclasses import dataclass, field, asdict
from typing import Optional


@dataclass
class ContactInfo:
    email: str = ""
    phone: str = ""
    linkedin: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class UnifiedRecord:
    id: str
    source: str                  # "linkedin_lead" | "fhir_patient"
    name: str
    contact_info: ContactInfo
    context: str                 # job title + company  OR  patient demographics summary
    priority_signal: str         # "high" | "medium" | "low"
    raw_payload: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = asdict(self)
        return d

    def validate(self) -> list[str]:
        """Return a list of validation errors; empty means record is usable."""
        errors = []
        if not self.id:
            errors.append("missing id")
        if self.source not in ("linkedin_lead", "fhir_patient"):
            errors.append(f"unknown source: {self.source!r}")
        if not self.name or not self.name.strip():
            errors.append("missing name")
        if self.context is None:
            errors.append("context is None")
        if self.priority_signal not in ("high", "medium", "low"):
            errors.append(f"invalid priority_signal: {self.priority_signal!r}")
        return errors
