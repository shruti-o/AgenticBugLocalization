
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    """Base configuration for structured agent responses."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True
    )


# ============================================================
# EVIDENCE REFERENCES
# ============================================================

class EvidenceReference(StrictModel):

    source_file: str = Field(min_length=1)
    evidence_id: str = Field(min_length=1)


# ============================================================
# REGRESSION ASSESSMENT
# ============================================================

class FailedRun(StrictModel):

    source_file: str
    seed: Optional[int] = None

    first_failure_timestamp_ns: Optional[float] = None
    first_failure_signature: Optional[str] = None

    reported_error_count: Optional[int] = Field(
        default=None, ge=0
    )

    grouped_failure_count: Optional[int] = Field(
        default=None, ge=0
    )

    evidence_refs: list[EvidenceReference]


class RegressionAssessment(StrictModel):

    total_runs: int = Field(ge=0)
    passed_runs: int = Field(ge=0)
    failed_runs: int = Field(ge=0)
    unknown_runs: int = Field(ge=0)

    failing_runs: list[FailedRun]

    summary: str


# ============================================================
# GENERAL LOG FINDINGS
# ============================================================

class LogFinding(StrictModel):

    finding_id: str = Field(min_length=1)

    title: str
    observation: str
    interpretation: str

    certainty: Literal[
        "observed",
        "supported_interpretation",
        "tentative"
    ]

    affected_runs: list[str]

    evidence_refs: list[EvidenceReference] = Field(
        min_length=1
    )


# ============================================================
# EXPECTED VS. OBSERVED MISMATCHES
# ============================================================

class MismatchFinding(LogFinding):

    mismatch_type: Literal[
        "data",
        "address",
        "request_type",
        "unexpected_bus_activity",
        "missing_bus_activity",
        "timing",
        "protocol",
        "other"
    ]

    field_name: Optional[str] = None

    expected: Optional[str] = None
    observed: Optional[str] = None

    cpu_ids: list[str]
    addresses: list[str]


# ============================================================
# TRANSACTION OBSERVATIONS
# ============================================================

class TransactionFinding(LogFinding):

    relationship: Literal[
        "explicitly_related",
        "temporally_related",
        "recurring_pattern",
        "uncertain"
    ]

    cpu_ids: list[str]
    addresses: list[str]

    start_timestamp_ns: Optional[float] = None
    end_timestamp_ns: Optional[float] = None


# ============================================================
# POTENTIAL DOWNSTREAM SYMPTOMS
# ============================================================

class DownstreamFinding(LogFinding):

    related_primary_finding_ids: list[str] = Field(
        min_length=1
    )

    relationship_explanation: str


# ============================================================
# MISSING EVIDENCE
# ============================================================

class MissingEvidence(StrictModel):

    description: str
    reason: str

    affected_runs: list[str]
    related_finding_ids: list[str]


# ============================================================
# EVIDENCE REQUESTS
# ============================================================

class EvidenceRequest(StrictModel):

    request_id: str = Field(min_length=1)

    evidence_type: Literal[
        "log",
        "waveform",
        "design_context"
    ]

    priority: Literal[
        "high",
        "medium",
        "low"
    ]

    description: str
    reason: str

    source_files: list[str]

    cpu_ids: list[str]
    addresses: list[str]

    start_timestamp_ns: Optional[float] = None
    end_timestamp_ns: Optional[float] = None

    related_finding_ids: list[str]


# ============================================================
# COMPLETE LOG AGENT RESPONSE
# ============================================================

class LogAnalysisResponse(StrictModel):

    regression_assessment: RegressionAssessment

    primary_symptoms: list[LogFinding]

    recurring_patterns: list[LogFinding]

    potential_downstream_symptoms: list[DownstreamFinding]

    mismatch_analysis: list[MismatchFinding]

    transaction_observations: list[TransactionFinding]

    missing_evidence: list[MissingEvidence]

    evidence_requests: list[EvidenceRequest]

    limitations: list[str]
