
class EvidenceValidationError(ValueError):
    """Raised when an agent cites unsupported evidence."""
    pass


def build_evidence_index(selected_evidence):
    """
    Build an index of evidence references available
    in the selected evidence supplied to the LLM.

    Evidence IDs are scoped to their source files.
    """

    evidence_index = set()

    def walk(node, inherited_source=None):

        if isinstance(node, dict):

            source_file = node.get(
                "source_file",
                inherited_source
            )

            evidence_id = node.get("evidence_id")

            if (
                isinstance(source_file, str)
                and isinstance(evidence_id, str)
            ):
                evidence_index.add(
                    (source_file, evidence_id)
                )

            evidence_ids = node.get("evidence_ids")

            if (
                isinstance(source_file, str)
                and isinstance(evidence_ids, list)
            ):
                for item in evidence_ids:

                    if isinstance(item, str):
                        evidence_index.add(
                            (source_file, item)
                        )

            for value in node.values():
                walk(value, source_file)

        elif isinstance(node, list):

            for item in node:
                walk(item, inherited_source)

    walk(selected_evidence)

    return evidence_index


def validate_evidence_references(
    response,
    selected_evidence
):
    """
    Verify that every cited evidence reference exists
    in the evidence supplied to the LLM.

    Expects a schema-validated LogAnalysisResponse.
    """

    evidence_index = build_evidence_index(
        selected_evidence
    )

    if not evidence_index:
        raise EvidenceValidationError(
            "No evidence references found in input."
        )

    errors = []

    def check_reference(reference, context):

        key = (
            reference.source_file,
            reference.evidence_id
        )

        if key not in evidence_index:

            errors.append(
                f"{context}: unsupported evidence reference "
                f"{reference.source_file} / "
                f"{reference.evidence_id}"
            )

    # Validate failing-run references.

    for run in response.regression_assessment.failing_runs:

        for reference in run.evidence_refs:

            check_reference(
                reference,
                run.source_file
            )

            if reference.source_file != run.source_file:

                errors.append(
                    f"{run.source_file}: evidence reference "
                    "belongs to a different run."
                )

    # Validate all diagnostic findings.

    all_findings = (
        response.primary_symptoms
        + response.recurring_patterns
        + response.potential_downstream_symptoms
        + response.mismatch_analysis
        + response.transaction_observations
    )

    for finding in all_findings:

        for reference in finding.evidence_refs:

            check_reference(
                reference,
                finding.finding_id
            )

            if reference.source_file not in finding.affected_runs:

                errors.append(
                    f"{finding.finding_id}: evidence source "
                    "is not listed among affected runs."
                )

    if errors:

        raise EvidenceValidationError(
            "Evidence validation failed:\n- "
            + "\n- ".join(errors)
        )

    return response
