# Theory Agent — proposed design

**Contributor:** Marissa Redington  
**Status:** Methodology and responsibilities defined; implementation and testing planned.

The Theory Agent is intended to run once at the beginning of a debugging investigation, after the Log Agent has characterized the initial failure. Its purpose is to generate initial, testable explanations for the reported failure rather than confirm the root cause.

## Planned workflow

1. Receive the structured Log Agent findings and references to observed simulation evidence.
2. Retrieve and organize relevant design specifications, intended behavior, and component relationships using deterministic retrieval tools. The final retrieval approach is not yet selected and need not depend on a knowledge graph.
3. Supply the organized context, a task-specific prompt, and a structured response schema to an LLM.
4. Produce candidate hypotheses tied to supporting evidence and specification references, with explicit gaps and proposed investigations. Distinguish observation from inference and retain competing explanations.
5. Validate response structure and referenced evidence; pass hypotheses to the Project Manager Agent for coordination of further investigation by the specialized agents.

## Planned response content

Each hypothesis should include an identifier, potential explanation, supporting evidence references, relevant design information, uncertainties, and additional evidence needed to investigate it. Exact schemas and integration contracts are still to be finalized with the team. The Theory Agent should not claim a confirmed root cause based solely on temporal relationships or incomplete evidence.

## Next steps

Implement deterministic retrieval and structured hypothesis generation, test against individual simulation cases, assess whether the hypotheses are grounded and useful, and integrate the agent with the Log and PM Agents. This document describes planned functionality, not completed implementation or measured performance.
