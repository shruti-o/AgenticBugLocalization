
import argparse
import json
from pathlib import Path


def size_bytes(data):
    return len(
        json.dumps(data, separators=(",", ":"))
        .encode("utf-8")
    )


def select_evidence(summary, max_kb=30):
    budget = int(max_kb * 1024)

    catalog = {
        record["evidence_id"]: record
        for records in summary["evidence_catalog"].values()
        for record in records
        if "evidence_id" in record
    }

    selected = {
        "scope": "single_simulation_log",
        "simulation": summary["simulation"],
        "first_failure": summary["first_failure"],
        "failure_timeline": [],
        "recurring_failures": [],
        "unique_failures": [],
        "recurring_failure_sequences": [],
        "reported_mismatches": [],
        "first_failure_context": {
            "prior_packet_ids": [],
            "prior_transaction_ids": []
        },
        "evidence_catalog": {},
        "selection_metadata": {
            "budget_bytes": budget
        }
    }

    def compact_record(record):
        return {
            key: value
            for key, value in record.items()
            if value is not None
            and value != []
            and value != {}
            and key != "context"
        }

    def add_item(target, item, evidence_ids):
        pending = list(dict.fromkeys(evidence_ids))
        records = {}

        while pending:
            evidence_id = pending.pop(0)

            if evidence_id in records:
                continue

            if evidence_id in selected["evidence_catalog"]:
                continue

            if evidence_id not in catalog:
                raise ValueError(
                    f"Unknown evidence ID: {evidence_id}"
                )

            record = catalog[evidence_id]
            records[evidence_id] = compact_record(record)

            pending.extend(record.get("packet_ids", []))

        target.append(item)
        selected["evidence_catalog"].update(records)

        # Reserve space for final selection metadata.
        if size_bytes(selected) > budget - 3072:
            target.pop()

            for evidence_id in records:
                selected["evidence_catalog"].pop(evidence_id)

            return False

        return True

    # 1. Preserve the initial failure and accompanying reports.
    timeline = summary["failure_timeline"]

    if timeline:
        success = add_item(
            selected["failure_timeline"],
            timeline[0],
            timeline[0]["evidence_ids"]
        )

        if not success:
            raise ValueError("Initial failure exceeds budget")

    # 2. Preserve failure signatures and exact counts.
    for category in ["recurring_failures", "unique_failures"]:
        for pattern in summary[category]:
            item = {
                key: value
                for key, value in pattern.items()
                if key != "occurrences"
            }

            item["examples"] = []

            selected[category].append(item)

            if pattern["occurrences"]:
                occurrence = pattern["occurrences"][0]

                example = {
                    key: value
                    for key, value in occurrence.items()
                    if key != "reports"
                }

                add_item(
                    item["examples"],
                    example,
                    occurrence["evidence_ids"]
                )
    # 5. Prioritize activity closest to the first failure.
    context = summary["first_failure_context"]

    packets = sorted(
        context["prior_packets"],
        key=lambda record: record["timestamp_ns"],
        reverse=True
    )

    transactions = sorted(
        context["prior_transactions"],
        key=lambda record: record["timestamp_ns"],
        reverse=True
    )

    # Alternate packet and transaction selection.
    for i in range(max(len(packets), len(transactions))):
        if i < len(packets):
            evidence_id = packets[i]["evidence_id"]

            add_item(
                selected["first_failure_context"]["prior_packet_ids"],
                evidence_id,
                [evidence_id]
            )

        if i < len(transactions):
            evidence_id = transactions[i]["evidence_id"]

            add_item(
                selected["first_failure_context"]["prior_transaction_ids"],
                evidence_id,
                [evidence_id]
            )

    # 3. Preserve reported mismatches and linked packets.
    for mismatch in summary["reported_mismatches"]:
        add_item(
            selected["reported_mismatches"],
            {
                "evidence_id": mismatch["evidence_id"],
                "timestamp_ns": mismatch["timestamp_ns"],
                "failure_type": mismatch["failure_type"]
            },
            [mismatch["evidence_id"]]
            + mismatch.get("packet_ids", [])
        )

    # 4. Preserve recurring chronological sequences.
    for pattern in summary["recurring_failure_sequences"]:
        item = {
            "signature": pattern["signature"],
            "count": pattern["count"],
            "examples": []
        }

        selected["recurring_failure_sequences"].append(item)

        for occurrence in pattern["occurrences"][:1]:
            evidence_ids = [
                evidence_id
                for event in occurrence["timeline"]
                for evidence_id in event["evidence_ids"]
            ]

            add_item(
                item["examples"],
                occurrence,
                evidence_ids
            )

    

    # 6. Include additional chronological failure events.
    for event in timeline[1:]:
        add_item(
            selected["failure_timeline"],
            event,
            event["evidence_ids"]
        )

    # Restore chronological ordering of selected prior activity.
    for key in ["prior_packet_ids", "prior_transaction_ids"]:
        selected["first_failure_context"][key].sort(
            key=lambda evidence_id:
                catalog[evidence_id]["timestamp_ns"]
        )

    # 7. Document available, selected, and omitted evidence.
    counts = {
        "failure_timeline": (
            len(timeline),
            len(selected["failure_timeline"])
        ),
        "reported_mismatches": (
            len(summary["reported_mismatches"]),
            len(selected["reported_mismatches"])
        ),
        "prior_packets": (
            len(packets),
            len(selected["first_failure_context"]["prior_packet_ids"])
        ),
        "prior_transactions": (
            len(transactions),
            len(selected["first_failure_context"]["prior_transaction_ids"])
        ),
        "catalog_records": (
            len(catalog),
            len(selected["evidence_catalog"])
        )
    }

    selected["selection_metadata"]["counts"] = {
        key: {
            "available": available,
            "selected": included,
            "omitted": available - included
        }
        for key, (available, included) in counts.items()
    }

    selected["selection_metadata"]["limitations"] = [
        "Selected evidence is not the complete simulation log.",
        "Pattern counts describe the full parsed log.",
        "Pattern examples are representative, not exhaustive.",
        "Chronological relationships do not establish causation.",
        "Transaction records may describe overlapping activity."
    ]

    final_size = size_bytes(selected)

    if final_size > budget:
        raise ValueError(
            f"Selected evidence exceeds byte budget: "
            f"{final_size / 1024:.2f} KiB "
            f"(limit: {budget / 1024:.2f} KiB)"
        )

    return selected


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument("summary")
    parser.add_argument("--output", required=True)
    parser.add_argument("--max-kb", type=float, default=30)

    args = parser.parse_args()

    with open(args.summary) as f:
        summary = json.load(f)

    selected = select_evidence(summary, args.max_kb)

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)

    with output.open("w") as f:
        json.dump(selected, f, separators=(",", ":"))

    original_size = Path(args.summary).stat().st_size
    selected_size = output.stat().st_size

    print("\nSINGLE-LOG EVIDENCE SELECTION")
    print("-" * 50)

    print(f"Original summary: {original_size / 1024:.2f} KiB")
    print(f"Selected evidence: {selected_size / 1024:.2f} KiB")

    reduction = 100 * (1 - selected_size / original_size)
    print(f"Size reduction: {reduction:.2f}%")

    print("\nEvidence coverage:")

    for key, counts in selected["selection_metadata"]["counts"].items():
        print(
            f"{key}: "
            f"{counts['selected']}/{counts['available']} selected"
        )

    print(f"\nSaved output to: {output}")


if __name__ == "__main__":
    main()
