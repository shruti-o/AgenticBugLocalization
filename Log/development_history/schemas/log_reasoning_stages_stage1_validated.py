from schemas.log_analysis import (
    StrictModel,
    LogFinding,
    DownstreamFinding,
    MismatchFinding,
    TransactionFinding,
    MissingEvidence,
    EvidenceRequest
)


class FailureTriageResponse(StrictModel):
    """Stage 1: Initial failure triage."""

    primary_symptoms: list[LogFinding]

    recurring_patterns: list[LogFinding]

    potential_downstream_symptoms: list[DownstreamFinding]


class DetailedInvestigationResponse(StrictModel):
    """Stage 2: Detailed investigation of log evidence."""

    mismatch_analysis: list[MismatchFinding]

    transaction_observations: list[TransactionFinding]


class EvidencePlanningResponse(StrictModel):
    """Stage 3: Identify missing evidence and next steps."""

    missing_evidence: list[MissingEvidence]

    evidence_requests: list[EvidenceRequest]

    limitations: list[str]