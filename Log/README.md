# Log Agent — Fall 2026 progress

**Contributor:** Marissa Redington  
**Status:** Standalone preliminary implementation tested; native single-log adaptation in progress.

The Log Agent performs initial simulation-log triage and collects traceable evidence to guide hardware bug localization. Its responsibilities are based on the team's manual bug walkthroughs. It does not independently inspect RTL, waveforms, or determine the root cause. It distinguishes reported observations from interpretations and identifies additional evidence needed by the investigation.

## Architecture

```mermaid
flowchart TD
    A[Simulation logs] --> B[Deterministic parser]
    B --> C[Regression analyzer]
    C --> D[Evidence selector]
    D --> E[Stage-specific inputs]
    P[System prompts and Pydantic schemas] --> E
    E --> F[Failure triage]
    E --> G[Mismatch analysis]
    E --> H[Transaction analysis]
    F --> I[Evidence planning]
    G --> I
    H --> I
    I --> J[Validation and assembled JSON]
    J --> K[Theory and PM agents - planned]
```

The Python tools extract errors, assertions, timestamps, packets, transaction records, and reported mismatches. Each record retains an evidence identifier and source location. The regression analyzer groups failure occurrences and patterns. Evidence selection limits the amount of data provided to the LLM. Four specialized LLM calls perform failure triage, mismatch analysis, transaction analysis, and evidence planning. Pydantic and deterministic validators check response shape, evidence reference existence, and consistency with the extracted data. They do not independently prove the semantic correctness of reasoning.

## Files

| Path | Purpose |
|---|---|
| `agents/log_agent.py` | Current V3 agent and four-stage reasoning orchestration |
| `tools/log_parser_final.py` | Current deterministic parser |
| `tools/regression_analyzer.py` | Regression summaries and recurring patterns |
| `tools/evidence_selector.py` | Shared regression evidence selection |
| `tools/stage_evidence_selector.py` | Stage-specific inputs |
| `tools/evidence_utils.py` | Evidence utilities and run mapping |
| `tools/single_log_analyzer.py` | Experimental single-log summary |
| `tools/single_log_evidence_selector.py` | Experimental single-log evidence selection |
| `prompts/log_stage_prompts.py` | Four reasoning prompts |
| `schemas/log_analysis.py`, `schemas/log_reasoning_stages.py` | Structured response models |
| `validation_errorHandling/` | Response and evidence validation |
| `llm/client.py` | TAMU AI client, environment-based configuration |
| `evaluation/evaluate_log_agent.py` | Offline evaluation of saved results |
| `tests/compare_parsers.py` | Early parser comparison (requires a local log) |
| `results/` | Aggregate preliminary results and offline revalidation notes |
| `development_history/` | Archived development versions, for reference rather than execution |

`tools/log_parser_v1.py` and `tools/log_parser.py` remain in place for the historical parser comparison. All supplied Python source files are preserved without changes. Historical variants are not the current entry point and have not been independently retested.

## Setup

From the repository root:

```bash
cd Log
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

The implementation was developed in a local Python 3 environment (Python 3.14.8 was used during the fall development). The requirements specify compatible major versions rather than a captured environment lockfile; exact installed package versions were not included in the source submission. For live LLM calls, copy `.env.example` to `.env` and enter your own authorized API key, base URL, and model identifier. Never publish credentials. Deterministic parsing and saved-output evaluation do not require API calls.

## Reproducing the preliminary workflow

Use locally available simulation logs that you are authorized to access and process with the configured LLM provider. The original evaluation used existing MESI cache-coherence simulation logs from the team's BugGen-related environment. The public package omits raw logs and detailed derived evidence pending confirmation of redistribution rights. The exact injected-bug provenance of the saved regression set was not established in the supplied files.

1. Place the authorized `.log` files under `data/regression_existing/`. From `Log/`, parse each file:

```bash
mkdir -p outputs/regression_final
for log in data/regression_existing/*.log; do
  name=$(basename "$log" .log)
  python main.py "$log" --output "outputs/regression_final/$name.json"
done
```

2. Analyze and select evidence:

```bash
python -m tools.regression_analyzer outputs/regression_final --output outputs/regression_summary_trial13.json
python -m tools.evidence_selector outputs/regression_summary_trial13.json --output outputs/selected_evidence_trial13.json --max-kb 30
```

3. Run the live four-stage pipeline (requires API credentials; sends selected evidence to the configured provider and consumes API tokens):

```bash
python - <<'PYCODE'
import json
from pathlib import Path
from agents.log_agent import LogAgent
result = LogAgent().analyze_regression_file('outputs/selected_evidence_trial13.json', max_tokens=8192)
Path('outputs/log_agent_v3_trial13_live.json').write_text(json.dumps(result, indent=2))
PYCODE
```

4. Evaluate the saved output without further API calls:

```bash
python -m evaluation.evaluate_log_agent --result log_agent_v3_trial13_live.json --evidence selected_evidence_trial13.json --output trial13_quantitative_evaluation.json --label 'Log Agent V3 Trial 13'
```

The evaluator resolves result and evidence paths under `outputs/` and writes to `outputs/evaluation/`. Keep the selected evidence paired with the corresponding response. Live LLM outputs may vary between executions. See [results](results/README.md) for the original metrics.

## Native single-log work in progress

```bash
python -m tools.single_log_analyzer data/regression_existing/rr_write_test_1_runx.log --output outputs/single_file_trial2/summary.json
python -m tools.single_log_evidence_selector outputs/single_file_trial2/summary.json --output outputs/single_file_trial2/selected_evidence.json --max-kb 30
```

These commands run the new deterministic tools only. They do not run the LLM pipeline. The experimental output schema is not yet compatible with `LogAgent.analyze_regression_file()`. The existing single-log live trial was instead completed using the original regression pipeline with one input. The native selector preserves the first failure and all 13 extracted prior packets in the current trial, but selects no explicit mismatch items and no supporting sequence examples under the shared budget. Next steps are balanced evidence selection, comparison of one-call versus staged reasoning, schema and validator adaptation, targeted PM requests, and end-to-end integration.

## Research limitations

- Passing/failing counts describe the simulations, not agent accuracy.
- The parser is tuned to Cadence/Xcelium and UVM-style logs. Bare UVM timestamps are assumed to be in nanoseconds; verify the simulation timescale.
- Repeated reports may describe the same failure occurrence; transaction records may overlap.
- Evidence selection is incomplete by design. A missing record in the selected context is not evidence that an event never happened.
- Evidence reference checks establish traceability, not semantic correctness or causal relationships. Evaluate against known injected bugs before claiming localization accuracy.
- The final system is intended to investigate one failing simulation at a time. Integration with Theory and PM is planned, not demonstrated in these preliminary results.
