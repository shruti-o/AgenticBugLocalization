

import json
from pathlib import Path

from tools.log_parser_final import parse_log

from llm.client import LLMClient

from prompts.log_agent_prompt import (
    LOG_AGENT_SYSTEM_PROMPT
)

from schemas.log_analysis import (
    LogAnalysisResponse
)

from validation_errorHandling.response_validator import (
    validate_log_response
)

from validation_errorHandling.evidence_validator import (
    validate_evidence_references
)


class LogAgent:
    """
    Log Agent supporting deterministic extraction
    and nondeterministic log reasoning.
    """

    def __init__(self, llm_client=None):

        self.name = "LogAgent"
        self.llm_client = llm_client

    # ========================================================
    # DETERMINISTIC ANALYSIS
    # ========================================================

    def analyze(self, log_path):

        result = parse_log(log_path)

        return {
            "agent": self.name,
            "mode": "deterministic",
            "analysis": result
        }

    # ========================================================
    # NONDETERMINISTIC REGRESSION ANALYSIS
    # ========================================================

    def analyze_regression(
        self,
        selected_evidence,
        max_tokens=8192
    ):
        """
        Interpret selected regression evidence using an LLM.

        Validate the resulting response before returning it.
        """

        if not isinstance(selected_evidence, dict):
            raise TypeError(
                "Selected evidence must be a dictionary."
            )

        required_fields = {
            "regression_summary",
            "failed_runs",
            "first_failure_contexts",
            "patterns"
        }

        missing_fields = (
            required_fields - set(selected_evidence)
        )

        if missing_fields:
            raise ValueError(
                f"Missing evidence fields: "
                f"{sorted(missing_fields)}"
            )

        # Initialize the LLM only when reasoning is needed.

        if self.llm_client is None:
            self.llm_client = LLMClient()

        # Supply the response schema with the prompt.

        response_schema = (
            LogAnalysisResponse.model_json_schema()
        )

        system_prompt = (
            LOG_AGENT_SYSTEM_PROMPT
            + "\n\nREQUIRED RESPONSE JSON SCHEMA:\n"
            + json.dumps(
                response_schema,
                separators=(",", ":")
            )
        )

        # Generate the structured analysis.

        llm_result = self.llm_client.generate_json(
            system_prompt=system_prompt,
            evidence=selected_evidence,
            max_tokens=max_tokens
        )

        raw_response = llm_result["parsed_response"]
        # Preserve the generated response before validation.

        debug_path = (
            Path(__file__).resolve().parents[1]
            / "outputs"
            / "log_agent_raw_response.json"
        )

        debug_path.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        with debug_path.open("w", encoding="utf-8") as f:
            json.dump(
                llm_result,
                f,
                indent=2,
                ensure_ascii=False
            )

        print("Raw LLM response saved to:", debug_path)

        # Validate response structure and consistency.

        validated_response = validate_log_response(
            raw_response,
            selected_evidence
        )

        # Validate evidence grounding.

        validated_response = validate_evidence_references(
            validated_response,
            selected_evidence
        )

        # Return the validated diagnostic report.

        return {
            "agent": self.name,
            "mode": "nondeterministic",
            "scope": "simulation_log_evidence_only",

            "metadata": {
                "requested_model": llm_result.get(
                    "requested_model"
                ),
                "returned_model": llm_result.get("model"),
                "response_id": llm_result.get(
                    "response_id"
                ),
                "usage": llm_result.get("usage"),
                "latency_seconds": llm_result.get(
                    "latency_seconds"
                ),
                "stop_reason": llm_result.get(
                    "stop_reason"
                )
            },

            "validation": {
                "schema_valid": True,
                "response_valid": True,
                "evidence_references_valid": True
            },

            "analysis": validated_response.model_dump(
                mode="json"
            )
        }

    # ========================================================
    # LOAD SELECTED EVIDENCE FROM FILE
    # ========================================================

    def analyze_regression_file(
        self,
        evidence_path,
        max_tokens=8192
    ):

        evidence_path = Path(evidence_path)

        with evidence_path.open(
            "r",
            encoding="utf-8"
        ) as file:

            selected_evidence = json.load(file)

        return self.analyze_regression(
            selected_evidence,
            max_tokens=max_tokens
        )
