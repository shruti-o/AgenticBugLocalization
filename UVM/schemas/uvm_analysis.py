from pydantic import BaseModel, Field
from typing import Literal

class SourceReference(BaseModel):
    file_path: str
    line_start: int
    line_end: int
    component: str | None = None

class UVMFinding(BaseModel):
    finding_id: str
    description: str
    finding_type: Literal[
        "OBSERVATION",
        "POTENTIAL_BUG",
        "SPEC_DISCREPANCY",
        "INFORMATION_GAP"
    ]
    source_references: list[SourceReference] = Field(default_factory=list)
    related_components: list[str] = Field(default_factory=list)
    explanation: str

class UVMAnalysis(BaseModel):
    task_summary: str
    relevant_components: list[str] # e.g. ["my_driver", "scoreboard", "transaction"]
    findings: list[UVMFinding]
    potential_root_causes: list[str]
    missing_information: list[str]
    recommended_next_steps: list[str]
    limitations: list[str]