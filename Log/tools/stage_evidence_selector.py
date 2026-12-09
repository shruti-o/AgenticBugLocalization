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

def select_investigation_evidence(
    compact_evidence,
    stage1_findings
):
    """
    Select log evidence relevant to detailed mismatch
    and transaction investigation.

    Evidence and Stage 1 findings must use compact
    run identifiers.

    Original inputs are not modified.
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

    investigation_patterns = {}

    pattern_categories = [
        "generalized_packet_mismatches",
        "numerical_mismatch_patterns",
        "exact_numerical_mismatches",
        "packet_mismatch_patterns",
        "recurring_prior_packet_sequences",
        "prior_packet_patterns"
    ]

    for category in pattern_categories:

        if category in compact_evidence["patterns"]:

            investigation_patterns[category] = deepcopy(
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
                "prior_packets",
                "prior_transactions"
            ]
            if key in context
        }

        failure_contexts.append(selected_context)

    return {
        "scope": (
            "simulation_log_detailed_investigation"
        ),

        "regression_summary": deepcopy(
            compact_evidence["regression_summary"]
        ),

        "failed_runs": deepcopy(
            compact_evidence["failed_runs"]
        ),

        "stage1_findings": deepcopy(
            stage1_findings
        ),

        "first_failure_contexts": failure_contexts,

        "patterns": investigation_patterns,

        "selection_metadata": deepcopy(
            compact_evidence.get(
                "selection_metadata", {}
            )
        ),

        "limitations": [
            "Stage 1 findings provide context and "
            "are not independent log evidence.",

            "Earlier transactions are not necessarily "
            "causally related to failures.",

            "Selected packets may not be consecutive "
            "in the original simulation log.",

            "Passing-run transaction behavior is "
            "not provided for comparison.",

            "This is a selected subset of log evidence."
        ]
    }
def select_mismatch_evidence(investigation):
    """
    Select only evidence needed for mismatch analysis.
    """

    categories = {
        "generalized_packet_mismatches",
        "numerical_mismatch_patterns",
        "exact_numerical_mismatches",
        "packet_mismatch_patterns"
    }

    return {
        "scope": "simulation_log_mismatch_analysis",

        "regression_summary": deepcopy(
            investigation["regression_summary"]
        ),

        "failed_runs": deepcopy(
            investigation["failed_runs"]
        ),

        "patterns": {
            key: deepcopy(value)
            for key, value in
            investigation["patterns"].items()
            if key in categories
        },

        "limitations": [
            "Only selected mismatch evidence is provided.",
            "Mismatch observations do not establish "
            "the underlying cause."
        ]
    }


def select_transaction_evidence(investigation):
    """
    Select only evidence needed for transaction analysis.
    """

    categories = {
        "recurring_prior_packet_sequences",
        "prior_packet_patterns"
    }

    return {
        "scope": "simulation_log_transaction_investigation",

        "regression_summary": deepcopy(
            investigation["regression_summary"]
        ),

        "failed_runs": deepcopy(
            investigation["failed_runs"]
        ),

        "first_failure_contexts": deepcopy(
            investigation["first_failure_contexts"]
        ),

        "patterns": {
            key: deepcopy(value)
            for key, value in
            investigation["patterns"].items()
            if key in categories
        },

        "limitations": [
            "Selected packets may not be consecutive.",
            "Earlier transactions are not necessarily "
            "causally related to failures.",
            "Passing-run transaction evidence is "
            "not provided.",
            "Separate transaction records may have "
            "been omitted during evidence selection."
        ]
    }

def select_planning_evidence(
compact_evidence,
stage1_findings,
stage2a_findings,
    stage2b_findings
):
    """
    Select evidence for identifying investigation gaps
    and generating targeted evidence requests.

    All inputs must use compact run identifiers.
    """

    failure_anchors = []

    for context in compact_evidence[
        "first_failure_contexts"
    ]:

        failure_anchors.append({
            key: deepcopy(context[key])
            for key in [
                "source_file",
                "seed",
                "first_failure"
            ]
            if key in context
        })

    return {
        "scope": "simulation_log_evidence_planning",

        "regression_summary": deepcopy(
            compact_evidence["regression_summary"]
        ),

        "failed_runs": deepcopy(
            compact_evidence["failed_runs"]
        ),

        "first_failure_anchors": failure_anchors,

        "stage1_findings": deepcopy(
            stage1_findings
        ),

        "stage2a_findings": deepcopy(
            stage2a_findings
        ),

        "stage2b_findings": deepcopy(
            stage2b_findings
        ),

        "selection_metadata": deepcopy(
            compact_evidence.get(
                "selection_metadata",
                {}
            )
        ),

        "limitations": [
            "Previous LLM findings are investigation "
            "context, not independently verified facts.",

            "The first reported failure may not be "
            "the original fault.",

            "Only selected simulation log evidence "
            "was investigated.",

            "Passing-run transaction behavior was "
            "not provided for comparison.",

            "RTL and waveform analysis are outside "
            "the Log Agent's responsibilities."
        ]
    }