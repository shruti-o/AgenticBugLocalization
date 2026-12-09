
import json
from pathlib import Path



def compact_pattern(pattern, example_limit=2):
    """
    Preserve deterministic pattern statistics and prioritize
    representative evidence from every affected run.

    Additional examples are included when space permits.
    """

    examples = pattern.get("evidence_examples", [])
    source_files = pattern["source_files"]

    selected_examples = []
    represented_runs = set()
    selected_indices = set()

    # Prioritize one representative example per source file.
    for index, example in enumerate(examples):

        source = example.get("source_file")

        if source in source_files and source not in represented_runs:

            selected_examples.append(example)
            represented_runs.add(source)
            selected_indices.add(index)

    # Preserve the original minimum example allowance.
    target_count = max(example_limit, len(selected_examples))

    for index, example in enumerate(examples):

        if len(selected_examples) >= target_count:
            break

        if index not in selected_indices:

            selected_examples.append(example)
            selected_indices.add(index)

    return {
        "signature": pattern["signature"],
        "affected_runs": pattern["affected_runs"],
        "occurrences": pattern["occurrences"],
        "source_files": source_files,
        "evidence_examples": selected_examples
    }



def compact_packet(packet):
    """Preserve structured packet evidence."""

    return {
        key: packet[key]
        for key in [
            "source_file",
            "evidence_id",
            "line_number",
            "timestamp_ns",
            "time_before_failure_ns",
            "kind",
            "cpu_ids",
            "addresses",
            "fields"
        ]
        if key in packet
    }


def select_evidence(summary, max_bytes=30 * 1024):
    """Select initial log evidence within a size budget."""

    def size_bytes(data):
        return len(
            json.dumps(
                data, separators=(",", ":"),
                ensure_ascii=False
            ).encode("utf-8")
        )

    # Required evidence: never silently discard this.
    selected = {
        "scope": "simulation_log_evidence_only",
        "regression_summary": summary["regression_summary"],
        "failed_runs": summary["failed_runs"],
        "common_first_failures": [
            compact_pattern(p, example_limit=5)
            for p in summary["common_first_failures"]
        ],
        "first_failure_contexts": [],
        "patterns": {},
        "selection_metadata": {
            "max_bytes": max_bytes,
            "omitted_counts": {},
            "limitations": [
                "First reported failure is not necessarily "
                "the root cause.",
                "Chronological proximity does not establish "
                "causation.",
                "Recurring activity may be normal behavior.",
                "Missing selected evidence does not establish "
                "absence from the original log."
            ]
        }
    }

    # Preserve initial context for every failing run.
    for context in summary["first_failure_contexts"]:
        selected["first_failure_contexts"].append({
            "source_file": context["source_file"],
            "seed": context["seed"],
            "first_failure": context["first_failure"],
            "initial_failure_timeline":
                context["initial_failure_timeline"],
            "prior_packets": [],
            "prior_transactions": []
        })

    # Prioritize patterns relevant to initial triage.
    categories = [
        "recurring_failure_sequences",
        "recurring_failures",
        "unique_failures",
        "generalized_packet_mismatches",
        "numerical_mismatch_patterns",
        "exact_numerical_mismatches",
        "recurring_prior_packet_sequences",
        "prior_packet_patterns",
        "packet_mismatch_patterns"
    ]

    omitted = selected["selection_metadata"]["omitted_counts"]

    for category in categories:
        selected["patterns"][category] = []
        omitted[category] = len(summary.get(category, []))

    omitted["prior_packets"] = sum(
        len(c["prior_packets"])
        for c in summary["first_failure_contexts"]
    )

    omitted["prior_transactions"] = sum(
        len(c["prior_transactions"])
        for c in summary["first_failure_contexts"]
    )

    if size_bytes(selected) > max_bytes:
        raise ValueError(
            "Required evidence exceeds the size budget. "
            "Increase the budget or analyze smaller batches."
        )

    def try_add(destination, item, category):
        """Add evidence only when it fits the budget."""

        destination.append(item)
        omitted[category] -= 1

        if size_bytes(selected) > max_bytes:
            destination.pop()
            omitted[category] += 1
            return False

        return True

    # Select packets across runs in round-robin order,
    # starting with those closest to the first failure.
    contexts = summary["first_failure_contexts"]

    packet_lists = [
        list(reversed(c["prior_packets"]))
        for c in contexts
    ]

    # Initially reserve context for up to three packets
    # from each failing run.
    for rank in range(3):
        for i, packets in enumerate(packet_lists):
            if rank < len(packets):
                try_add(
                    selected["first_failure_contexts"][i]
                    ["prior_packets"],
                    compact_packet(packets[rank]),
                    "prior_packets"
                )

    # Select patterns across categories rather than
    # allowing one category to consume the entire budget.
    max_patterns = max(
        (len(summary.get(c, [])) for c in categories),
        default=0
    )

    for rank in range(max_patterns):
        for category in categories:
            patterns = summary.get(category, [])

            if rank < len(patterns):
                try_add(
                    selected["patterns"][category],
                    compact_pattern(patterns[rank]),
                    category
                )

    # Include additional packets if space remains.
    max_packets = max(
        (len(p) for p in packet_lists),
        default=0
    )

    for rank in range(3, max_packets):
        for i, packets in enumerate(packet_lists):
            if rank < len(packets):
                try_add(
                    selected["first_failure_contexts"][i]
                    ["prior_packets"],
                    compact_packet(packets[rank]),
                    "prior_packets"
                )

    # Include timestamped transaction evidence.
    transaction_lists = [
        sorted(
            c["prior_transactions"],
            key=lambda t: (
                t["timestamp_ns"],
                t.get("line_number") or 0
            ),
            reverse=True
        )
        for c in contexts
    ]

    max_transactions = max(
        (len(t) for t in transaction_lists),
        default=0
    )

    for rank in range(max_transactions):
        for i, transactions in enumerate(transaction_lists):
            if rank < len(transactions):
                try_add(
                    selected["first_failure_contexts"][i]
                    ["prior_transactions"],
                    transactions[rank],
                    "prior_transactions"
                )

    # Restore chronological order for interpretation.
    for context in selected["first_failure_contexts"]:
        for key in ["prior_packets", "prior_transactions"]:
            context[key].sort(
                key=lambda item: (
                    item["timestamp_ns"],
                    item.get("line_number") or 0
                )
            )

    return selected


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Select compact regression evidence."
    )

    parser.add_argument("input_file")
    parser.add_argument("--output", required=True)
    parser.add_argument("--max-kb", type=float, default=30)

    args = parser.parse_args()

    source = Path(args.input_file)
    summary = json.loads(source.read_text())

    selected = select_evidence(
        summary,
        max_bytes=int(args.max_kb * 1024)
    )

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)

    serialized = json.dumps(
        selected,
        separators=(",", ":"),
        ensure_ascii=False
    )

    output.write_text(serialized, encoding="utf-8")

    original_size = source.stat().st_size
    selected_size = output.stat().st_size

    print("EVIDENCE SELECTION RESULTS")
    print("-" * 50)

    print(f"Original summary: {original_size / 1024:.2f} KB")
    print(f"Selected evidence: {selected_size / 1024:.2f} KB")

    print(
        f"Reduction: "
        f"{100 * (1 - selected_size / original_size):.2f}%"
    )

    print("\nSelected patterns:")

    for category, patterns in selected["patterns"].items():
        print(f"  {category}: {len(patterns)}")

    print("\nFirst failure contexts:")

    for context in selected["first_failure_contexts"]:
        print(Path(context["source_file"]).name)
        print("  Packets:", len(context["prior_packets"]))
        print("  Transactions:",
              len(context["prior_transactions"]))

    print("\nOmitted evidence counts:")

    for category, count in selected[
        "selection_metadata"
    ]["omitted_counts"].items():
        print(f"  {category}: {count}")

    print("\nSaved output to", output)
