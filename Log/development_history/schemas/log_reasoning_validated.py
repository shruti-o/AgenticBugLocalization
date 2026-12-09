
from schemas.log_analysis import (
    StrictModel,
    LogFinding,
    MismatchFinding,
    TransactionFinding,
    DownstreamFinding,
    MissingEvidence,
    EvidenceRequest
)


class LogReasoningResponse(StrictModel):
    """
    LLM-generated diagnostic reasoning only.

    Deterministic regression facts are assembled
    separately by Python.
    """

    primary_symptoms: list[LogFinding]

    recurring_patterns: list[LogFinding]

    potential_downstream_symptoms: list[DownstreamFinding]

    mismatch_analysis: list[MismatchFinding]

    transaction_observations: list[TransactionFinding]

    missing_evidence: list[MissingEvidence]

    evidence_requests: list[EvidenceRequest]

    limitations: list[str]
