
from copy import deepcopy


# ============================================================
# RUN IDENTIFIER MAPPING
# ============================================================

def build_run_mapping(selected_evidence):
    """
    Assign short identifiers to failing simulation runs.

    Identifiers are generated dynamically for each regression.
    """

    source_files = sorted(
        run["source_file"]
        for run in selected_evidence["failed_runs"]
    )

    if len(source_files) != len(set(source_files)):
        raise ValueError("Duplicate source files in failed runs.")

    source_to_run = {
        source: f"RUN-{index:03d}"
        for index, source in enumerate(source_files, start=1)
    }

    run_to_source = {
        run_id: source
        for source, run_id in source_to_run.items()
    }

    return source_to_run, run_to_source


# ============================================================
# COMPACT EVIDENCE FOR LLM
# ============================================================

def compact_evidence(selected_evidence, source_to_run):
    """
    Replace source file identifiers with short run IDs.

    Preserve the original evidence without modification.
    """

    def walk(node):

        if isinstance(node, dict):

            result = {}

            for key, value in node.items():

                if key == "source_file" and isinstance(value, str):

                    result[key] = source_to_run.get(
                        value, value
                    )

                elif key in ("source_files", "affected_runs"):

                    if isinstance(value, list):

                        result[key] = [
                            source_to_run.get(item, item)
                            if isinstance(item, str)
                            else walk(item)
                            for item in value
                        ]

                    else:
                        result[key] = walk(value)

                else:
                    result[key] = walk(value)

            return result

        if isinstance(node, list):
            return [walk(item) for item in node]

        return node

    compact = walk(deepcopy(selected_evidence))

    return compact


# ============================================================
# RESTORE ORIGINAL SOURCE FILE IDENTIFIERS
# ============================================================

def restore_source_files(reasoning_response, run_to_source):
    """
    Translate LLM-generated run IDs into original file paths.

    Reject unknown run identifiers instead of guessing.
    """

    def resolve(identifier):

        if identifier not in run_to_source:
            raise ValueError(
                f"Unknown run identifier: {identifier}"
            )

        return run_to_source[identifier]

    def walk(node):

        if isinstance(node, dict):

            result = {}

            for key, value in node.items():

                if key == "source_file" and isinstance(value, str):

                    result[key] = resolve(value)

                elif key in ("source_files", "affected_runs"):

                    if isinstance(value, list):

                        result[key] = [
                            resolve(item)
                            for item in value
                        ]

                    else:
                        result[key] = walk(value)

                else:
                    result[key] = walk(value)

            return result

        if isinstance(node, list):
            return [walk(item) for item in node]

        return node

    return walk(deepcopy(reasoning_response))


# ============================================================
# DETERMINISTIC REGRESSION ASSESSMENT
# ============================================================

def build_regression_assessment(selected_evidence):
    """
    Construct factual regression information directly
    from deterministic evidence.
    """

    summary = selected_evidence["regression_summary"]

    failing_runs = []

    for run in selected_evidence["failed_runs"]:

        first_failure = run.get("first_failure") or {}

        first_reference = (
            first_failure.get("evidence") or {}
        )

        evidence_refs = []

        if first_reference.get("evidence_id"):

            evidence_refs.append({
                "source_file": first_reference["source_file"],
                "evidence_id": first_reference["evidence_id"]
            })

        failing_runs.append({
            "source_file": run["source_file"],
            "seed": run.get("seed"),

            "first_failure_timestamp_ns":
                first_reference.get("timestamp_ns"),

            "first_failure_signature":
                first_failure.get("signature"),

            "reported_error_count":
                run.get("error_events"),

            "grouped_failure_count":
                run.get("failure_occurrences"),

            "evidence_refs": evidence_refs
        })

    return {
        "total_runs": summary["total_runs"],
        "passed_runs": summary["passed"],
        "failed_runs": summary["failed"],
        "unknown_runs": summary["unknown"],

        "failing_runs": failing_runs,

        "summary": (
            f"Of {summary['total_runs']} simulation runs, "
            f"{summary['passed']} passed, "
            f"{summary['failed']} failed, and "
            f"{summary['unknown']} had unknown outcomes."
        )
    }


# ============================================================
# ASSEMBLE FINAL LOG AGENT RESPONSE
# ============================================================

def assemble_log_response(
    reasoning_response,
    selected_evidence,
    run_to_source
):
    """
    Combine deterministic regression facts with
    nondeterministic diagnostic reasoning.
    """

    restored_reasoning = restore_source_files(
        reasoning_response,
        run_to_source
    )

    if "regression_assessment" in restored_reasoning:
        raise ValueError(
            "Reasoning response contains unexpected "
            "regression assessment."
        )

    return {
        "regression_assessment":
            build_regression_assessment(selected_evidence),

        **restored_reasoning
    }
