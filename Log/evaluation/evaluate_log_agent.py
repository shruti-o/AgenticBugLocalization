import json

from pathlib import Path

from tools.evidence_utils import (
    build_regression_assessment
)

from validation_errorHandling.response_validator import (
    validate_log_response
)

from validation_errorHandling.evidence_validator import (
    build_evidence_index,
    validate_evidence_references
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]

FINDING_SECTIONS = [
    "primary_symptoms",
    "recurring_patterns",
    "potential_downstream_symptoms",
    "mismatch_analysis",
    "transaction_observations"
]


def load_json(path):

    with Path(path).open(
        "r",
        encoding="utf-8"
    ) as file:

        return json.load(file)


def percentage(numerator, denominator):

    if denominator == 0:
        return None

    return round(
        100 * numerator / denominator,
        2
    )


def evaluate_regression(analysis, evidence):

    expected = build_regression_assessment(
        evidence
    )

    observed = analysis[
        "regression_assessment"
    ]

    fields = [
        "total_runs",
        "passed_runs",
        "failed_runs",
        "unknown_runs"
    ]

    checks = []

    for field in fields:

        checks.append({
            "field": field,
            "expected": expected[field],
            "observed": observed[field],
            "correct": (
                expected[field] == observed[field]
            )
        })

    expected_runs = {
        run["source_file"]: run
        for run in expected["failing_runs"]
    }

    observed_runs = {
        run["source_file"]: run
        for run in observed["failing_runs"]
    }

    run_fields = [
        "seed",
        "first_failure_timestamp_ns",
        "first_failure_signature",
        "reported_error_count",
        "grouped_failure_count"
    ]

    for source_file, expected_run in (
        expected_runs.items()
    ):

        observed_run = observed_runs.get(
            source_file, {}
        )

        for field in run_fields:

            checks.append({
                "source_file": source_file,
                "field": field,
                "expected": expected_run[field],
                "observed": observed_run.get(field),
                "correct": (
                    expected_run[field]
                    == observed_run.get(field)
                )
            })

    correct = sum(
        check["correct"]
        for check in checks
    )

    return {
        "correct_fields": correct,
        "total_fields": len(checks),
        "accuracy_percent": percentage(
            correct,
            len(checks)
        ),
        "failing_run_set_correct": (
            set(expected_runs)
            == set(observed_runs)
        ),
        "checks": checks
    }


def evaluate_citations(analysis, evidence):

    evidence_index = build_evidence_index(
        evidence
    )

    total_findings = 0
    complete_findings = 0

    total_references = 0
    valid_references = 0

    total_run_claims = 0
    cited_run_claims = 0

    findings = []
    sections = {}

    for section in FINDING_SECTIONS:

        section_total = 0
        section_complete = 0

        for finding in analysis[section]:

            total_findings += 1
            section_total += 1

            affected_runs = set(
                finding["affected_runs"]
            )

            cited_runs = set()

            invalid_refs = []

            for ref in finding["evidence_refs"]:

                total_references += 1

                key = (
                    ref["source_file"],
                    ref["evidence_id"]
                )

                if key in evidence_index:

                    valid_references += 1

                    cited_runs.add(
                        ref["source_file"]
                    )

                else:

                    invalid_refs.append(ref)

            covered_runs = (
                affected_runs & cited_runs
            )

            missing_runs = (
                affected_runs - cited_runs
            )

            complete = (
                bool(affected_runs)
                and not missing_runs
                and not invalid_refs
            )

            if complete:

                complete_findings += 1
                section_complete += 1

            total_run_claims += len(
                affected_runs
            )

            cited_run_claims += len(
                covered_runs
            )

            findings.append({
                "finding_id": finding["finding_id"],
                "section": section,
                "title": finding["title"],
                "affected_run_count": len(
                    affected_runs
                ),
                "cited_run_count": len(
                    covered_runs
                ),
                "complete_coverage": complete,
                "uncited_runs": sorted(
                    missing_runs
                ),
                "invalid_references": invalid_refs
            })

        sections[section] = {
            "total_findings": section_total,
            "complete_findings": section_complete,
            "coverage_percent": percentage(
                section_complete,
                section_total
            )
        }

    return {
        "total_findings": total_findings,

        "complete_findings": complete_findings,

        "finding_coverage_percent": percentage(
            complete_findings,
            total_findings
        ),

        "total_references": total_references,

        "valid_references": valid_references,

        "reference_validity_percent": percentage(
            valid_references,
            total_references
        ),

        "total_run_claims": total_run_claims,

        "cited_run_claims": cited_run_claims,

        "run_coverage_percent": percentage(
            cited_run_claims,
            total_run_claims
        ),

        "sections": sections,

        "findings": findings
    }


def evaluate_requests(analysis):

    finding_ids = {
        finding["finding_id"]
        for section in FINDING_SECTIONS
        for finding in analysis[section]
    }

    requests = analysis["evidence_requests"]

    type_counts = {}
    priority_counts = {}

    checks = []

    for request in requests:

        evidence_type = request[
            "evidence_type"
        ]

        priority = request["priority"]

        type_counts[evidence_type] = (
            type_counts.get(evidence_type, 0) + 1
        )

        priority_counts[priority] = (
            priority_counts.get(priority, 0) + 1
        )

        related_ids = set(
            request["related_finding_ids"]
        )

        checks.append({
            "request_id": request["request_id"],
            "evidence_type": evidence_type,
            "priority": priority,
            "related_findings_valid": (
                related_ids.issubset(finding_ids)
            ),
            "has_related_findings": bool(
                related_ids
            ),
            "has_description": bool(
                request["description"].strip()
            ),
            "has_reason": bool(
                request["reason"].strip()
            )
        })

    return {
        "total_requests": len(requests),
        "requests_by_type": type_counts,
        "requests_by_priority": priority_counts,
        "checks": checks
    }


def evaluate_performance(result):

    metadata = result["metadata"]

    return {
        "api_calls": metadata.get("api_calls"),
        "usage": metadata.get("usage"),
        "llm_latency_seconds": metadata.get(
            "llm_latency_seconds"
        ),
        "elapsed_seconds": metadata.get(
            "elapsed_seconds"
        ),
        "stages": metadata.get("stages")
    }


def main():
    import argparse

    parser = argparse.ArgumentParser(
        description="Evaluate a saved Log Agent response."
    )

    parser.add_argument(
        "--result",
        default="log_agent_v3_trial12_live.json"
    )

    parser.add_argument(
        "--evidence",
        default="selected_evidence.json"
    )

    parser.add_argument(
        "--output",
        default="trial12_quantitative_evaluation.json"
    )

    parser.add_argument(
        "--label",
        default="Log Agent V3 Trial 12"
    )

    args = parser.parse_args()


    result_path = (
        PROJECT_ROOT
        / "outputs"
        / args.result
    )

    evidence_path = (
        PROJECT_ROOT
        / "outputs"
        / args.evidence
    )

    result = load_json(result_path)

    evidence = load_json(evidence_path)

    analysis = result["analysis"]

    # Revalidate the saved live response.

    validated = validate_log_response(
        analysis,
        evidence
    )

    validate_evidence_references(
        validated,
        evidence
    )

    print("Saved response validation: PASS")

    report = {
        "evaluation": args.label,

        "regression_accuracy": evaluate_regression(
            analysis,
            evidence
        ),

        "citation_evaluation": evaluate_citations(
            analysis,
            evidence
        ),

        "evidence_requests": evaluate_requests(
            analysis
        ),

        "performance": evaluate_performance(
            result
        ),

        "limitations": [
            "Regression accuracy is measured against "
            "deterministically extracted evidence.",

            "Evidence reference validity does not "
            "establish semantic correctness.",

            "Evidence request usefulness requires "
            "manual evaluation.",

            "No new LLM calls were made."
        ]
    }

    output_dir = (
        PROJECT_ROOT
        / "outputs"
        / "evaluation"
    )

    output_dir.mkdir(
        parents=True,
        exist_ok=True
    )

    output_path = (
        output_dir
        / args.output
    )

    with output_path.open(
        "w",
        encoding="utf-8"
    ) as file:

        json.dump(
            report,
            file,
            indent=2
        )

    print("\nREGRESSION ACCURACY:")

    print(json.dumps(
        {
            key: value
            for key, value in
            report["regression_accuracy"].items()
            if key != "checks"
        },
        indent=2
    ))

    print("\nCITATION EVALUATION:")

    print(json.dumps(
        report["citation_evaluation"],
        indent=2
    ))

    print("\nEVIDENCE REQUEST EVALUATION:")

    print(json.dumps(
        report["evidence_requests"],
        indent=2
    ))

    print("\nPERFORMANCE:")

    print(json.dumps(
        report["performance"],
        indent=2
    ))

    print("\nEvaluation saved:", output_path)

    print("API calls made: 0")


if __name__ == "__main__":

    main()