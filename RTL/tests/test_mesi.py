import glob
import json
import os
import re
from datetime import datetime

from llm.client import LLMClient
from agents.rtl_agent import RTLAgent

RTL_EXTS = (".sv", ".svh", ".v", ".vh", ".txt")


def get_code_structure(rtl_dir):
    """Build the file listing from disk so it always matches what the agent can serve."""
    paths = []
    for root, _, files in os.walk(rtl_dir):
        for f in files:
            if f.endswith(RTL_EXTS):
                paths.append(os.path.relpath(os.path.join(root, f), rtl_dir).replace(os.sep, "/"))
    paths.sort()
    return (
        "Project RTL files (paths are relative to the design root; use them EXACTLY as written, "
        "without a 'design/' prefix):\n" + "\n".join(f"- {p}" for p in paths)
    )


def load_spec(spec_path):
    with open(spec_path, "r", encoding="utf-8", errors="replace") as f:
        return f.read()


def extract_short_uvm_error(log_files, error_keyword="UVM_ERROR", num_context=5):
    # skip summary lines such as "UVM_ERROR :    0"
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


def run_agent_tests(rtl_dir, logs_dir, spec_path):
    llm = LLMClient()
    agent = RTLAgent(llm=llm, rtl_directory=rtl_dir)
    print(f"Indexed {len(agent.files)} RTL files under {rtl_dir}")

    log_files = glob.glob(os.path.join(logs_dir, "*.log"))
    all_logs = extract_short_uvm_error(log_files)
    spec = load_spec(spec_path)
    code_structure = get_code_structure(rtl_dir)

    results_dir = "./results"
    os.makedirs(results_dir, exist_ok=True)

    for test_type in ["with_hypothesis", "without_hypothesis"]:
        hypothesis = (
            "The evict flag's behavior is not consistent with the specifications on read request misses behavior"
            if test_type == "with_hypothesis" else None
        )
        print(f"\n=== {test_type.upper()} ===")
        print(f"Initial prompt size (chars): {len(all_logs) + len(spec) + len(code_structure)}")

        logs_plus = f"{hypothesis}\n\n{all_logs}" if hypothesis else all_logs

        result = agent.investigate_llm_guided(
            logs=logs_plus,
            spec=spec,
            code_structure=code_structure,
        )

        # timestamped so each run keeps its own results, e.g. all_logs_with_hypothesis_20261215_143005
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        base = os.path.join(results_dir, f"all_logs_{test_type}_{stamp}")
        print(f"Saving results to {base}.json / {base}_transcript.txt")
        with open(base + "_transcript.txt", "w") as f:
            f.write(agent.last_transcript)

        if result["status"] == "SUCCESS":
            out = result["result"].model_dump_json(indent=2)
            with open(base + ".json", "w") as f:
                f.write(out)
            print(out)
        elif result["status"] == "PARTIAL":
            # the run stopped early (e.g. LLM timeout); save what the agent had found so far
            out = json.dumps({"status": "PARTIAL", "error": result["error"],
                              "salvaged_by": result.get("salvaged_by"),
                              "result": result["result"].model_dump()}, indent=2)
            with open(base + ".json", "w") as f:
                f.write(out)
            print("PARTIAL RESULT (stopped early):", result["error"])
            print(out)
        else:
            with open(base + ".json", "w") as f:
                json.dump(result, f, indent=2, default=str)
            print("ERROR:", result.get("error"))


if __name__ == "__main__":
    rtl_dir = "/mnt/shared-scratch/Hu_J/shruti_oruganti/csce_714_project_all_sol_SP25/project/design/"
    logs_dir = "./logs/"
    spec_path = "mesi_specs.md"
    run_agent_tests(rtl_dir, logs_dir, spec_path)