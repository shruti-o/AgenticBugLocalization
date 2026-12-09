import json
import time

from pathlib import Path
from datetime import datetime
from uuid import uuid4

from tools.log_parser_final import parse_log

from tools.evidence_utils import (
    build_run_mapping,
    compact_evidence,
    assemble_log_response,
    restore_source_files
)

from tools.stage_evidence_selector import (
    select_triage_evidence,
    select_mismatch_evidence,
    select_transaction_evidence,
    select_planning_evidence
)

from llm.client import LLMClient

from schemas.log_reasoning_stages import (
    FailureTriageResponse,
    MismatchAnalysisResponse,
    TransactionInvestigationResponse,
    EvidencePlanningResponse
)

from prompts.log_stage_prompts import (
    FAILURE_TRIAGE_SYSTEM_PROMPT,
    MISMATCH_ANALYSIS_SYSTEM_PROMPT,
    TRANSACTION_INVESTIGATION_SYSTEM_PROMPT,
    EVIDENCE_PLANNING_SYSTEM_PROMPT
)

from validation_errorHandling.response_validator import (
    validate_log_response
)

from validation_errorHandling.evidence_validator import (
    validate_evidence_references,
    build_evidence_index
)


class LogAgent:

    def __init__(self, llm_client=None):

        self.name = "LogAgent"
        self.version = "3.0"
        self.llm_client = llm_client


    # --------------------------------------------------
    # DETERMINISTIC SINGLE-LOG ANALYSIS
    # --------------------------------------------------

    def analyze(self, log_path):

        result = parse_log(log_path)

        return {
            "agent": self.name,
            "mode": "deterministic",
            "analysis": result
        }


    # --------------------------------------------------
    # SHARED UTILITIES
    # --------------------------------------------------

    @staticmethod
    def _save_json(path, data):

        with Path(path).open(
            "w",
            encoding="utf-8"
        ) as file:

            json.dump(
                data,
                file,
                indent=2,
                ensure_ascii=False
            )


    @staticmethod
    def _empty_reasoning():

        return {
            "primary_symptoms": [],
            "recurring_patterns": [],
            "potential_downstream_symptoms": [],
            "mismatch_analysis": [],
            "transaction_observations": [],
            "missing_evidence": [],
            "evidence_requests": [],
            "limitations": []
        }


    @staticmethod
    def _finding_sections():

        return (
            "primary_symptoms",
            "recurring_patterns",
            "potential_downstream_symptoms",
            "mismatch_analysis",
            "transaction_observations"
        )


    # --------------------------------------------------
    # STAGE OUTPUT VALIDATION
    # --------------------------------------------------

    def _validate_stage_limits(self, stage, analysis):

        configurations = {

            "stage1": {
                "primary_symptoms": (2, "PS-"),
                "recurring_patterns": (3, "RP-"),
                "potential_downstream_symptoms": (
                    2, "DS-"
                )
            },

            "stage2a": {
                "mismatch_analysis": (3, "MM-")
            },

            "stage2b": {
                "transaction_observations": (3, "TR-")
            }
        }

        if stage == "stage3":

            for section in [
                "missing_evidence",
                "evidence_requests",
                "limitations"
            ]:

                if len(analysis[section]) > 4:

                    raise ValueError(
                        f"{stage}: Too many {section}"
                    )

            request_ids = [
                request["request_id"]
                for request in analysis[
                    "evidence_requests"
                ]
            ]

            if len(request_ids) != len(set(request_ids)):

                raise ValueError(
                    "Duplicate evidence request IDs."
                )

            for request_id in request_ids:

                if not request_id.startswith("ER-"):

                    raise ValueError(
                        f"Invalid request ID: {request_id}"
                    )

            return

        for section, configuration in (
            configurations[stage].items()
        ):

            limit, prefix = configuration

            findings = analysis[section]

            if len(findings) > limit:

                raise ValueError(
                    f"{stage}: Too many {section}"
                )

            for finding in findings:

                finding_id = finding["finding_id"]

                if not finding_id.startswith(prefix):

                    raise ValueError(
                        f"{stage}: Invalid finding ID "
                        f"{finding_id}"
                    )


    # --------------------------------------------------
    # STAGE-SPECIFIC EVIDENCE VALIDATION
    # --------------------------------------------------

    def _validate_stage_evidence(
        self,
        analysis,
        stage_evidence,
        run_to_source
    ):

        restored_evidence = restore_source_files(
            stage_evidence,
            run_to_source
        )

        restored_analysis = restore_source_files(
            analysis,
            run_to_source
        )

        evidence_index = build_evidence_index(
            restored_evidence
        )

        citation_warnings = []

        for section in self._finding_sections():

            for finding in restored_analysis.get(
                section, []
            ):

                affected_runs = set(
                    finding["affected_runs"]
                )

                cited_runs = set()

                for reference in finding["evidence_refs"]:

                    source_file = reference["source_file"]
                    evidence_id = reference["evidence_id"]

                    evidence_key = (
                        source_file,
                        evidence_id
                    )

                    if evidence_key not in evidence_index:

                        raise ValueError(
                            "Evidence reference not present "
                            "in stage input: "
                            f"{evidence_key}"
                        )

                    if source_file not in affected_runs:

                        raise ValueError(
                            "Evidence source is not an "
                            "affected run: "
                            f"{evidence_key}"
                        )

                    cited_runs.add(source_file)

                missing_runs = affected_runs - cited_runs

                if missing_runs:

                    citation_warnings.append({
                        "finding_id": finding["finding_id"],
                        "uncited_runs": sorted(
                            missing_runs
                        )
                    })

        return citation_warnings


    # --------------------------------------------------
    # EXECUTE ONE LLM REASONING STAGE
    # --------------------------------------------------

    def _run_stage(
        self,
        stage,
        stage_evidence,
        schema,
        prompt,
        original_evidence,
        run_to_source,
        previous_findings,
        debug_dir,
        max_tokens
    ):

        print(f"\nStarting {stage}...")

        stage_start = time.perf_counter()

        self._save_json(
            debug_dir / f"{stage}_selected_evidence.json",
            stage_evidence
        )

        system_prompt = (
            prompt
            + "\n\nREQUIRED RESPONSE JSON SCHEMA:\n"
            + json.dumps(
                schema.model_json_schema(),
                separators=(",", ":")
            )
        )

        try:

            llm_result = self.llm_client.generate_json(
                system_prompt=system_prompt,
                evidence=stage_evidence,
                max_tokens=max_tokens
            )

            # Preserve raw response before validation.

            self._save_json(
                debug_dir / f"{stage}_raw_response.json",
                llm_result
            )

            analysis = schema.model_validate(
                llm_result["parsed_response"]
            ).model_dump(mode="json")

            self._validate_stage_limits(
                stage,
                analysis
            )

            # Restore identifiers strictly.
            # Unknown identifiers are rejected.

            restored_analysis = restore_source_files(
                analysis,
                run_to_source
            )

            # Assemble temporary complete response.

            combined = self._empty_reasoning()

            combined.update(previous_findings)
            combined.update(analysis)

            assembled = assemble_log_response(
                combined,
                original_evidence,
                run_to_source
            )

            validated = validate_log_response(
                assembled,
                original_evidence
            )

            validate_evidence_references(
                validated,
                original_evidence
            )

            # Validate findings against stage input.

            citation_warnings = []

            if stage != "stage3":

                citation_warnings = (
                    self._validate_stage_evidence(
                        analysis,
                        stage_evidence,
                        run_to_source
                    )
                )

            elapsed = round(
                time.perf_counter() - stage_start,
                3
            )

            metadata = {
                "requested_model": llm_result.get(
                    "requested_model"
                ),
                "returned_model": llm_result.get(
                    "model"
                ),
                "response_id": llm_result.get(
                    "response_id"
                ),
                "usage": llm_result.get("usage"),
                "raw_usage": llm_result.get(
                    "raw_usage"
                ),
                "sse_diagnostics": llm_result.get(
                    "sse_diagnostics"
                ),
                "latency_seconds": llm_result.get(
                    "latency_seconds"
                ),
                "elapsed_seconds": elapsed,
                "stop_reason": llm_result.get(
                    "stop_reason"
                )
            }

            checkpoint = {
                "agent": self.name,
                "version": self.version,
                "stage": stage,
                "metadata": metadata,

                "validation": {
                    "schema_valid": True,
                    "output_limits_valid": True,
                    "run_identifiers_valid": True,
                    "response_valid": True,
                    "evidence_references_valid": True
                },

                "quality_checks": {
                    "citation_coverage_complete": (
                        not citation_warnings
                    ),
                    "citation_warnings": citation_warnings
                },

                "analysis": restored_analysis
            }

            self._save_json(
                debug_dir / f"{stage}_validated.json",
                checkpoint
            )

            print(f"{stage}: PASS")
            print(f"Elapsed time: {elapsed} seconds")

            return (
                analysis,
                metadata,
                citation_warnings
            )

        except Exception as exc:

            error = {
                "stage": stage,
                "error_type": type(exc).__name__,
                "error_message": str(exc)
            }

            self._save_json(
                debug_dir / f"{stage}_error.json",
                error
            )

            print(f"{stage}: FAILED")
            print("Error:", str(exc))

            raise


    # --------------------------------------------------
    # NONDETERMINISTIC REGRESSION ANALYSIS
    # --------------------------------------------------

    def analyze_regression(
        self,
        selected_evidence,
        max_tokens=8192
    ):

        start = time.perf_counter()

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

        if not selected_evidence["failed_runs"]:

            raise ValueError(
                "Staged failure investigation requires "
                "at least one failing run."
            )

        # Create unique execution directory.

        execution_id = (
            datetime.now().strftime("%Y%m%d_%H%M%S")
            + "_"
            + uuid4().hex[:8]
        )

        debug_dir = (
            Path(__file__).resolve().parents[1]
            / "outputs"
            / "log_agent_v3"
            / execution_id
        )

        debug_dir.mkdir(
            parents=True,
            exist_ok=False
        )

        print("\nLog Agent V3")
        print("Execution ID:", execution_id)
        print("Output directory:", debug_dir)

        # Generate dynamic compact run identifiers.

        source_to_run, run_to_source = build_run_mapping(
            selected_evidence
        )

        compact = compact_evidence(
            selected_evidence,
            source_to_run
        )

        self._save_json(
            debug_dir / "run_mapping.json",
            run_to_source
        )

        self._save_json(
            debug_dir / "original_selected_evidence.json",
            selected_evidence
        )

        if self.llm_client is None:

            self.llm_client = LLMClient()

        stage_metadata = {}
        all_citation_warnings = []
        combined_findings = {}


        # ----------------------------------------------
        # STAGE 1: FAILURE TRIAGE
        # ----------------------------------------------

        stage1_evidence = select_triage_evidence(
            compact
        )

        stage1, metadata, warnings = self._run_stage(
            stage="stage1",
            stage_evidence=stage1_evidence,
            schema=FailureTriageResponse,
            prompt=FAILURE_TRIAGE_SYSTEM_PROMPT,
            original_evidence=selected_evidence,
            run_to_source=run_to_source,
            previous_findings=combined_findings,
            debug_dir=debug_dir,
            max_tokens=max_tokens
        )

        combined_findings.update(stage1)
        stage_metadata["stage1"] = metadata
        all_citation_warnings.extend(warnings)


        # ----------------------------------------------
        # STAGE 2A: MISMATCH ANALYSIS
        # ----------------------------------------------

        investigation_evidence = (
            self._build_investigation_evidence(
                compact
            )
        )

        stage2a_evidence = select_mismatch_evidence(
            investigation_evidence
        )

        stage2a, metadata, warnings = self._run_stage(
            stage="stage2a",
            stage_evidence=stage2a_evidence,
            schema=MismatchAnalysisResponse,
            prompt=MISMATCH_ANALYSIS_SYSTEM_PROMPT,
            original_evidence=selected_evidence,
            run_to_source=run_to_source,
            previous_findings=combined_findings,
            debug_dir=debug_dir,
            max_tokens=max_tokens
        )

        combined_findings.update(stage2a)
        stage_metadata["stage2a"] = metadata
        all_citation_warnings.extend(warnings)


        # ----------------------------------------------
        # STAGE 2B: TRANSACTION INVESTIGATION
        # ----------------------------------------------

        stage2b_evidence = select_transaction_evidence(
            investigation_evidence
        )

        stage2b, metadata, warnings = self._run_stage(
            stage="stage2b",
            stage_evidence=stage2b_evidence,
            schema=TransactionInvestigationResponse,
            prompt=TRANSACTION_INVESTIGATION_SYSTEM_PROMPT,
            original_evidence=selected_evidence,
            run_to_source=run_to_source,
            previous_findings=combined_findings,
            debug_dir=debug_dir,
            max_tokens=max_tokens
        )

        combined_findings.update(stage2b)
        stage_metadata["stage2b"] = metadata
        all_citation_warnings.extend(warnings)


        # ----------------------------------------------
        # STAGE 3: EVIDENCE PLANNING
        # ----------------------------------------------

        stage3_evidence = select_planning_evidence(
            compact,
            stage1,
            stage2a,
            stage2b
        )

        stage3, metadata, warnings = self._run_stage(
            stage="stage3",
            stage_evidence=stage3_evidence,
            schema=EvidencePlanningResponse,
            prompt=EVIDENCE_PLANNING_SYSTEM_PROMPT,
            original_evidence=selected_evidence,
            run_to_source=run_to_source,
            previous_findings=combined_findings,
            debug_dir=debug_dir,
            max_tokens=max_tokens
        )

        combined_findings.update(stage3)
        stage_metadata["stage3"] = metadata
        all_citation_warnings.extend(warnings)


        # ----------------------------------------------
        # FINAL RESPONSE ASSEMBLY
        # ----------------------------------------------

        assembled = assemble_log_response(
            combined_findings,
            selected_evidence,
            run_to_source
        )

        validated_response = validate_log_response(
            assembled,
            selected_evidence
        )

        validate_evidence_references(
            validated_response,
            selected_evidence
        )


        # ----------------------------------------------
        # AGGREGATE PERFORMANCE METRICS
        # ----------------------------------------------

        total_usage = {}

        for key in [
            "input_tokens",
            "output_tokens",
            "total_tokens"
        ]:

            values = [
                (metadata.get("usage") or {}).get(key)
                for metadata in stage_metadata.values()
            ]

            total_usage[key] = (
                sum(values)
                if all(
                    isinstance(value, int)
                    for value in values
                )
                else None
            )

        latencies = [
            metadata.get("latency_seconds")
            for metadata in stage_metadata.values()
        ]

        total_llm_latency = (
            round(sum(latencies), 3)
            if all(
                isinstance(value, (int, float))
                for value in latencies
            )
            else None
        )

        total_elapsed = round(
            time.perf_counter() - start,
            3
        )


        # ----------------------------------------------
        # FINAL OUTPUT
        # ----------------------------------------------

        output = {
            "agent": self.name,
            "version": self.version,
            "mode": "nondeterministic",
            "scope": "simulation_log_evidence_only",
            "execution_id": execution_id,

            "metadata": {
                "stage_count": 4,
                "api_calls": 4,
                "usage": total_usage,
                "llm_latency_seconds": total_llm_latency,
                "elapsed_seconds": total_elapsed,
                "stages": stage_metadata,
                "debug_directory": str(debug_dir)
            },

            "validation": {
                "reasoning_schema_valid": True,
                "schema_valid": True,
                "response_valid": True,
                "evidence_references_valid": True
            },

            "quality_checks": {
                "citation_coverage_complete": (
                    not all_citation_warnings
                ),
                "citation_warnings": all_citation_warnings
            },

            "analysis": validated_response.model_dump(
                mode="json"
            )
        }

        final_path = debug_dir / "final_response.json"

        self._save_json(
            final_path,
            output
        )

        print("\nAll four reasoning stages completed.")
        print("Final response validation: PASS")
        print("Total token usage:", total_usage)
        print("Total elapsed time:", total_elapsed)
        print("Final response saved:", final_path)

        return output


    # --------------------------------------------------
    # SHARED STAGE 2 EVIDENCE
    # --------------------------------------------------

    @staticmethod
    def _build_investigation_evidence(compact):

        from tools.stage_evidence_selector import (
            select_investigation_evidence
        )

        investigation = select_investigation_evidence(
            compact,
            {}
        )

        investigation.pop(
            "stage1_findings",
            None
        )

        return investigation


    # --------------------------------------------------
    # FILE-BASED REGRESSION ANALYSIS
    # --------------------------------------------------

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