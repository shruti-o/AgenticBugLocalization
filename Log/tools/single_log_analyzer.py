import json
from pathlib import Path
from collections import defaultdict, Counter

from tools.log_parser_final import parse_log


def failure_signature(event):
    """Identify failures using their extracted signatures."""

    assertion = event.get("assertion_name")

    if assertion:
        return "assertion:" + assertion.split(".")[-1]

    return event.get("failure_type") or "unknown"


def evidence_record(run, event):
    """Preserve original evidence and its source location."""

    return {
        **event,
        "source_file": run["source_file"],
        "seed": run.get("seed")
    }


def extract_failure_timeline(run):
    """Group simultaneous failures chronologically."""

    groups = defaultdict(list)

    for occurrence in run["failure_occurrences"]:
        timestamp = occurrence.get("timestamp_ns")

        if timestamp is not None:
            groups[timestamp].append(occurrence)

    timeline = []

    for timestamp, occurrences in sorted(groups.items()):
        timeline.append({
            "timestamp_ns": timestamp,
            "signatures": sorted({
                failure_signature(o)
                for o in occurrences
            }),
            "occurrence_ids": [
                o["occurrence_id"]
                for o in occurrences
            ],
            "evidence_ids": sorted({
                eid
                for o in occurrences
                for eid in o["evidence_ids"]
            }),
            "source_file": run["source_file"]
        })

    return timeline


def extract_failure_patterns(run):
    """Identify repeated failures within one simulation."""

    patterns = defaultdict(list)

    event_index = {
        event["evidence_id"]: event
        for event in run["events"]
    }

    for occurrence in run["failure_occurrences"]:

        signature = failure_signature(occurrence)

        records = [
            evidence_record(run, event_index[eid])
            for eid in occurrence["evidence_ids"]
            if eid in event_index
        ]

        patterns[signature].append({
            **occurrence,
            "source_file": run["source_file"],
            "reports": records
        })

    results = []

    for signature, occurrences in patterns.items():

        timestamps = sorted(
            o["timestamp_ns"]
            for o in occurrences
            if o["timestamp_ns"] is not None
        )

        results.append({
            "signature": signature,
            "count": len(occurrences),
            "first_timestamp_ns": (
                timestamps[0] if timestamps else None
            ),
            "last_timestamp_ns": (
                timestamps[-1] if timestamps else None
            ),
            "occurrences": occurrences
        })

    results.sort(
        key=lambda item: (
            -item["count"],
            item["signature"]
        )
    )

    return {
        "recurring_failures": [
            p for p in results if p["count"] > 1
        ],
        "unique_failures": [
            p for p in results if p["count"] == 1
        ]
    }


def extract_recurring_sequences(
    timeline,
    sequence_length=3
):
    """Find repeated chronological failure sequences."""

    if sequence_length < 2:
        raise ValueError(
            "Sequence length must be at least two."
        )

    sequences = defaultdict(list)

    for i in range(
        len(timeline) - sequence_length + 1
    ):

        window = timeline[i:i + sequence_length]

        signature = tuple(
            tuple(group["signatures"])
            for group in window
        )

        sequences[signature].append({
            "start_timestamp_ns": (
                window[0]["timestamp_ns"]
            ),
            "end_timestamp_ns": (
                window[-1]["timestamp_ns"]
            ),
            "timeline": window
        })

    results = []

    for signature, occurrences in sequences.items():

        if len(occurrences) < 2:
            continue

        results.append({
            "signature": signature,
            "count": len(occurrences),
            "occurrences": occurrences
        })

    return sorted(
        results,
        key=lambda item: (
            -item["count"],
            str(item["signature"])
        )
    )


def extract_mismatches(run):
    """Preserve explicitly reported mismatch evidence."""

    mismatches = []

    for event in run["events"]:

        expected = event.get("expected")
        observed = event.get("observed")

        explicit_mismatch = (
            expected is not None
            and observed is not None
            and expected != observed
        )

        packet_mismatch = bool(
            event.get("field_differences")
        )

        activity_mismatch = (
            event.get("failure_type") in {
                "missing_bus_activity",
                "additional_bus_activity",
                "bus_activity_mismatch"
            }
        )

        if (
            explicit_mismatch
            or packet_mismatch
            or activity_mismatch
        ):
            mismatches.append(
                evidence_record(run, event)
            )

    return mismatches


def extract_first_failure_context(run, first):
    """Retrieve activity preceding the initial failure."""

    context = {
        "prior_packets": [],
        "prior_transactions": [],
        "related_events": {}
    }

    if not first:
        return context

    first_time = first.get("timestamp_ns")
    first_line = first.get("line_number")

    if first_time is None or first_line is None:
        return context

    def precedes_failure(item):

        timestamp = item.get("timestamp_ns")
        line = item.get("line_number")

        if timestamp is None or line is None:
            return False

        return (
            timestamp <= first_time
            and line < first_line
        )

    for source_key, destination_key in [
        ("packets", "prior_packets"),
        ("transactions", "prior_transactions")
    ]:

        for item in run[source_key]:

            if precedes_failure(item):

                record = evidence_record(run, item)

                record["time_before_failure_ns"] = (
                    first_time - item["timestamp_ns"]
                )

                context[destination_key].append(
                    record
                )

        context[destination_key].sort(
            key=lambda item: (
                item["timestamp_ns"],
                item["line_number"]
            )
        )

    context["related_events"] = next(
        (
            item
            for item in run["related_events"]
            if item["error_id"] == first["evidence_id"]
        ),
        {}
    )

    return context


def analyze_single_log(log_path):
    """Perform deterministic analysis of one simulation."""

    run = parse_log(log_path)

    first = (
        run.get("first_reported_failure")
        or run.get("first_failure")
    )

    timeline = extract_failure_timeline(run)

    patterns = extract_failure_patterns(run)

    severity_counts = Counter(
        event["error_type"]
        for event in run["events"]
    )

    status = run.get("test_status")

    if status not in ("PASS", "FAIL"):
        status = "UNKNOWN"

    return {
        "scope": "single_simulation_log",
        "simulation": {
            "source_file": run["source_file"],
            "tests_observed": run["tests_observed"],
            "seed": run["seed"],
            "status": status,
            "error_events": len(run["events"]),
            "severity_counts": dict(severity_counts),
            "failure_occurrences": len(
                run["failure_occurrences"]
            ),
            "packet_count": len(run["packets"]),
            "transaction_count": len(
                run["transactions"]
            ),
            "timestamp_unit_assumption": run.get(
                "timestamp_unit_assumption"
            )
        },
        "first_failure": (
            {
                **evidence_record(run, first),
                "signature": failure_signature(first)
            }
            if first else None
        ),
        "failure_timeline": timeline,
        "recurring_failures": patterns[
            "recurring_failures"
        ],
        "unique_failures": patterns[
            "unique_failures"
        ],
        "recurring_failure_sequences":
            extract_recurring_sequences(timeline),
        "reported_mismatches":
            extract_mismatches(run),
        "first_failure_context":
            extract_first_failure_context(run, first),
        "evidence_catalog": {
            "events": [
                evidence_record(run, event)
                for event in run["events"]
            ],
            "packets": [
                evidence_record(run, packet)
                for packet in run["packets"]
            ],
            "transactions": [
                evidence_record(run, transaction)
                for transaction in run["transactions"]
            ],
            "miscompares": [
                evidence_record(run, report)
                for report in run["miscompares"]
            ]
        }
    }


if __name__ == "__main__":

    import argparse

    parser = argparse.ArgumentParser(
        description="Analyze one simulation log."
    )

    parser.add_argument("log_file")
    parser.add_argument("--output", required=True)

    args = parser.parse_args()

    result = analyze_single_log(args.log_file)

    output = Path(args.output)
    output.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    output.write_text(
        json.dumps(result, indent=2),
        encoding="utf-8"
    )

    print("\nSINGLE-LOG ANALYSIS")
    print("-" * 50)

    print(json.dumps(
        result["simulation"],
        indent=2
    ))

    first = result["first_failure"]

    if first:
        print("\nFirst failure:")
        print(first["signature"])
        print("Timestamp:", first["timestamp_ns"])
        print("Message:", first["raw_message"])

    print("\nRecurring failures:")

    for pattern in result["recurring_failures"]:
        print(
            pattern["signature"],
            "- count:",
            pattern["count"]
        )

    print("\nUnique failures:")

    for pattern in result["unique_failures"]:
        print(
            pattern["signature"],
            "- count:",
            pattern["count"]
        )

    print(
        "\nRecurring failure sequences:",
        len(result["recurring_failure_sequences"])
    )

    print(
        "Reported mismatches:",
        len(result["reported_mismatches"])
    )

    print(
        "Prior packets:",
        len(
            result["first_failure_context"]
            ["prior_packets"]
        )
    )

    print(
        "Prior transactions:",
        len(
            result["first_failure_context"]
            ["prior_transactions"]
        )
    )

    print("\nSaved output to:", output)