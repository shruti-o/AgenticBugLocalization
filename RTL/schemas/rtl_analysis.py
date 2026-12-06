from pydantic import BaseModel, Field
from typing import Literal


class SourceReference(BaseModel):
    file_path: str
    line_start: int
    line_end: int
    signal: str | None = None


class RTLFinding(BaseModel):
    finding_id: str
    description: str

    finding_type: Literal[
        "OBSERVATION",
        "POTENTIAL_BUG",
        "SPEC_DISCREPANCY",
        "INFORMATION_GAP"
    ]

    source_references: list[SourceReference] = Field(
        default_factory=list
    )

    related_signals: list[str] = Field(
        default_factory=list
    )

    explanation: str


class RTLAnalysis(BaseModel):
    task_summary: str

    relevant_modules: list[str]

    findings: list[RTLFinding]

    potential_root_causes: list[str]

    missing_information: list[str]

    recommended_next_steps: list[str]

    limitations: list[str]