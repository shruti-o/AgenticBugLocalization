"""Live run of RTLIntegratedAgent (the PM-facing RTL agent) against the real LLM endpoint.

Run from the RTL folder:
    python -m tests.test_mesi_integrated
Each hypothesis is investigated the way the PM will call the agent; results are saved to ./results as
integrated_rtl_<hypothesis id>_<timestamp>.json  (status, error, full AgentReport)
integrated_rtl_<hypothesis id>_<timestamp>_pm.txt (the compact message the PM would read)
integrated_rtl_<hypothesis id>_<timestamp>_transcript.txt
"""
import glob
import json
import os
from datetime import datetime

from llm.client import LLMClient
from agents.rtl_agent_integrated import RTLIntegratedAgent
from tests.test_mesi import extract_short_uvm_error, get_code_structure, load_spec

CODE_DIR = os.environ.get("RTL_DESIGN_DIR", "/mnt/shared-scratch/Hu_J/shruti_oruganti/csce_714_project_all_sol_SP25/project/design/")

# (hypothesis id, hypothesis text) as the PM would assign them; None = open investigation without a hypothesis
HYPOTHESES = [
    ("H1", "The evict flag's behavior is not consistent with the specifications on read request misses behavior"),
    ("OPEN", None),
]
ROUNDS = 8
TIME_BUDGET_S = 900            # soft wall-clock budget per hypothesis; None for no limit


def save(base, agent, res):
    report = res["report"]
    with open(base + ".json", "w") as f:
        json.dump({"status": res["status"], "error": res.get("error"), "report": report.model_dump()}, f, indent=2)
    with open(base + "_pm.txt", "w") as f:
        f.write(report.to_pm_message())
    with open(base + "_transcript.txt", "w") as f:
        f.write(agent.last_transcript)


def run_integrated_tests(code_dir, logs_dir, spec_path, results_dir="./results"):
    agent = RTLIntegratedAgent(llm=LLMClient(), rtl_directory=code_dir)
    print(f"Indexed {len(agent.files)} RTL files under {code_dir}")
    if not agent.files:
        raise SystemExit(f"No source files found under {code_dir}")
    log_files = glob.glob(os.path.join(logs_dir, "*.log"))
    if not log_files:
        raise SystemExit(f"No .log files found in {logs_dir}")
    logs = extract_short_uvm_error(log_files)
    spec = load_spec(spec_path)
    structure = get_code_structure(code_dir)
    os.makedirs(results_dir, exist_ok=True)

    summary = []
    for hid, hypothesis in HYPOTHESES:
        print(f"\n=== RTL INTEGRATED AGENT: {hid} ===\n{hypothesis or '(open investigation)'}")
        res = agent.investigate(hypothesis, logs, spec, structure, hypothesis_id=hid,
                                rounds=ROUNDS, time_budget_s=TIME_BUDGET_S)
        rep = res["report"]
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        base = os.path.join(results_dir, f"integrated_rtl_{hid}_{stamp}")
        save(base, agent, res)
        print("\n--- message for the PM ---\n" + rep.to_pm_message())
        print(f"Saved {base}.json, _pm.txt, _transcript.txt")
        summary.append((hid, res["status"], rep.verdict, rep.confidence, rep.produced_by, rep.rounds_used, rep.elapsed_s))

    print("\n=== SUMMARY ===")
    print(f"{'id':6} {'status':8} {'verdict':13} {'conf':6} {'produced_by':16} {'rounds':>6} {'secs':>7}")
    for row in summary:
        print(f"{row[0]:6} {row[1]:8} {row[2]:13} {row[3]:6} {row[4]:16} {row[5]:6d} {row[6]:7.1f}")


if __name__ == "__main__":
    run_integrated_tests(CODE_DIR, "./logs/", "mesi_specs.md")
