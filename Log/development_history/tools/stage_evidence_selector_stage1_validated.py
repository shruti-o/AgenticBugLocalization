from copy import deepcopy


def select_triage_evidence(compact_evidence):
    """
    Select evidence relevant to initial failure triage.

    Input evidence must already use compact run identifiers.
    The original evidence is not modified.
    """

    required_fields = {
        "regression_summary",
        "failed_runs",
        "first_failure_contexts",
        "patterns"
    }

    missing_fields = (
        required_fields - set(compact_evidence)
    )

    if missing_fields:
        raise ValueError(
            f"Missing evidence fields: "
            f"{sorted(missing_fields)}"
        )

    triage_patterns = {}

    pattern_categories = [
        "recurring_failures",
        "unique_failures",
        "recurring_failure_sequences"
    ]

    for category in pattern_categories:

        if category in compact_evidence["patterns"]:

            triage_patterns[category] = deepcopy(
                compact_evidence["patterns"][category]
            )

    failure_contexts = []

    for context in compact_evidence[
        "first_failure_contexts"
    ]:

        selected_context = {
            key: deepcopy(context[key])
            for key in [
                "source_file",
                "seed",
                "first_failure",
                "initial_failure_timeline"
            ]
            if key in context
        }

        failure_contexts.append(selected_context)

    return {
        "scope": "simulation_log_failure_triage",

        "regression_summary": deepcopy(
            compact_evidence["regression_summary"]
        ),

        "failed_runs": deepcopy(
            compact_evidence["failed_runs"]
        ),

        "common_first_failures": deepcopy(
            compact_evidence.get(
                "common_first_failures", []
            )
        ),

        "first_failure_contexts": failure_contexts,

        "patterns": triage_patterns,

        "selection_metadata": deepcopy(
            compact_evidence.get(
                "selection_metadata", {}
            )
        ),

        "limitations": [
            "The first reported failure may not be "
            "the original fault.",

            "Temporal ordering does not establish "
            "causation.",

            "This is a selected subset of log evidence."
        ]
    }