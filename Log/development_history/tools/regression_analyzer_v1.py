
import json
from pathlib import Path
from collections import Counter, defaultdict


def failure_signature(event):
    """Generate a failure signature from extracted evidence."""
    assertion = event.get("assertion_name")

    if assertion:
        return "assertion:" + assertion.split(".")[-1]

    return event.get("failure_type") or "unknown"


def evidence_reference(run, event):
    """Keep evidence IDs associated with their original log."""
    return {
        "source_file": run["source_file"],
        "seed": run.get("seed"),
        "evidence_id": event.get("evidence_id"),
        "line_number": event.get("line_number"),
        "timestamp_ns": event.get("timestamp_ns")
    }


def analyze_regression(output_dir):
    """Compare structured parser outputs across simulation runs."""

    paths = sorted(Path(output_dir).glob("*.json"))

    if not paths:
        raise ValueError("No parsed JSON files found.")

    statuses = Counter()
    runs = []
    failed_runs = []
    first_failures = defaultdict(list)
    failure_patterns = defaultdict(list)
    mismatch_patterns = defaultdict(list)

    seen_sources = set()

    for path in paths:
        payload = json.loads(path.read_text())
        run = payload["analysis"]

        source = run["source_file"]

        if source in seen_sources:
            raise ValueError("Duplicate source log: " + source)

        seen_sources.add(source)

        status = run.get("test_status")

        if status not in ("PASS", "FAIL"):
            status = "UNKNOWN"

        statuses[status] += 1

        summary = {
            "source_file": source,
            "tests_observed": run.get("tests_observed"),
            "seed": run.get("seed"),
            "status": status,
            "error_events": len(run["events"]),
            "failure_occurrences": len(
                run["failure_occurrences"]
            ),
            "packet_count": len(run["packets"])
        }

        runs.append(summary)

        if status != "FAIL":
            continue

        first = (
            run.get("first_reported_failure")
            or run.get("first_failure")
        )

        if first:
            signature = failure_signature(first)

            summary["first_failure"] = {
                "signature": signature,
                "message": first.get("raw_message"),
                "evidence": evidence_reference(run, first)
            }

            first_failures[signature].append(
                evidence_reference(run, first)
            )
        else:
            summary["first_failure"] = None

        failed_runs.append(summary)

        # Compare grouped failures rather than duplicate
        # simulator and UVM reports.
        for occurrence in run["failure_occurrences"]:
            signature = failure_signature(occurrence)

            failure_patterns[signature].append({
                "source_file": source,
                "seed": run.get("seed"),
                "timestamp_ns": occurrence["timestamp_ns"],
                "occurrence_id": occurrence["occurrence_id"],
                "evidence_ids": occurrence["evidence_ids"]
            })

        # Compare expected and observed packet fields.
        for event in run["events"]:
            for field, values in (
                event.get("field_differences") or {}
            ).items():

                key = (
                    field,
                    str(values["expected"]),
                    str(values["observed"])
                )

                mismatch_patterns[key].append(
                    evidence_reference(run, event)
                )

    def summarize_patterns(patterns):
        results = []

        for signature, evidence in patterns.items():
            sources = sorted({
                item["source_file"] for item in evidence
            })

            results.append({
                "signature": signature,
                "affected_runs": len(sources),
                "occurrences": len(evidence),
                "source_files": sources,
                "evidence_examples": evidence[:5]
            })

        return sorted(
            results,
            key=lambda item: (
                -item["affected_runs"],
                -item["occurrences"],
                str(item["signature"])
            )
        )

    first_patterns = summarize_patterns(first_failures)
    all_patterns = summarize_patterns(failure_patterns)

    common_first_failures = [
        pattern for pattern in first_patterns
        if statuses["FAIL"] > 1
        and pattern["affected_runs"] == statuses["FAIL"]
    ]

    recurring_failures = [
        pattern for pattern in all_patterns
        if pattern["affected_runs"] > 1
    ]

    unique_failures = [
        pattern for pattern in all_patterns
        if pattern["affected_runs"] == 1
    ]

    return {
        "regression_summary": {
            "total_runs": len(runs),
            "passed": statuses["PASS"],
            "failed": statuses["FAIL"],
            "unknown": statuses["UNKNOWN"]
        },
        "runs": runs,
        "failed_runs": failed_runs,
        "first_failure_patterns": first_patterns,
        "common_first_failures": common_first_failures,
        "recurring_failures": recurring_failures,
        "unique_failures": unique_failures,
        "packet_mismatch_patterns": summarize_patterns(
            mismatch_patterns
        )
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Analyze parsed simulation regression logs."
    )

    parser.add_argument("input_dir")
    parser.add_argument("--output", required=True)

    args = parser.parse_args()

    result = analyze_regression(args.input_dir)

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)

    output.write_text(json.dumps(result, indent=2))

    print(json.dumps(result["regression_summary"], indent=2))

    print("\nCommon first failures:")
    for pattern in result["common_first_failures"]:
        print(
            pattern["signature"],
            "- affected runs:",
            pattern["affected_runs"]
        )

    print("\nRecurring failure signatures:",
          len(result["recurring_failures"]))

    print("Unique failure signatures:",
          len(result["unique_failures"]))

    print("Packet mismatch patterns:",
          len(result["packet_mismatch_patterns"]))

    print("\nSaved output to", output)
