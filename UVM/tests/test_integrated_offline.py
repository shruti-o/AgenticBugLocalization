"""Offline tests for UVMIntegratedAgent (the PM-facing UVM agent). No API calls: a scripted fake LLM stands in,
while the real UVM files and the real tools/ search helpers are used.

Run from the UVM folder:
    python -m unittest tests.test_integrated_offline -v
Set UVM_TB_DIR to point at a different code directory.
"""
import contextlib
import glob
import io
import json
import os
import unittest

import agents.uvm_agent_integrated as m
from agents.uvm_agent_integrated import UVMIntegratedAgent, AgentReport
from tests.test_mesi import extract_short_uvm_error

CODE_DIR = os.environ.get("UVM_TB_DIR", "/mnt/shared-scratch/Hu_J/shruti_oruganti/csce_714_project_all_sol_SP25/project/uvm/")
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # the UVM folder
SPEC_PATH = os.path.join(HERE, "mesi_specs.md")
LOGS_DIR = os.path.join(HERE, "logs")

HYPOTHESIS = "Modified blocks are not written back to L2 when they are replaced on a read miss."
FILE = "cache_scoreboard_c.sv"
RANGE = "320-340"
CITE = (326, 331)            # lines inside RANGE, so they are verifiable once RANGE was shown
MISSING_REQUEST = "REQUEST: transaction_refs | cpu_driver_c.sv | no_such_field_xyz"      # a request that returns no new code
TOOL_REQUESTS = [
    # (kind, file, arg, expect numbered source lines, text the output must contain)
    ("component", "cache_scoreboard_c.sv", "cache_scoreboard_c", True, "class cache_scoreboard_c"),  # search_uvm_component
    ("scoreboard_ops", "cache_scoreboard_c.sv", "expected", True, "expected"),          # extract_scoreboard_operations
    ("monitor_ops", "system_bus_monitor_c.sv", "s_packet", True, "s_packet"),           # extract_monitor_operations
    ("transaction_refs", "sbus_packet_c.sv", "proc_evict_dirty_blk_addr", True, "proc_evict_dirty_blk_addr"),
    ("connections", "env.sv", "", True, "connect"),                                     # extract_component_connections
    ("lines", "cache_scoreboard_c.sv", "320-335", True, "lines 320-335"),               # retrieve_module_code
    # these extractors match nothing here: the agent must say so instead of returning an empty string
    ("driver_ops", "cpu_driver_c.sv", "cpu_driver_c", False, "No lines in cpu_driver_c.sv matched"),
    ("sequence_calls", "virtual_seqs.sv", "start", False, "No lines in virtual_seqs.sv matched"),
]


class LLMTimeout(Exception):
    pass


class ScriptedLLM:
    """Stands in for LLMClient: script(call_number, user_prompt) returns the reply or raises."""
    def __init__(self, script):
        self.script, self.calls, self.prompts = script, 0, []

    def generate_text(self, system_prompt, user_prompt):
        self.calls += 1
        self.prompts.append(user_prompt)
        return self.script(self.calls, user_prompt)


def explore(n=1, rng=RANGE):
    return (f"NOTES: the replacement path is in {FILE}:{rng}.\n"
            f"EVIDENCE: SUPPORTS | {FILE}:{CITE[0]}-{CITE[1]} | the write-back is skipped for Modified blocks\n"
            f"REQUEST: lines | {FILE} | {rng}")


def final(verdict, confidence, cite=CITE, **extra):
    ref = {"file_path": FILE, "line_start": cite[0], "line_end": cite[1]}
    body = {"hypothesis_id": "H1", "verdict": verdict, "confidence": confidence, "summary": "test summary",
            "evidence": [{"stance": "SUPPORTS", "description": "the case selects the wrong state",
                          "source_references": [ref]}],
            "suspected_locations": [ref], **extra}
    return "FINAL: " + json.dumps(body)


def timeout(*_):
    raise LLMTimeout("Request timed out.")


@unittest.skipUnless(os.path.isdir(CODE_DIR), f"code directory not found: {CODE_DIR}")
class IntegratedAgentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._saved = {k: getattr(m, k) for k in ("RETRY_BACKOFF_S", "WRAP_UP_RESERVE_S")}
        m.RETRY_BACKOFF_S = 0
        with open(SPEC_PATH, encoding="utf-8", errors="replace") as f:
            cls.spec = f.read()
        cls.logs = extract_short_uvm_error(glob.glob(os.path.join(LOGS_DIR, "*.log")))

    @classmethod
    def tearDownClass(cls):
        for k, v in cls._saved.items():
            setattr(m, k, v)

    def agent(self, script=lambda n, p: "", **kw):
        return UVMIntegratedAgent(ScriptedLLM(script), CODE_DIR)

    def investigate(self, script, agent=None, **kw):
        agent = agent or self.agent(script)
        with contextlib.redirect_stdout(io.StringIO()):
            res = agent.investigate(HYPOTHESIS, self.logs, self.spec, "(code structure)", hypothesis_id="H1", **kw)
        # the PM contract: always a status and a report
        self.assertIn(res["status"], ("SUCCESS", "PARTIAL", "FAILED"))
        self.assertIsInstance(res["report"], AgentReport)
        self.assertEqual(res["report"].hypothesis_id, "H1")
        self.assertEqual(res["report"].agent, "UVM")
        return agent, res

    # ------------------------------------------------------------------ tools/ helpers through the agent
    def test_every_request_kind_uses_the_search_tools(self):
        agent = self.agent()
        for kind, file, arg, numbered, expect in TOOL_REQUESTS:
            with self.subTest(kind=kind):
                out = agent._handle({"kind": kind, "file": file, "arg": arg})
                self.assertNotIn("Error while extracting", out)
                self.assertIn(expect, out)
                if numbered:
                    self.assertTrue(any(m.LINE_NO_RE.match(l) for l in out.splitlines()),
                                    f"{kind}: expected numbered source lines")

    # ------------------------------------------------------------------ normal and careful conclusions
    def test_clean_conclusion_is_verified(self):
        agent, res = self.investigate(lambda n, p: explore() if n == 1 else final("SUPPORTED", "HIGH"))
        rep = res["report"]
        self.assertEqual(res["status"], "SUCCESS")
        self.assertEqual((rep.verdict, rep.confidence, rep.completion, rep.produced_by),
                         ("SUPPORTED", "HIGH", "COMPLETE", "model_final"))
        self.assertTrue(all(e.verified for e in rep.evidence))
        self.assertIn(FILE, rep.files_examined)
        self.assertEqual(rep.rounds_used, 2)

    def test_unseen_citation_caps_confidence(self):
        agent, res = self.investigate(lambda n, p: explore() if n == 1 else final("SUPPORTED", "HIGH", cite=(900, 905)))
        rep = res["report"]
        self.assertEqual(rep.confidence, "MEDIUM")
        self.assertTrue(any("never shown" in l for l in rep.limitations))
        self.assertFalse(next(e for e in rep.evidence if e.source_references[0].line_start == 900).verified)

    def test_unbacked_verdict_is_downgraded(self):
        """SUPPORTED without having seen any code is not allowed to stand."""
        agent, res = self.investigate(lambda n, p: final("SUPPORTED", "HIGH"))
        rep = res["report"]
        self.assertEqual((rep.verdict, rep.confidence), ("INCONCLUSIVE", "LOW"))
        self.assertTrue(any("downgraded" in l for l in rep.limitations))

    def test_ledger_evidence_is_kept_when_final_omits_it(self):
        agent, res = self.investigate(lambda n, p: explore() if n == 1 else
                                      final("INCONCLUSIVE", "LOW").replace('"evidence": [{', '"evidence_unused": [{'))
        rep = res["report"]
        self.assertTrue(any(e.evidence_id.startswith("L") and e.verified for e in rep.evidence))

    # ------------------------------------------------------------------ wrap-up triggers
    def test_stall_triggers_wrap_up(self):
        def script(n, p):
            if "WRAP UP NOW" in p:
                return final("INCONCLUSIVE", "LOW")
            return f"NOTES: still looking for the failing field (round {n}).\n{MISSING_REQUEST}"
        agent, res = self.investigate(script)
        rep = res["report"]
        self.assertEqual(res["status"], "SUCCESS")
        self.assertIn("no new code or evidence", rep.stop_reason)
        self.assertLessEqual(agent.llm.calls, m.STALL_ROUNDS + 2)

    def test_time_budget_triggers_wrap_up(self):
        m.WRAP_UP_RESERVE_S = 10 ** 6           # any budget is "almost used"
        try:
            agent, res = self.investigate(lambda n, p: final("INCONCLUSIVE", "LOW") if "time budget" in p else explore(),
                                          time_budget_s=60)
        finally:
            m.WRAP_UP_RESERVE_S = self._saved["WRAP_UP_RESERVE_S"]
        self.assertIn("WRAP UP NOW (time budget almost used)", agent.llm.prompts[0])
        self.assertIn("time budget", res["report"].stop_reason)

    def test_round_budget_forces_final(self):
        agent, res = self.investigate(lambda n, p: final("INCONCLUSIVE", "LOW") if "WRAP UP NOW" in p
                                      else explore(rng=f"{1 + 20 * n}-{20 + 20 * n}"), rounds=3)
        self.assertEqual(res["status"], "SUCCESS")
        self.assertIn("reply budget reached", res["report"].stop_reason)
        self.assertEqual(agent.llm.calls, 3)

    # ------------------------------------------------------------------ failures still produce a report
    def test_llm_timeouts_return_partial_report_from_ledger(self):
        agent, res = self.investigate(lambda n, p: explore() if n == 1 else timeout())
        rep = res["report"]
        self.assertEqual((res["status"], rep.completion, rep.produced_by), ("PARTIAL", "PARTIAL", "ledger_fallback"))
        self.assertEqual((rep.verdict, rep.confidence), ("INCONCLUSIVE", "LOW"))
        self.assertTrue(any(e.verified and e.stance == "SUPPORTS" for e in rep.evidence))
        self.assertEqual([(r.line_start, r.line_end) for r in rep.suspected_locations], [CITE])
        self.assertIn("timed out", res["error"])

    def test_small_wrap_up_call_used_when_endpoint_recovers(self):
        agent, res = self.investigate(lambda n, p: explore() if n == 1 else
                                      final("INCONCLUSIVE", "MEDIUM") if "must stop now" in p else timeout())
        rep = res["report"]
        self.assertEqual((res["status"], rep.produced_by), ("PARTIAL", "wrap_up_summary"))
        self.assertLess(len(agent.llm.prompts[-1]), m.SALVAGE_PROMPT_CHARS + 100)

    def test_ignored_wrap_up_returns_partial(self):
        agent, res = self.investigate(lambda n, p: "no final here" if "must stop now" in p else explore(), rounds=2)
        self.assertEqual(res["status"], "PARTIAL")
        self.assertIn("No FINAL after the wrap-up request", res["report"].stop_reason)

    def test_crash_returns_partial_report(self):
        agent = self.agent(lambda n, p: explore())
        agent._handle = lambda req: 1 / 0
        agent, res = self.investigate(None, agent=agent)
        self.assertEqual(res["status"], "PARTIAL")
        self.assertIn("ZeroDivisionError", res["report"].stop_reason)

    def test_malformed_final_is_repaired_cautiously(self):
        bad = ('FINAL: {"verdict": "LIKELY", "summary": "x", "findings": [{"description": "f", "finding_type": "BUG"}],'
               ' "ruled_out": "lv2_wr timing"}')
        agent, res = self.investigate(lambda n, p: explore() if n == 1 else bad)
        rep = res["report"]
        self.assertEqual((res["status"], rep.produced_by, rep.verdict), ("PARTIAL", "repaired_final", "INCONCLUSIVE"))
        self.assertEqual(rep.ruled_out, ["lv2_wr timing"])
        self.assertTrue(any("repaired automatically" in l for l in rep.limitations))

    # ------------------------------------------------------------------ output for the PM
    def test_report_serializes_and_summarizes_for_pm(self):
        agent, res = self.investigate(lambda n, p: explore() if n == 1 else final(
            "SUPPORTED", "HIGH", requests_for_other_agents=["check how the expected value is computed"]))
        rep = res["report"]
        self.assertEqual(AgentReport.model_validate_json(rep.model_dump_json()), rep)
        msg = rep.to_pm_message()
        self.assertTrue(msg.startswith("[UVM agent] H1: verdict=SUPPORTED"))
        self.assertIn("requests for other agents: check how the expected value is computed", msg)
        self.assertIn("[COMPLETE via model_final]", agent.last_transcript)

    def test_prompt_stays_within_budget(self):
        agent, res = self.investigate(lambda n, p: final("INCONCLUSIVE", "LOW") if "WRAP UP NOW" in p
                                      else explore(rng=f"{1 + 25 * n}-{25 + 25 * n}"), rounds=10)
        self.assertLessEqual(max(len(p) for p in agent.llm.prompts), m.MAX_PROMPT_CHARS)

    def test_log_file_line_paths_resolve(self):
        """Paths written the way the log writes them (../uvm/x.sv) still resolve."""
        out = self.agent()._handle({"kind": "lines", "file": "../uvm/cache_scoreboard_c.sv", "arg": "430-435"})
        self.assertIn("cache_scoreboard_c.sv lines 430-435", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
