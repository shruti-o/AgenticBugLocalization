import glob
import json
import os
import re
from datetime import datetime

from llm.client import LLMClient
from agents.uvm_agent import UVMAgent

# Must match what UVMAgent indexes (agents/uvm_agent.py INDEX_EXTS), so every listed file can be served.
UVM_EXTS = (".sv", ".svh", ".v", ".vh", ".txt")

HYPOTHESIS = "The evict flag's behavior is not consistent with the specifications on read request misses behavior"


def get_code_structure(uvm_dir):
    """Build the file listing from disk so it always matches what the agent can serve."""
    paths = []
    for root, _, files in os.walk(uvm_dir):
        for f in files:
            if f.endswith(UVM_EXTS):
                paths.append(os.path.relpath(os.path.join(root, f), uvm_dir).replace(os.sep, "/"))
    paths.sort()
    return (
        "Project UVM testbench files (paths are relative to the testbench root; use them EXACTLY as written, "
        "without a 'uvm/' or '../uvm/' prefix):\n" + "\n".join(f"- {p}" for p in paths)
    )


def load_spec(spec_path):
    with open(spec_path, "r", encoding="utf-8", errors="replace") as f:
        return f.read()


def extract_short_uvm_error(log_files, error_keyword="UVM_ERROR", num_context=5):
    """First real UVM_ERROR (not the end-of-test summary line) with surrounding context."""
    summary = re.compile(re.escape(error_keyword) + r"\s*:\s*\d+\s*$")
    for log_path in sorted(log_files):
        with open(log_path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
        idxs = [i for i, l in enumerate(lines) if error_keyword in l and not summary.search(l.strip())]
        if idxs:
            idx = idxs[0]
            start, end = max(0, idx - num_context), min(len(lines), idx + num_context + 1)
            return f"--- {os.path.basename(log_path)} (line {idx + 1}) ---\n{''.join(lines[start:end])}"
    return "No UVM_ERROR found."


def save_result(base, agent, result):
    with open(base + "_transcript.txt", "w") as f:
        f.write(agent.last_transcript)

    if result["status"] == "SUCCESS":
        out = result["result"].model_dump_json(indent=2)
        print(out)
    elif result["status"] == "PARTIAL":
        # the run stopped early (e.g. LLM timeout); save what the agent had found so far
        out = json.dumps({"status": "PARTIAL", "error": result["error"],
                          "salvaged_by": result.get("salvaged_by"),
                          "result": result["result"].model_dump()}, indent=2)
        print("PARTIAL RESULT (stopped early):", result["error"])
        print(out)
    else:
        out = json.dumps(result, indent=2, default=str)
        print("ERROR:", result.get("error"))
    with open(base + ".json", "w") as f:
        f.write(out)


def run_agent_tests(uvm_dir, logs_dir, spec_path, results_dir="./results"):
    llm = LLMClient()
    agent = UVMAgent(llm=llm, uvm_directory=uvm_dir)
    print(f"Indexed {len(agent.files)} UVM files under {uvm_dir}")
    if not agent.files:
        raise SystemExit(f"No UVM source files found under {uvm_dir}")

    log_files = glob.glob(os.path.join(logs_dir, "*.log"))
    if not log_files:
        raise SystemExit(f"No .log files found in {logs_dir}")
    all_logs = extract_short_uvm_error(log_files)
    spec = load_spec(spec_path)
    code_structure = get_code_structure(uvm_dir)

    os.makedirs(results_dir, exist_ok=True)

    for test_type in ["with_hypothesis", "without_hypothesis"]:
        hypothesis = HYPOTHESIS if test_type == "with_hypothesis" else None
        print(f"\n=== UVM AGENT: {test_type.upper()} ===")
        print(f"Initial prompt size (chars): {len(all_logs) + len(spec) + len(code_structure)}")

        logs_plus = f"{hypothesis}\n\n{all_logs}" if hypothesis else all_logs

        result = agent.investigate_llm_guided(
            logs=logs_plus,
            spec=spec,
            code_structure=code_structure,
        )

        # timestamped so each run keeps its own results, e.g. uvm_all_logs_with_hypothesis_20261215_143005
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        base = os.path.join(results_dir, f"uvm_all_logs_{test_type}_{stamp}")
        print(f"Saving results to {base}.json / {base}_transcript.txt")
        save_result(base, agent, result)


if __name__ == "__main__":
    uvm_dir = "/mnt/shared-scratch/Hu_J/shruti_oruganti/csce_714_project_all_sol_SP25/project/uvm/"
    logs_dir = "./logs/"
    spec_path = "mesi_specs.md"
    run_agent_tests(uvm_dir, logs_dir, spec_path)
