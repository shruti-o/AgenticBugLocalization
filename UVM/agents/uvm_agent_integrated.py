"""UVM agent for the PM-orchestrated flow.

Generated from agents/uvm_agent.py (which is left unchanged): same requests, extractors and prompt
budget, but the run investigates ONE PM hypothesis and always ends with an AgentReport: a verdict
(SUPPORTED / REFUTED / INCONCLUSIVE), cited evidence checked against the lines actually shown, and
everything learned so far, even when the run is cut short by time, turn limits or LLM errors.
"""
import difflib
import json
import re
import time
from pathlib import Path

from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from agents.base_agent import BaseAgent
from tools.uvm_search import UVMSearch
from schemas.uvm_analysis import UVMFinding, SourceReference

AGENT_NAME = "UVM"

# ================================================================== PM contract
# What the LLM writes after 'FINAL:' (AgentConclusion) and what the PM receives (AgentReport = conclusion + run
# metadata filled in by code). Both agents use the same shapes so the PM can treat them uniformly.

Stance = Literal["SUPPORTS", "REFUTES", "NEUTRAL"]
Verdict = Literal["SUPPORTED", "REFUTED", "INCONCLUSIVE"]
Confidence = Literal["HIGH", "MEDIUM", "LOW"]


class Evidence(BaseModel):
    evidence_id: str = ""
    stance: Stance = "NEUTRAL"
    description: str
    source_references: list[SourceReference] = Field(default_factory=list)
    verified: bool = Field(default=False, description="Set by the agent code, not by you: leave false.")


class AgentConclusion(BaseModel):
    hypothesis_id: str = ""
    verdict: Verdict
    confidence: Confidence
    summary: str
    suspected_locations: list[SourceReference] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    findings: list[UVMFinding] = Field(default_factory=list)
    ruled_out: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    requests_for_other_agents: list[str] = Field(default_factory=list)
    suggested_hypotheses: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class AgentReport(AgentConclusion):
    agent: str = "UVM"
    hypothesis: str = ""
    completion: Literal["COMPLETE", "PARTIAL", "FAILED"] = "COMPLETE"
    stop_reason: str = ""
    produced_by: Literal["model_final", "repaired_final", "wrap_up_summary", "ledger_fallback", "none"] = "model_final"
    rounds_used: int = 0
    elapsed_s: float = 0.0
    files_examined: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)

    def to_pm_message(self, max_items=5):
        """Compact text for the PM's context window."""
        def refs(rs):
            return ", ".join(f"{r.file_path}:{r.line_start}-{r.line_end}" for r in rs[:3]) or "no reference"
        out = [f"[{self.agent} agent] {self.hypothesis_id or 'hypothesis'}: verdict={self.verdict} "
               f"confidence={self.confidence} completion={self.completion}"
               + (f" (stopped: {self.stop_reason})" if self.stop_reason else ""),
               f"summary: {self.summary}"]
        ev = sorted(self.evidence, key=lambda e: (not e.verified, e.stance == "NEUTRAL"))[:max_items]
        if ev:
            out.append("evidence:")
            out += [f" - {e.stance}{'' if e.verified else ' (unverified)'} {refs(e.source_references)}: "
                    f"{e.description}" for e in ev]
        if self.suspected_locations:
            out.append("suspected locations: " + refs(self.suspected_locations))
        for label, items in (("ruled out", self.ruled_out), ("open questions", self.open_questions),
                             ("requests for other agents", self.requests_for_other_agents),
                             ("suggested hypotheses", self.suggested_hypotheses)):
            if items:
                out.append(f"{label}: " + "; ".join(items[:max_items]))
        return "\n".join(out)


SCHEMA_JSON = json.dumps(AgentConclusion.model_json_schema(), separators=(",", ":"))

# Compact (no indentation) to keep the system prompt, which is re-sent every turn, small.

SYSTEM_PROMPT = """You are the UVM testbench investigator in a multi-agent debugging team. A project-manager agent (PM)
gives you ONE hypothesis about a failure seen in a UVM simulation. Your job is to gather evidence from
the testbench that supports or refutes it, and to judge whether the testbench's own expectation is
correct. You are NOT required to find the exact bug: ending with verdict INCONCLUSIVE plus well-cited
observations is a useful, expected outcome. You cannot see the UVM source until you request it.

To request code, output one or more lines in EXACTLY this format:
REQUEST: component | <path> | <name>       -> specific UVM component (sequence, driver, monitor, scoreboard, agent, etc.)
REQUEST: sequence_calls | <path> | <name>  -> all sequence calls referencing <name>
REQUEST: driver_ops    | <path> | <name>   -> driver-related methods and connections
REQUEST: monitor_ops   | <path> | <name>   -> monitor/sampling logic for <name>
REQUEST: scoreboard_ops| <path> | <name>   -> scoreboard comparison/handling for <name>
REQUEST: transaction_refs | <path> | <name>-> all references to transaction <name>
REQUEST: connections   | <path>            -> component construction, TLM connections
REQUEST: lines         | <path> | <start>-<end>   (or 'all')

Rules:
- Use file paths EXACTLY as listed in the code structure (relative, no 'uvm/' prefix).
- Up to 5 REQUEST lines per reply. Do not repeat a request you already made.
- Prefer narrow requests (or 'lines' with a small range) over whole files.
- Do not guess about code you have not seen.

FOCUS:
- Names in the log (packet fields, messages) come from this testbench, so search for them literally.
- The log's file(line) references (e.g. some_scoreboard.sv(433)) point at the exact lines that reported
  the error: start there.
- For a mismatching field, trace it: where it is declared, where the monitor samples it (which DUT
  interface signal), and how the scoreboard/predictor computes the expected value. Say whether the
  expectation matches the spec; if it does, the DUT is the likely culprit and the RTL agent should check
  the DUT signals the monitor samples.

EVERY reply that makes requests must start with:
NOTES: 1-3 short sentences on what you learned that matters for the hypothesis, citing file:line.
EVIDENCE: <SUPPORTS|REFUTES|NEUTRAL> | <file>:<start>-<end> | <what those lines show>
  (0-3 EVIDENCE lines per reply, ONLY for lines you were actually shown; stance is relative to the hypothesis)
Older code is removed from the conversation to save space, but your NOTES and EVIDENCE are kept. If the run is
cut short (time limit, errors), they are what gets reported to the PM, so record anything important there.

ENDING THE INVESTIGATION:
Reply with a line 'FINAL:' followed by ONE JSON object and nothing else (no markdown fences, no prose) that
conforms to this JSON Schema:

""" + SCHEMA_JSON + """

Rules for the JSON:
- verdict SUPPORTED or REFUTED only when code you were shown directly shows it; otherwise INCONCLUSIVE.
- confidence HIGH only when the cited lines directly show the behavior; LOW when it rests on inference.
- Every source reference must use the real file path and line numbers from the code you were shown.
  Never invent line numbers. Leave 'verified' false: the agent code checks every citation.
- suspected_locations: where the defect most likely is, if you have a candidate (may be empty).
- ruled_out: things you checked and found consistent with the spec.
- open_questions: what you could not determine.
- requests_for_other_agents: concrete checks for the RTL agent or the PM.
- suggested_hypotheses: new, more specific hypotheses the PM could assign next.
- If you did not locate the bug, still report every useful observation as evidence/findings.
- Use empty lists rather than omitting fields.
"""

REQUEST_RE = re.compile(r"REQUEST\s*:\s*(.+)", re.IGNORECASE)
FINAL_RE = re.compile(r"FINAL\s*:", re.IGNORECASE)

EVIDENCE_RE = re.compile(r"^\W*EVIDENCE\W*:\s*(.*)$", re.IGNORECASE)
LINE_NO_RE = re.compile(r"^\s*(\d+):")

# --- PM-task budgets and wrap-up ---
DEFAULT_ROUNDS = 8             # targeted hypotheses need fewer rounds than open-ended debugging
STALL_ROUNDS = 3               # wrap up after this many rounds without new code lines or new evidence
WRAP_UP_RESERVE_S = 150        # with a time budget, start wrapping up this long before the deadline
MAX_WRAP_UP_IGNORED = 1        # extra chances the model gets to answer FINAL after being told to wrap up
MAX_EVIDENCE = 25              # evidence ledger entries kept (oldest NEUTRAL dropped first)
MAX_EVIDENCE_BLOCK_CHARS = 2500

WRAP_UP_MSG = (
    "\n\nWRAP UP NOW ({reason}). Do not make more requests. Reply with 'FINAL:' and the JSON object, based on the "
    "code you have seen, your NOTES and your EVIDENCE. If you could not confirm or refute the hypothesis, use "
    "verdict INCONCLUSIVE, keep every useful observation as evidence or findings, list what you ruled out, and "
    "say in open_questions and requests_for_other_agents what should be checked next.")
NOTES_RE = re.compile(r"^\W*NOTES?\W*:\s*(.*)$", re.IGNORECASE)
FILE_REF_RE = re.compile(r"([\w./-]+\.(?:sv|svh|v|vh|txt))\s*(?::|,?\s+lines?\s*)\s*(\d+)(?:\s*-\s*(\d+))?",
                         re.IGNORECASE)

KIND_ALIASES = {
    "component": "component", "sequence_calls": "sequence_calls", "driver_ops": "driver_ops",
    "monitor_ops": "monitor_ops", "scoreboard_ops": "scoreboard_ops", "transaction_refs": "transaction_refs",
    "connections": "connections", "lines": "lines",
}
NEEDS_ARG = {"component", "sequence_calls", "driver_ops", "monitor_ops", "scoreboard_ops", "transaction_refs"}
GLOBAL_KINDS = set()              # no file-less request kinds in this agent
SOURCE_EXTS = (".sv", ".svh", ".v", ".vh")
INDEX_EXTS = SOURCE_EXTS + (".txt",)

# --- size limits (characters; roughly 4 characters per token) ---
MAX_REQUESTS_PER_ROUND = 5
MAX_BLOCK_LINES = 200
MAX_LINES_REQUEST = 150
MAX_SNIPPET_CHARS = 6000       # output of one request
MAX_ROUND_CODE_CHARS = 12000   # output of all requests in one round
MAX_LOG_CHARS = 5000           # log excerpt in the header
MAX_SPEC_CHARS = 8000          # specification in the header
MAX_PROMPT_CHARS = 22000       # whole user prompt per call (~5.5k tokens); older code is dropped to fit
MAX_NOTES_CHARS = 4000         # running NOTES kept across rounds (oldest dropped first)
MAX_NOTE_CHARS = 500           # one round's NOTES

# --- retry / termination ---
LLM_ATTEMPTS = 3
RETRY_SHRINK = 0.6             # each retry after a failed call uses 60% of the previous prompt budget
MIN_PROMPT_CHARS = 7000        # never shrink the budget below this (the header alone is ~5k)
RETRY_BACKOFF_S = 5
EXTRA_REPAIR_TURNS = 3
MAX_REPAIRS = 2
SALVAGE_WITH_LLM = True        # on failure, try one small "summarize what you found" call first
SALVAGE_PROMPT_CHARS = 9000

OMITTED = "[older code omitted to save space; your NOTES above keep what you learned; re-request if needed]"


def _cap(text, limit, what):
    text = text or ""
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... [{what} truncated: {len(text) - limit} more characters]"


def _strip_comments(lines):
    """Blank out // and /* */ comments (line count is preserved)."""
    out, in_block = [], False
    for s in lines:
        res, i = [], 0
        while i < len(s):
            if in_block:
                j = s.find("*/", i)
                if j < 0:
                    i = len(s)
                else:
                    in_block, i = False, j + 2
            elif s.startswith("//", i):
                break
            elif s.startswith("/*", i):
                in_block, i = True, i + 2
            else:
                res.append(s[i])
                i += 1
        out.append("".join(res))
    return out


class UVMIntegratedAgent(BaseAgent):
    def __init__(self, llm, uvm_directory):
        super().__init__(llm=llm, system_prompt=SYSTEM_PROMPT)
        self.search = UVMSearch(uvm_directory)
        self.uvm_root = Path(uvm_directory)
        self.files = {}  # relative path -> absolute path, built from what is actually on disk
        for p in self.uvm_root.rglob("*"):
            if p.is_file() and p.suffix.lower() in INDEX_EXTS:
                self.files[p.relative_to(self.uvm_root).as_posix()] = str(p)
        self._cache = {}           # abs path -> (raw_lines, code_lines)
        self.last_transcript = ""  # full conversation of the last run, for debugging

    # ------------------------------------------------------------------ main loop
    # ------------------------------------------------------------------ LLM call with shrinking retries
    def _ask(self, st, suffix=""):
        """Call the LLM; after each failure (timeout, rate limit, context too long), retry with a smaller prompt.
        The smaller budget is kept for the rest of the run so later rounds do not time out the same way."""
        last_err = None
        for a in range(LLM_ATTEMPTS):
            prompt = self._build_prompt(st, st["budget"] - len(suffix)) + suffix
            try:
                reply = self.llm.generate_text(system_prompt=self.system_prompt, user_prompt=prompt)
                if not reply or not reply.strip():
                    raise RuntimeError("empty reply from the LLM")
                return reply.strip()
            except Exception as e:                      # APITimeoutError, rate limits, etc.
                last_err = e
                print(f"LLM call failed ({type(e).__name__}: {e}); attempt {a + 1}/{LLM_ATTEMPTS}, "
                      f"prompt was {len(prompt)} chars")
                if a + 1 < LLM_ATTEMPTS:
                    time.sleep(RETRY_BACKOFF_S * (a + 1))
                    st["budget"] = max(MIN_PROMPT_CHARS, int(st["budget"] * RETRY_SHRINK))
        raise RuntimeError(f"LLM unavailable after {LLM_ATTEMPTS} attempts: {type(last_err).__name__}: {last_err}")

    # ------------------------------------------------------------------ prompt building / budget
    @staticmethod
    def _notes_block(st):
        if not st["notes"]:
            return ""
        return "[YOUR NOTES SO FAR]\n" + "\n".join(f"- (round {r}) {t}" for r, _, t in st["notes"])

    def _build_prompt(self, st, budget=MAX_PROMPT_CHARS):
        self._fit(st, budget)
        return self._assemble(st)

    @staticmethod
    def _forget(st, h):
        for k in h["keys"]:
            st["served"].discard(k)
        h["keys"] = []

    def _fit(self, st, budget):
        """Shrink the conversation until it fits the budget. Order: old code, old replies,
        the newest code, then whole old rounds. NOTES are kept; served keys are kept in sync."""
        history = st["history"]

        def over():
            return len(self._assemble(st)) - budget

        for h in history[:-1]:                          # 1. oldest code results
            if over() <= 0:
                return
            if h["code"] != OMITTED:
                h["code"] = OMITTED
                self._forget(st, h)
        for h in history[:-1]:                          # 2. old replies -> just their REQUEST lines
            if over() <= 0:
                return
            h["reply"] = self._compact_reply(h["reply"])
        if history and over() > 0:                      # 3. the newest code result
            h = history[-1]
            keep = max(1500, len(h["code"]) - over() - 100)
            if keep < len(h["code"]):
                h["code"] = h["code"][:keep] + "\n... [cut to fit the prompt; request a narrower range]"
                self._forget(st, h)
        while len(history) > 1 and over() > 0:          # 4. whole old rounds
            self._forget(st, history.pop(0))

    @staticmethod
    def _compact_reply(reply):
        if reply.startswith("[earlier reply shortened]"):
            return reply
        reqs = [l.strip() for l in reply.splitlines() if REQUEST_RE.search(l)]
        return "[earlier reply shortened]\n" + "\n".join(reqs)

    # ------------------------------------------------------------------ notes (survive trimming and failures)
    # ------------------------------------------------------------------ graceful failure
    def _canonical(self, name):
        rel, path = self._resolve_file(name)
        return rel if rel and rel != "AMBIGUOUS" else name

    def _parse_requests(self, reply):
        reqs, errors = [], []
        for line in reply.splitlines():
            m = REQUEST_RE.search(line.replace("`", "").replace("*", ""))
            if not m: continue
            parts = [p.strip().strip("'\"") for p in m.group(1).split("|")]
            kind = KIND_ALIASES.get(parts[0].lower().replace(" ", "_"))
            if kind is None:
                errors.append(f"Error: unknown request type '{parts[0]}'."
                              f"Valid types: {', '.join(sorted(set(KIND_ALIASES.values())))}.")
                continue
            if len(parts) < 2 or not parts[1]:
                errors.append(f"Error: '{kind}' request missing file path. Format: REQUEST: <type> | <path> | <arg>")
                continue
            arg = parts[2] if len(parts) > 2 else ""
            if kind in NEEDS_ARG and not arg:
                errors.append(f"Error: '{kind}' request for {parts[1]} needs a component/transaction name as 3rd field.")
                continue
            reqs.append({"kind": kind, "file": parts[1], "arg": arg})
        if len(reqs) > MAX_REQUESTS_PER_ROUND:
            errors.append(f"Note: only the first {MAX_REQUESTS_PER_ROUND} requests were served; ask for the rest in your next reply.")
            reqs = reqs[:MAX_REQUESTS_PER_ROUND]
        return reqs, errors

    def _resolve_file(self, name):
        name = name.strip().strip("`'\"").replace("\\", "/")
        while name.startswith("./"): name = name[2:]
        if name.startswith("uvm/"): name = name[len("uvm/"):]
        if name in self.files: return name, self.files[name]
        low = name.lower()
        for k in self.files:
            if k.lower() == low: return k, self.files[k]
        base = low.rsplit("/", 1)[-1]
        matches = [k for k in self.files if k.lower().rsplit("/", 1)[-1] == base]
        if len(matches) == 1: return matches[0], self.files[matches[0]]
        if len(matches) > 1: return "AMBIGUOUS", matches
        return None, None

    def _load(self, path):
        if path not in self._cache:
            raw = self.search.retrieve_lines(path, 1, 10 ** 9)
            code = _strip_comments(raw)
            self._cache[path] = (raw, code)
        return self._cache[path]

    # ------------------------------------------------------------------ dispatch
    def _handle(self, req):
        rel, path = self._resolve_file(req["file"])
        if rel == "AMBIGUOUS":
            return "Error: file name is ambiguous; use one of:\n" + "\n".join(sorted(path))
        if not path:
            close = difflib.get_close_matches(req["file"], list(self.files), n=5, cutoff=0.5)
            hint = ("Did you mean:\n" + "\n".join(close)) if close else ("Valid files:\n" + "\n".join(sorted(self.files)))
            return f"Error: file '{req['file']}' not found.\n{hint}"
        try:
            fn = {
                "component": self._component, "sequence_calls": self._sequence_calls, "driver_ops": self._driver_ops,
                "monitor_ops": self._monitor_ops, "scoreboard_ops": self._scoreboard_ops, "transaction_refs": self._transaction_refs,
                "connections": self._connections, "lines": self._lines,
            }[req["kind"]]
            out = fn(rel, path, req["arg"])
            if not (out or "").strip():
                out = (f"No lines in {rel} matched '{req['arg']}' for '{req['kind']}'. This extractor only returns "
                       "lines that contain the name together with a matching operation. Try "
                       f"'REQUEST: transaction_refs | {rel} | <name>' or a 'lines' range instead.")
        except Exception as e:
            out = f"Error while extracting: {type(e).__name__}: {e}"
        if len(out) > MAX_SNIPPET_CHARS:
            out = out[:MAX_SNIPPET_CHARS] + "\n... [truncated; request a narrower range]"
        return out

    # --- Extractors ----
    def _component(self, rel, path, name):
        return self.search.search_uvm_component(name, path)

    def _sequence_calls(self, rel, path, name):
        return self.search.extract_sequence_calls(name, path)

    def _driver_ops(self, rel, path, name):
        return self.search.extract_driver_operations(name, path)

    def _monitor_ops(self, rel, path, name):
        return self.search.extract_monitor_operations(name, path)

    def _scoreboard_ops(self, rel, path, name):
        return self.search.extract_scoreboard_operations(name, path)

    def _transaction_refs(self, rel, path, name):
        return self.search.search_transaction_references(name, path)

    def _connections(self, rel, path, _):
        return self.search.extract_component_connections(path)

    def _lines(self, rel, path, arg):
        raw, _ = self._load(path)
        n = len(raw)
        arg = (arg or "all").strip().lower()
        if arg == "all":
            s, e = 1, n
        elif re.fullmatch(r"\d+", arg):
            s = max(1, int(arg) - 10)
            e = int(arg) + 10
        else:
            m = re.fullmatch(r"(\d+)\s*-\s*(\d+)", arg)
            if not m:
                return "Error: use '<start>-<end>', a single line number, or 'all'."
            s, e = int(m.group(1)), int(m.group(2))
        s, e = max(1, s), min(e, n)
        if s > n or e < s:
            return f"Error: {rel} has only {n} lines."
        note = ""
        if e - s + 1 > MAX_LINES_REQUEST:
            e = s + MAX_LINES_REQUEST - 1
            note = f"\n... [limited to {MAX_LINES_REQUEST} lines per request; file has {n} lines]"
        return (f"-- {rel} lines {s}-{e} of {n} --\n" + self.search.retrieve_module_code(path, s, e) + note)

    # ================================================================== PM entry points
    def investigate(self, hypothesis, logs, spec, code_structure, hypothesis_id="H1", context="",
                    rounds=DEFAULT_ROUNDS, time_budget_s=None):
        """Investigate ONE hypothesis from the PM. Always returns
            {"status": "SUCCESS" | "PARTIAL" | "FAILED", "report": AgentReport, "error": str | None}
        SUCCESS: the model concluded (possibly after being asked to wrap up early).
        PARTIAL: the run was cut short; the report is rebuilt from what was learned, verdict at most as strong
                 as the recorded evidence allows. FAILED: even that failed; the report says why.
        `context` is optional PM text (e.g. evidence from other agents). `time_budget_s` is a soft wall-clock
        budget: the agent starts wrapping up WRAP_UP_RESERVE_S before it runs out."""
        t0 = time.time()
        logs = _cap(logs, MAX_LOG_CHARS, "log")
        self._spec = spec or ""
        hypothesis = (hypothesis or "").strip() or "(none given) Find what in the code explains the failure in the log."
        header = (
            f"HYPOTHESIS {hypothesis_id} (assigned by the PM):\n{hypothesis}\n\n"
            + (f"PM CONTEXT (from the PM / other agents; treat as leads, not facts):\n"
               f"{_cap(context, 2500, 'context')}\n\n" if context else "")
            + f"LOG CONTEXT:\n{logs}\n\n"
            f"UVM SPECIFICATION:\n{_cap(spec, MAX_SPEC_CHARS, 'specification')}\n\n"
            f"CODE STRUCTURE:\n{code_structure}\n\n"
            f"You have at most {rounds} replies. Start with NOTES/EVIDENCE lines and REQUEST lines, or end with "
            "'FINAL:' and the JSON object."
        )
        st = {
            "logs": logs, "header": header, "hyp": hypothesis, "hyp_id": hypothesis_id,
            "history": [], "served": set(), "requested": [], "notes": [], "last_reply": "",
            "budget": MAX_PROMPT_CHARS,
            "evidence": [],    # ledger: [{"stance", "description", "refs": [(file, s, e)], "round"}]
            "shown": {},       # canonical file -> set of line numbers the model has been shown
            "t0": t0, "deadline": (t0 + time_budget_s) if time_budget_s else None,
            "stall": 0, "rounds_used": 0,
        }
        try:
            return self._run(st, rounds)
        except Exception as e:  # a bug or unexpected error must not lose what was learned
            return self._finish_partial(st, f"Unexpected error: {type(e).__name__}: {e}")

    def investigate_llm_guided(self, logs, spec, code_structure, rounds=10, **_):
        """Open-ended investigation (no PM hypothesis), same report format."""
        return self.investigate(None, logs, spec, code_structure, hypothesis_id="OPEN", rounds=rounds)

    # ================================================================== main loop
    def _run(self, st, rounds):
        history, served = st["history"], st["served"]
        nudges = repairs = ignored = 0
        wrap_reason = None
        max_calls = rounds + EXTRA_REPAIR_TURNS + MAX_WRAP_UP_IGNORED

        for i in range(max_calls):
            st["rounds_used"] = i + 1
            wrap_reason = wrap_reason or self._wrap_up_reason(st, i, rounds)
            final_try = i == max_calls - 1
            try:
                reply = self._ask(st, WRAP_UP_MSG.format(reason=wrap_reason) if wrap_reason else "")
            except RuntimeError as e:
                return self._finish_partial(st, str(e))

            st["last_reply"] = reply
            print(f"[{AGENT_NAME}] reply (round {i + 1}{', wrap-up' if wrap_reason else ''}):\n{reply}\n")
            self._record_notes(st, reply, i + 1)
            new_evidence = self._record_evidence(st, reply, i + 1)

            if FINAL_RE.search(reply):
                body = FINAL_RE.split(reply, 1)[1]
                conclusion, err = self._parse_conclusion(body)
                if conclusion:
                    return self._finish(st, conclusion, "model_final", "COMPLETE",
                                        f"wrap-up: {wrap_reason}" if wrap_reason else "")
                if repairs >= MAX_REPAIRS or final_try:
                    return self._finish_partial(st, f"Invalid final output: {err}", raw_final=body)
                repairs += 1
                history.append({"reply": reply, "keys": [], "code":
                                f"Your FINAL output was rejected. {err}\n"
                                "Reply again with 'FINAL:' followed by a single JSON object that matches the schema."})
                continue

            if wrap_reason:                     # told to wrap up but did not
                if ignored >= MAX_WRAP_UP_IGNORED or final_try:
                    return self._finish_partial(st, f"No FINAL after the wrap-up request ({wrap_reason}).")
                ignored += 1
                history.append({"reply": self._compact_reply(reply), "keys": [], "code":
                                "No more requests are allowed. Reply now with 'FINAL:' and the JSON object."})
                continue

            reqs, errors = self._parse_requests(reply)
            if not reqs and not errors:
                nudges += 1
                if nudges > 2:
                    wrap_reason = "the replies contain no requests and no FINAL"
                history.append({"reply": reply, "keys": [], "code":
                                "Your reply had no 'REQUEST:' lines and no 'FINAL:' line. "
                                "Either make a request in the required format or reply with 'FINAL:'."})
                continue

            chunks, keys, used, new_lines, hits = list(errors), [], 0, 0, False
            for r in reqs:
                tag = f"[{r['kind']} | {r['file']} | {r['arg']}]"
                key = (r["kind"], r["file"].lower(), r["arg"])
                if key in served:
                    chunks.append(tag + "\nAlready provided earlier in this conversation; see above.")
                    continue
                if used >= MAX_ROUND_CODE_CHARS:
                    chunks.append(tag + "\nNot served: this round's output limit was reached. "
                                        "Request it again next turn if you still need it.")
                    continue
                out = self._handle(r)
                room = MAX_ROUND_CODE_CHARS - used
                if len(out) > room:
                    out = out[:room] + "\n... [cut: round output limit reached; request a narrower range]"
                else:
                    served.add(key)
                    keys.append(key)
                used += len(out)
                st["requested"].append((r["kind"], r["file"], r["arg"]))
                new_lines += self._record_shown(st, r, out)
                hits = hits or (r["kind"] == "search" and ("exact:" in out or "containing it" in out))
                chunks.append(tag + "\n" + out)
            history.append({"reply": reply, "keys": keys, "code": "\n\n".join(chunks)})
            st["stall"] = 0 if (new_lines or new_evidence or hits) else st["stall"] + 1

        return self._finish_partial(st, "Ran out of turns without a FINAL.")

    def _wrap_up_reason(self, st, i, rounds):
        if i >= rounds - 1:
            return "reply budget reached"
        if st["deadline"] and time.time() > st["deadline"] - WRAP_UP_RESERVE_S:
            return "time budget almost used"
        if st["stall"] >= STALL_ROUNDS:
            return f"no new code or evidence in the last {STALL_ROUNDS} rounds"
        return None

    # ================================================================== memory that survives trimming/failures
    def _assemble(self, st):
        parts = [st["header"]]
        for block in (self._notes_block(st), self._evidence_block(st)):
            if block:
                parts.append(block)
        for h in st["history"]:
            parts.append("[YOUR REPLY]\n" + h["reply"])
            parts.append("[CODE RETURNED]\n" + h["code"])
        return "\n\n".join(parts)

    def _evidence_block(self, st):
        if not st["evidence"]:
            return ""
        lines = [f"- E{n} {e['stance']} {', '.join(f'{f}:{s}-{t}' for f, s, t in e['refs']) or '(no ref)'}: "
                 f"{e['description']}" for n, e in enumerate(st["evidence"], 1)]
        return "[YOUR EVIDENCE SO FAR]\n" + _cap("\n".join(lines), MAX_EVIDENCE_BLOCK_CHARS, "evidence")

    def _record_notes(self, st, reply, rnd):
        pre = FINAL_RE.split(reply, 1)[0]
        lines, grabbing, kind = [], False, "notes"
        for line in pre.splitlines():
            if REQUEST_RE.search(line) or EVIDENCE_RE.match(line):
                grabbing = False
                continue
            m = NOTES_RE.match(line)
            if m:
                grabbing = True
                lines.append(m.group(1))
            elif grabbing and line.strip():
                lines.append(line.strip())
        if not lines:                                   # model ignored NOTES: keep its prose instead
            kind = "reasoning"
            lines = [l.strip() for l in pre.splitlines()
                     if l.strip() and not REQUEST_RE.search(l) and not EVIDENCE_RE.match(l)]
        text = " ".join(l for l in lines if l).strip()
        if len(text) < 15:
            return
        st["notes"].append((rnd, kind, _cap(text, MAX_NOTE_CHARS, "note")))
        while sum(len(t) for _, _, t in st["notes"]) > MAX_NOTES_CHARS and len(st["notes"]) > 1:
            st["notes"].pop(0)

    @staticmethod
    def _stance(text):
        t = text.strip().upper()
        if t.startswith("SUPPORT"):
            return "SUPPORTS"
        if t.startswith(("REFUT", "CONTRADICT", "AGAINST")):
            return "REFUTES"
        return "NEUTRAL"

    def _record_evidence(self, st, reply, rnd):
        """Parse 'EVIDENCE: stance | file:s-e | description' lines into the ledger. Returns how many were new."""
        added = 0
        for line in FINAL_RE.split(reply, 1)[0].splitlines():
            m = EVIDENCE_RE.match(line)
            if not m:
                continue
            parts = [p.strip() for p in m.group(1).split("|")]
            stance = self._stance(parts[0]) if parts else "NEUTRAL"
            refs = [(self._canonical(f), int(a), int(b or a)) for f, a, b in FILE_REF_RE.findall(m.group(1))][:4]
            desc = parts[-1] if len(parts) >= 3 else " ".join(parts[1:]) or m.group(1)
            if len(desc) < 10:
                continue
            item = {"stance": stance, "refs": refs, "description": _cap(desc, 400, "evidence"), "round": rnd}
            if any(e["stance"] == stance and e["refs"] == refs and e["description"][:60] == item["description"][:60]
                   for e in st["evidence"]):
                continue
            st["evidence"].append(item)
            added += 1
        while len(st["evidence"]) > MAX_EVIDENCE:
            idx = next((k for k, e in enumerate(st["evidence"]) if e["stance"] == "NEUTRAL"), 0)
            st["evidence"].pop(idx)
        return added

    def _record_shown(self, st, req, out):
        """Remember which source lines the model has actually seen (used to verify citations)."""
        if req["kind"] in GLOBAL_KINDS:
            return 0
        rel = self._canonical(req["file"])
        seen = st["shown"].setdefault(rel, set())
        before = len(seen)
        for line in out.splitlines():
            m = LINE_NO_RE.match(line)
            if m:
                seen.add(int(m.group(1)))
        return len(seen) - before

    # ================================================================== careful conclusion
    def _ref_ok(self, st, file_path, s, e):
        lines = st["shown"].get(self._canonical(file_path), set())
        lo, hi = min(s, e), max(s, e)
        return any(lo <= n <= hi for n in lines) if hi - lo < 2000 else False

    def _finish(self, st, conclusion, produced_by, completion, stop_reason):
        """Wrap a conclusion into an AgentReport: merge the evidence ledger, verify every citation against the
        lines the model was shown, and never let the verdict be stronger than the verified evidence."""
        data = conclusion.model_dump()
        data.update(agent=AGENT_NAME, hypothesis_id=st["hyp_id"], hypothesis=st["hyp"], completion=completion,
                    stop_reason=stop_reason, produced_by=produced_by, rounds_used=st["rounds_used"],
                    elapsed_s=round(time.time() - st["t0"], 1),
                    files_examined=sorted(f for f, ls in st["shown"].items() if ls),
                    notes=[f"(round {r}) {t}" for r, _, t in st["notes"]])
        report = AgentReport.model_validate(data)

        # 1. evidence recorded during the run but missing from the conclusion is kept, not lost
        have = {(e.stance, tuple((r.file_path, r.line_start, r.line_end) for r in e.source_references))
                for e in report.evidence}
        for n, e in enumerate(st["evidence"], 1):
            key = (e["stance"], tuple(e["refs"]))
            if key in have:
                continue
            report.evidence.append(Evidence(
                evidence_id=f"L{n}", stance=e["stance"],
                description=f"(recorded in round {e['round']}) {e['description']}",
                source_references=[SourceReference(file_path=f, line_start=s, line_end=t) for f, s, t in e["refs"]]))
        for n, e in enumerate(report.evidence, 1):
            e.evidence_id = e.evidence_id or f"E{n}"

        # 2. verify citations
        for e in report.evidence:
            e.verified = bool(e.source_references) and all(
                self._ref_ok(st, r.file_path, r.line_start, r.line_end) for r in e.source_references)
        bad = [f"{r.file_path}:{r.line_start}-{r.line_end}"
               for r in [*report.suspected_locations, *(r for f in report.findings for r in f.source_references)]
               if not self._ref_ok(st, r.file_path, r.line_start, r.line_end)]
        bad += [f"{r.file_path}:{r.line_start}-{r.line_end}" for e in report.evidence if not e.verified
                for r in e.source_references]
        if bad:
            report.limitations.append("Citations to lines the agent was never shown (treat with caution): "
                                      + ", ".join(sorted(set(bad))[:10]))

        # 3. the verdict may not be stronger than the verified evidence
        if report.verdict in ("SUPPORTED", "REFUTED"):
            want = "SUPPORTS" if report.verdict == "SUPPORTED" else "REFUTES"
            backed = any(e.verified and e.stance == want for e in report.evidence)
            if not backed and report.verdict == "SUPPORTED":
                backed = any(f.finding_type in ("POTENTIAL_BUG", "SPEC_DISCREPANCY") and f.source_references and
                             all(self._ref_ok(st, r.file_path, r.line_start, r.line_end) for r in f.source_references)
                             for f in report.findings)
            if not backed:
                report.limitations.append(f"Verdict downgraded from {report.verdict} to INCONCLUSIVE: no verified "
                                          f"evidence citing code the agent was shown.")
                report.verdict, report.confidence = "INCONCLUSIVE", "LOW"
        if bad and report.confidence == "HIGH":
            report.confidence = "MEDIUM"
            report.limitations.append("Confidence capped at MEDIUM because some citations could not be verified.")
        if completion != "COMPLETE" and report.confidence == "HIGH":
            report.confidence = "MEDIUM"
            report.limitations.append("Confidence capped at MEDIUM because the run ended early.")
        if completion != "COMPLETE" and st["requested"]:
            report.limitations.append(f"Investigation ended early after {len(st['requested'])} code request(s).")

        self._save_transcript(st, f"[{completion} via {produced_by}] {stop_reason}\n" + report.model_dump_json(indent=2))
        status = {"COMPLETE": "SUCCESS", "PARTIAL": "PARTIAL"}.get(completion, "FAILED")
        return {"status": status, "report": report, "error": None if status == "SUCCESS" else stop_reason}

    def _finish_partial(self, st, reason, raw_final=None):
        """The run was cut short: rebuild the best honest report from what was learned."""
        print(f"[{AGENT_NAME}] investigation stopped early: {reason}\nBuilding a partial report...")
        try:
            conclusion, how = None, None
            if raw_final:
                conclusion, how = self._lenient_conclusion(raw_final), "repaired_final"
            if conclusion is None and SALVAGE_WITH_LLM and (st["deadline"] is None or time.time() < st["deadline"]):
                conclusion, how = self._wrap_up_summary(st, reason), "wrap_up_summary"
            if conclusion is None:
                conclusion, how = self._ledger_conclusion(st, reason), "ledger_fallback"
            return self._finish(st, conclusion, how, "PARTIAL", reason)
        except Exception as e:  # last resort: still hand the PM a report
            self._save_transcript(st, f"[FAILED] {reason}\n[REPORT FAILED] {type(e).__name__}: {e}")
            report = AgentReport(
                agent=AGENT_NAME, hypothesis_id=st.get("hyp_id", ""), hypothesis=st.get("hyp", ""),
                verdict="INCONCLUSIVE", confidence="LOW", completion="FAILED", produced_by="none",
                summary=f"The {AGENT_NAME} agent could not complete or summarize its investigation.",
                stop_reason=f"{reason}; report building failed: {type(e).__name__}: {e}",
                rounds_used=st.get("rounds_used", 0), notes=[t for _, _, t in st.get("notes", [])])
            return {"status": "FAILED", "report": report, "error": report.stop_reason}

    def _wrap_up_summary(self, st, reason):
        """One small call (no history) asking the model to conclude from its notes, evidence and the last code."""
        last_code = st["history"][-1]["code"] if st["history"] else "(none)"
        seen = "\n".join(f"- {k} | {f} | {a}" for k, f, a in st["requested"][-30:]) or "(none)"
        prompt = (
            f"The investigation must stop now ({_cap(reason, 300, 'reason')}). Do NOT make requests.\n"
            "Reply with 'FINAL:' and the JSON object using ONLY the evidence below. If the hypothesis was neither "
            "confirmed nor refuted, use verdict INCONCLUSIVE and report what you observed, what you ruled out, and "
            "what should be checked next. State in limitations that the investigation ended early.\n\n"
            f"HYPOTHESIS {st['hyp_id']}: {st['hyp']}\n\n"
            f"LOG CONTEXT:\n{_cap(st['logs'], 2000, 'log')}\n\n"
            f"{self._notes_block(st) or '[YOUR NOTES SO FAR]'}\n\n"
            f"{self._evidence_block(st) or '[YOUR EVIDENCE SO FAR]'}\n\n"
            f"[CODE YOU REQUESTED DURING THE RUN]\n{seen}\n\n"
            f"[MOST RECENT CODE RETURNED]\n{_cap(last_code, 3500, 'code')}"
        )
        try:
            reply = (self.llm.generate_text(system_prompt=self.system_prompt,
                                            user_prompt=_cap(prompt, SALVAGE_PROMPT_CHARS, "prompt")) or "").strip()
        except Exception as e:
            print(f"[{AGENT_NAME}] wrap-up call failed ({type(e).__name__}: {e}); using the evidence ledger.")
            return None
        if not FINAL_RE.search(reply):
            return None
        body = FINAL_RE.split(reply, 1)[1]
        conclusion, _ = self._parse_conclusion(body)
        return conclusion or self._lenient_conclusion(body)

    def _ledger_conclusion(self, st, reason):
        """No LLM: an INCONCLUSIVE conclusion built from the recorded notes and evidence."""
        notes = [n for n in st["notes"] if n[1] == "notes"] or st["notes"]
        findings = []
        for n, (rnd, kind, text) in enumerate(notes, 1):
            refs = [SourceReference(file_path=self._canonical(f), line_start=int(a), line_end=int(b or a))
                    for f, a, b in FILE_REF_RE.findall(text)][:5]
            findings.append(UVMFinding(
                finding_id=f"N{n}", description=text, finding_type="OBSERVATION", source_references=refs,
                explanation=f"Recorded by the agent in round {rnd} "
                            f"({'its NOTES' if kind == 'notes' else 'its reasoning text'}); not a concluded analysis."))
        sup = [e for e in st["evidence"] if e["stance"] == "SUPPORTS" and e["refs"]
               and all(self._ref_ok(st, *r) for r in e["refs"])]
        suspected = [SourceReference(file_path=f, line_start=s, line_end=t) for e in sup for f, s, t in e["refs"]][:3]
        last_tags = re.findall(r"^\[([^\]\n]+)\]$", st["history"][-1]["code"], re.M) if st["history"] else []
        counts = {k: sum(e["stance"] == k for e in st["evidence"]) for k in ("SUPPORTS", "REFUTES", "NEUTRAL")}
        return AgentConclusion(
            hypothesis_id=st["hyp_id"], verdict="INCONCLUSIVE", confidence="LOW",
            summary=(f"Investigation of {st['hyp_id']} stopped early ({_cap(reason, 200, 'reason')}) before the agent "
                     f"concluded. Recorded evidence: {counts['SUPPORTS']} supporting, {counts['REFUTES']} refuting, "
                     f"{counts['NEUTRAL']} neutral; {len(notes)} working note(s)."),
            suspected_locations=suspected,
            findings=findings,
            open_questions=[f"The agent did not reach a conclusion: {reason}"]
                           + ([f"Code returned in the last round but never analyzed: {', '.join(last_tags[:8])}"]
                              if last_tags else []),
            suggested_hypotheses=[],
            limitations=["Built from the agent's working notes and evidence lines, not from a concluded analysis."]
                        + (["suspected_locations come from SUPPORTS evidence lines only."] if suspected else []),
        )

    def _parse_conclusion(self, text):
        body = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.MULTILINE).strip()
        start, end = body.find("{"), body.rfind("}")
        if start < 0 or end <= start:
            return None, "No JSON object found after 'FINAL:'."
        try:
            return AgentConclusion.model_validate_json(body[start:end + 1]), None
        except ValidationError as e:
            return None, f"JSON did not match the schema:\n{_cap(str(e), 1500, 'errors')}"
        except ValueError as e:
            return None, f"Invalid JSON: {e}"

    def _lenient_conclusion(self, body):
        """Accept a FINAL that is valid JSON but breaks the schema: fill gaps, drop bad items, stay cautious."""
        body = re.sub(r"^```(?:json)?\s*|\s*```$", "", body.strip(), flags=re.MULTILINE).strip()
        start, end = body.find("{"), body.rfind("}")
        if start < 0 or end <= start:
            return None
        try:
            data = json.loads(body[start:end + 1])
        except ValueError:
            return None
        if not isinstance(data, dict):
            return None
        fixes = []
        verdict = str(data.get("verdict", "")).upper()
        if verdict not in ("SUPPORTED", "REFUTED", "INCONCLUSIVE"):
            data["verdict"] = "INCONCLUSIVE"
            fixes.append(f"verdict {verdict or '(missing)'} -> INCONCLUSIVE")
        else:
            data["verdict"] = verdict
        conf = str(data.get("confidence", "")).upper()
        data["confidence"] = conf if conf in ("HIGH", "MEDIUM", "LOW") else "LOW"
        data["summary"] = str(data.get("summary") or data.get("task_summary") or "Partial conclusion.")
        refs_ok = lambda rs: [r for r in rs or [] if isinstance(r, dict) and {"file_path", "line_start", "line_end"} <= r.keys()]
        lists = ("ruled_out", "open_questions", "requests_for_other_agents", "suggested_hypotheses", "limitations")
        for f in lists:
            v = data.get(f)
            data[f] = [str(x) for x in v] if isinstance(v, list) else ([str(v)] if v else [])
        data["suspected_locations"] = refs_ok(data.get("suspected_locations"))
        ev = []
        for e in data.get("evidence") or []:
            if isinstance(e, dict) and e.get("description"):
                ev.append({"evidence_id": str(e.get("evidence_id", "")), "stance": self._stance(str(e.get("stance", ""))),
                           "description": str(e["description"]), "source_references": refs_ok(e.get("source_references"))})
        data["evidence"] = ev
        findings = []
        for n, f in enumerate(data.get("findings") or [], 1):
            if not isinstance(f, dict):
                continue
            f.setdefault("finding_id", f"F{n}")
            f.setdefault("description", "")
            f.setdefault("explanation", "")
            if f.get("finding_type") not in UVMFinding.model_fields["finding_type"].annotation.__args__:
                f["finding_type"] = "OBSERVATION"
            f["source_references"] = refs_ok(f.get("source_references"))
            try:
                findings.append(UVMFinding.model_validate(f))
            except ValidationError:
                fixes.append(f"dropped malformed finding {f.get('finding_id')}")
        data["findings"] = findings
        data["limitations"].append("FINAL JSON was repaired automatically" + (f" ({'; '.join(fixes)})" if fixes else "") + ".")
        try:
            return AgentConclusion.model_validate(data)
        except ValidationError:
            return None

    def _save_transcript(self, st, final_reply):
        self.last_transcript = self._assemble(st) + "\n\n[FINAL REPLY]\n" + final_reply
