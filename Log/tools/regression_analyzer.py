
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


def analyze_extended_patterns(failed_data, evidence_limit=5,
                              sequence_length=3,
                              packet_window=10):
    """Compare chronological and transaction evidence across runs."""

    field_patterns = defaultdict(list)
    numerical_patterns = defaultdict(list)
    numerical_exact = defaultdict(list)
    sequence_patterns = defaultdict(list)
    prior_packet_patterns = defaultdict(list)
    prior_packet_sequences = defaultdict(list)

    run_contexts = []

    for run in failed_data:

        # 1. Generalized and numerical mismatch patterns
        for event in run["events"]:
            ref = evidence_reference(run, event)

            for field, values in (
                event.get("field_differences") or {}
            ).items():

                field_patterns[field].append({
                    **ref,
                    "expected": values["expected"],
                    "observed": values["observed"],
                    "packet_ids": event.get("packet_ids", [])
                })

            expected = event.get("expected")
            observed = event.get("observed")

            if expected is not None and observed is not None:
                category = failure_signature(event)

                record = {
                    **ref,
                    "expected": expected,
                    "observed": observed,
                    "message": event.get("raw_message")
                }

                numerical_patterns[category].append(record)

                numerical_exact[
                    (category, str(expected), str(observed))
                ].append(record)

        # 2. Group simultaneous failure occurrences
        timestamp_groups = defaultdict(list)

        for occurrence in run["failure_occurrences"]:
            timestamp = occurrence.get("timestamp_ns")

            if timestamp is not None:
                timestamp_groups[timestamp].append(occurrence)

        timeline = []

        for timestamp, occurrences in sorted(
            timestamp_groups.items()
        ):
            signatures = sorted({
                failure_signature(o)
                for o in occurrences
            })

            timeline.append({
                "timestamp_ns": timestamp,
                "signatures": signatures,
                "occurrence_ids": [
                    o["occurrence_id"] for o in occurrences
                ],
                "evidence_ids": sorted({
                    eid
                    for o in occurrences
                    for eid in o["evidence_ids"]
                })
            })

        # Discover consecutive failure sequences.
        for i in range(len(timeline) - sequence_length + 1):
            window = timeline[i:i + sequence_length]

            signature = tuple(
                tuple(group["signatures"])
                for group in window
            )

            sequence_patterns[signature].append({
                "source_file": run["source_file"],
                "seed": run.get("seed"),
                "start_ns": window[0]["timestamp_ns"],
                "end_ns": window[-1]["timestamp_ns"],
                "timeline": window
            })

        # 3. Find runtime packets preceding first failure
        first = (
            run.get("first_reported_failure")
            or run.get("first_failure")
        )

        context = {
            "source_file": run["source_file"],
            "seed": run.get("seed"),
            "first_failure": (
                evidence_reference(run, first)
                if first else None
            ),
            "initial_failure_timeline": timeline[:5],
            "prior_packets": [],
            "prior_transactions": []
        }

        if first and first.get("timestamp_ns") is not None:
            first_time = first["timestamp_ns"]
            first_line = first.get("line_number")

            def precedes_failure(item):
                timestamp = item.get("timestamp_ns")
                line = item.get("line_number")

                if timestamp is None:
                    return False

                if timestamp < first_time:
                    return True

                return (
                    timestamp == first_time
                    and line is not None
                    and first_line is not None
                    and line < first_line
                )

            packets = sorted(
                [
                    p for p in run["packets"]
                    if precedes_failure(p)
                ],
                key=lambda p: (
                    p["timestamp_ns"],
                    p.get("line_number") or 0
                )
            )[-packet_window:]

            packet_sequence = []

            for packet in packets:
                fields = packet.get("fields") or {}

                # Compare operation types, not exact data,
                # addresses or processor numbers.
                signature = (
                    packet.get("kind", "unknown"),
                    fields.get("request_type", ""),
                    fields.get("bus_req_type", ""),
                    fields.get("req_serviced_by", "")
                )

                record = {
                    **evidence_reference(run, packet),
                    "kind": packet.get("kind"),
                    "cpu_ids": packet.get("cpu_ids", []),
                    "addresses": packet.get("addresses", []),
                    "fields": fields,
                    "time_before_failure_ns": (
                        first_time - packet["timestamp_ns"]
                    )
                }

                context["prior_packets"].append(record)

                # Skip packets without an operation type
                # when constructing operation sequences.
                if signature[1] or signature[2]:
                    prior_packet_patterns[signature].append(
                        record
                    )
                    packet_sequence.append((signature, record))

            # Compare short sequences of packet operations.
            for i in range(
                len(packet_sequence) - sequence_length + 1
            ):
                window = packet_sequence[
                    i:i + sequence_length
                ]

                signature = tuple(
                    item[0] for item in window
                )

                prior_packet_sequences[signature].append({
                    "source_file": run["source_file"],
                    "seed": run.get("seed"),
                    "packets": [
                        item[1] for item in window
                    ]
                })

            # 4. Retrieve timestamped prior transaction evidence
            related = next(
                (
                    item for item in run["related_events"]
                    if item["error_id"] == first["evidence_id"]
                ),
                {}
            )

            transaction_ids = set(
                related.get("nearby_prior_transactions", [])
            )

            transaction_ids.update(
                item["transaction_id"]
                for item in related.get(
                    "related_transactions", []
                )
                if "transaction_id" in item
            )

            for transaction in run["transactions"]:
                if (
                    transaction["evidence_id"]
                    in transaction_ids
                    and precedes_failure(transaction)
                ):
                    context["prior_transactions"].append({
                        **evidence_reference(run, transaction),
                        "cpu_ids": transaction.get("cpu_ids", []),
                        "addresses": transaction.get(
                            "addresses", []
                        ),
                        "fields": transaction.get("fields", {}),
                        "message": transaction.get("raw_message")
                    })

        run_contexts.append(context)

    def summarize(patterns):
        results = []

        for signature, evidence in patterns.items():

            sources = sorted({
                item["source_file"] for item in evidence
            })

            examples = []
            represented = set()

            # Retain one representative example per run.
            for item in evidence:

                source = item["source_file"]

                if source not in represented:
                    examples.append(item)
                    represented.add(source)

            # Allow additional examples without excluding
            # affected runs in larger regressions.
            target_limit = max(evidence_limit, len(sources))

            for item in evidence:

                if len(examples) >= target_limit:
                    break

                if item not in examples:
                    examples.append(item)

            results.append({
                "signature": signature,
                "affected_runs": len(sources),
                "occurrences": len(evidence),
                "source_files": sources,
                "evidence_examples": examples
            })

        return sorted(
            results,
            key=lambda item: (
                -item["affected_runs"],
                -item["occurrences"],
                str(item["signature"])
            )
        )

    return {
        "generalized_packet_mismatches": summarize(
            field_patterns
        ),
        "numerical_mismatch_patterns": summarize(
            numerical_patterns
        ),
        "exact_numerical_mismatches": summarize(
            numerical_exact
        ),
        "recurring_failure_sequences": [
            p for p in summarize(sequence_patterns)
            if p["affected_runs"] > 1
        ],
        "prior_packet_patterns": summarize(
            prior_packet_patterns
        ),
        "recurring_prior_packet_sequences": [
            p for p in summarize(prior_packet_sequences)
            if p["affected_runs"] > 1
        ],
        "first_failure_contexts": run_contexts
    }

def analyze_regression(output_dir):
    """Compare structured parser outputs across simulation runs."""

    paths = sorted(Path(output_dir).glob("*.json"))

    if not paths:
        raise ValueError("No parsed JSON files found.")

    statuses = Counter()
    runs = []
    failed_runs = []
    failed_data = []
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
        failed_data.append(run)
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

            examples = []
            represented = set()

            # Retain at least one example from every
            # affected simulation run.
            for item in evidence:

                source = item["source_file"]

                if source not in represented:
                    examples.append(item)
                    represented.add(source)

            # Retain additional examples up to the
            # original allowance of five when possible.
            example_limit = max(5, len(sources))

            for item in evidence:

                if len(examples) >= example_limit:
                    break

                if item not in examples:
                    examples.append(item)

            results.append({
                "signature": signature,
                "affected_runs": len(sources),
                "occurrences": len(evidence),
                "source_files": sources,
                "evidence_examples": examples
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
            **analyze_extended_patterns(failed_data),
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
