
from collections import Counter

from schemas.log_analysis import LogAnalysisResponse


class ResponseValidationError(ValueError):
    """Raised when an agent response is inconsistent."""
    pass


def validate_log_response(raw_response, selected_evidence):
    """
    Validate the structure and logical consistency of
    a Log Agent response.

    Returns a validated LogAnalysisResponse object.
    """

    # ========================================================
    # 1. SCHEMA VALIDATION
    # ========================================================

    response = LogAnalysisResponse.model_validate(
        raw_response
    )

    errors = []

    assessment = response.regression_assessment

    # ========================================================
    # 2. REGRESSION COUNT VALIDATION
    # ========================================================

    reported_total = (
        assessment.passed_runs
        + assessment.failed_runs
        + assessment.unknown_runs
    )

    if reported_total != assessment.total_runs:
        errors.append(
            "Regression counts do not add up to total runs."
        )

    actual_summary = selected_evidence["regression_summary"]

    count_mapping = {
        "total_runs": "total_runs",
        "passed_runs": "passed",
        "failed_runs": "failed",
        "unknown_runs": "unknown"
    }

    for response_field, evidence_field in count_mapping.items():

        reported = getattr(assessment, response_field)
        actual = actual_summary[evidence_field]

        if reported != actual:
            errors.append(
                f"Incorrect {response_field}: "
                f"reported {reported}, actual {actual}."
            )

    # ========================================================
    # 3. FAILING RUN VALIDATION
    # ========================================================

    actual_failed_runs = {
        run["source_file"]: run
        for run in selected_evidence["failed_runs"]
    }

    reported_files = [
        run.source_file
        for run in assessment.failing_runs
    ]

    if len(reported_files) != len(set(reported_files)):
        errors.append("Duplicate failing runs reported.")

    if set(reported_files) != set(actual_failed_runs):
        errors.append(
            "Reported failing runs do not match input evidence."
        )

    for run in assessment.failing_runs:

        actual = actual_failed_runs.get(run.source_file)

        if actual is None:
            continue

        comparisons = {
            "seed": actual.get("seed"),
            "reported_error_count": actual.get("error_events"),
            "grouped_failure_count": actual.get(
                "failure_occurrences"
            )
        }

        first_failure = actual.get("first_failure") or {}

        first_reference = first_failure.get("evidence") or {}

        comparisons["first_failure_timestamp_ns"] = (
            first_reference.get("timestamp_ns")
        )

        comparisons["first_failure_signature"] = (
            first_failure.get("signature")
        )

        for field, expected in comparisons.items():

            reported = getattr(run, field)

            if reported != expected:
                errors.append(
                    f"{run.source_file}: incorrect {field}. "
                    f"Reported {reported}, expected {expected}."
                )

    # ========================================================
    # 4. FINDING ID VALIDATION
    # ========================================================

    all_findings = (
        response.primary_symptoms
        + response.recurring_patterns
        + response.potential_downstream_symptoms
        + response.mismatch_analysis
        + response.transaction_observations
    )

    finding_ids = [
        finding.finding_id
        for finding in all_findings
    ]

    duplicate_ids = [
        finding_id
        for finding_id, count in Counter(finding_ids).items()
        if count > 1
    ]

    if duplicate_ids:
        errors.append(
            f"Duplicate finding IDs: {duplicate_ids}"
        )

    valid_finding_ids = set(finding_ids)

    primary_ids = {
        finding.finding_id
        for finding in response.primary_symptoms
    }

    # ========================================================
    # 5. AFFECTED RUN VALIDATION
    # ========================================================

    valid_failed_files = set(actual_failed_runs)

    for finding in all_findings:

        invalid_files = (
            set(finding.affected_runs) - valid_failed_files
        )

        if invalid_files:
            errors.append(
                f"{finding.finding_id}: unknown affected runs "
                f"{sorted(invalid_files)}."
            )

        if not finding.affected_runs:
            errors.append(
                f"{finding.finding_id}: no affected runs."
            )

    # ========================================================
    # 6. DOWNSTREAM RELATIONSHIP VALIDATION
    # ========================================================

    for finding in response.potential_downstream_symptoms:

        invalid_ids = (
            set(finding.related_primary_finding_ids)
            - primary_ids
        )

        if invalid_ids:
            errors.append(
                f"{finding.finding_id}: invalid primary "
                f"finding references {sorted(invalid_ids)}."
            )

    # ========================================================
    # 7. TIMESTAMP VALIDATION
    # ========================================================

    timed_items = (
        response.transaction_observations
        + response.evidence_requests
    )

    for item in timed_items:

        start = item.start_timestamp_ns
        end = item.end_timestamp_ns

        item_id = getattr(
            item,
            "finding_id",
            getattr(item, "request_id", "unknown")
        )

        if start is not None and start < 0:
            errors.append(
                f"{item_id}: negative start timestamp."
            )

        if end is not None and end < 0:
            errors.append(
                f"{item_id}: negative end timestamp."
            )

        if start is not None and end is not None:

            if start > end:
                errors.append(
                    f"{item_id}: start timestamp exceeds end."
                )

    # ========================================================
    # 8. MISSING EVIDENCE REFERENCES
    # ========================================================

    for item in response.missing_evidence:

        invalid_ids = (
            set(item.related_finding_ids)
            - valid_finding_ids
        )

        if invalid_ids:
            errors.append(
                "Missing evidence references unknown findings: "
                f"{sorted(invalid_ids)}."
            )

        invalid_files = (
            set(item.affected_runs) - valid_failed_files
        )

        if invalid_files:
            errors.append(
                "Missing evidence references unknown runs: "
                f"{sorted(invalid_files)}."
            )

    # ========================================================
    # 9. EVIDENCE REQUEST VALIDATION
    # ========================================================

    request_ids = [
        request.request_id
        for request in response.evidence_requests
    ]

    if len(request_ids) != len(set(request_ids)):
        errors.append("Duplicate evidence request IDs.")

    for request in response.evidence_requests:

        invalid_ids = (
            set(request.related_finding_ids)
            - valid_finding_ids
        )

        if invalid_ids:
            errors.append(
                f"{request.request_id}: unknown finding IDs "
                f"{sorted(invalid_ids)}."
            )

        if not request.description.strip():
            errors.append(
                f"{request.request_id}: empty description."
            )

        if not request.reason.strip():
            errors.append(
                f"{request.request_id}: empty reason."
            )

    # ========================================================
    # 10. FINAL VALIDATION RESULT
    # ========================================================

    if errors:
        raise ResponseValidationError(
            "Log Agent response validation failed:\n- "
            + "\n- ".join(errors)
        )

    return response
