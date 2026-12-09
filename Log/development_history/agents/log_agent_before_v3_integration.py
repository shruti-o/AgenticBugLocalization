
import json
from pathlib import Path

from tools.log_parser_final import parse_log

from tools.evidence_utils import (
    build_run_mapping,
    compact_evidence,
    assemble_log_response
)

from llm.client import LLMClient

from prompts.log_reasoning_prompt import (
    LOG_REASONING_SYSTEM_PROMPT
)

from schemas.log_reasoning import LogReasoningResponse

from validation_errorHandling.response_validator import (
    validate_log_response
)

from validation_errorHandling.evidence_validator import (
    validate_evidence_references
)


class LogAgent:

    def __init__(self, llm_client=None):
        self.name = "LogAgent"
        self.llm_client = llm_client

    # Deterministic single-log analysis

    def analyze(self, log_path):

        result = parse_log(log_path)

        return {
            "agent": self.name,
            "mode": "deterministic",
            "analysis": result
        }

    # Nondeterministic regression analysis

    def analyze_regression(
        self,
        selected_evidence,
        max_tokens=8192
    ):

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

        # 1. Generate compact run identifiers

        source_to_run, run_to_source = build_run_mapping(
            selected_evidence
        )

        llm_evidence = compact_evidence(
            selected_evidence,
            source_to_run
        )

        # 2. Construct reasoning-only prompt

        response_schema = (
            LogReasoningResponse.model_json_schema()
        )

        system_prompt = (
            LOG_REASONING_SYSTEM_PROMPT
            + "\n\nREQUIRED RESPONSE JSON SCHEMA:\n"
            + json.dumps(
                response_schema,
                separators=(",", ":")
            )
        )

        # 3. Initialize and call LLM

        if self.llm_client is None:
            self.llm_client = LLMClient()

        llm_result = self.llm_client.generate_json(
            system_prompt=system_prompt,
            evidence=llm_evidence,
            max_tokens=max_tokens
        )

        raw_response = llm_result["parsed_response"]

        # 4. Preserve raw response before validation

        debug_dir = (
            Path(__file__).resolve().parents[1]
            / "outputs"
        )

        debug_dir.mkdir(parents=True, exist_ok=True)

        debug_path = (
            debug_dir / "log_agent_v2_raw_response.json"
        )

        with debug_path.open(
            "w",
            encoding="utf-8"
        ) as file:

            json.dump(
                {
                    "run_mapping": run_to_source,
                    "llm_result": llm_result
                },
                file,
                indent=2,
                ensure_ascii=False
            )

        print("Raw response saved to:", debug_path)

        # 5. Validate reasoning-only schema

        reasoning = LogReasoningResponse.model_validate(
            raw_response
        )

        # 6. Assemble deterministic facts and LLM reasoning

        assembled_response = assemble_log_response(
            reasoning.model_dump(mode="json"),
            selected_evidence,
            run_to_source
        )

        # 7. Validate complete response

        validated_response = validate_log_response(
            assembled_response,
            selected_evidence
        )

        validated_response = validate_evidence_references(
            validated_response,
            selected_evidence
        )

        # 8. Return final report

        return {
            "agent": self.name,
            "version": "2.0",
            "mode": "nondeterministic",
            "scope": "simulation_log_evidence_only",

            "metadata": {
                "requested_model":
                    llm_result.get("requested_model"),

                "returned_model":
                    llm_result.get("model"),

                "response_id":
                    llm_result.get("response_id"),

                "usage":
                    llm_result.get("usage"),

                "latency_seconds":
                    llm_result.get("latency_seconds"),

                "stop_reason":
                    llm_result.get("stop_reason")
            },

            "validation": {
                "reasoning_schema_valid": True,
                "schema_valid": True,
                "response_valid": True,
                "evidence_references_valid": True
            },

            "analysis": validated_response.model_dump(
                mode="json"
            )
        }

    # File-based regression analysis

    def analyze_regression_file(
        self,
        evidence_path,
        max_tokens=8192
    ):

        with Path(evidence_path).open(
            "r",
            encoding="utf-8"
        ) as file:

            selected_evidence = json.load(file)

        return self.analyze_regression(
            selected_evidence,
            max_tokens=max_tokens
        )
