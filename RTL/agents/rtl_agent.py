import difflib
import json
import re
import time
from pathlib import Path

from pydantic import ValidationError

from agents.base_agent import BaseAgent
from tools.rtl_search import RTLSearch
from schemas.rtl_analysis import RTLAnalysis, RTLFinding, SourceReference

# Compact (no indentation) to keep the system prompt, which is re-sent every turn, small.
SCHEMA_JSON = json.dumps(RTLAnalysis.model_json_schema(), separators=(",", ":"))

SYSTEM_PROMPT = """You are an RTL debugging assistant. You cannot see the RTL source until you request it.

To request code, output one or more lines in EXACTLY this format (no other words on the line):
REQUEST: assignments | <path> | <signal>    -> every assignment to <signal>, with its enclosing always block
REQUEST: always      | <path> | <signal>    -> every always block that mentions <signal>
REQUEST: references  | <path> | <signal>    -> every line that mentions <signal>
REQUEST: conditions  | <path> | <signal>    -> assignments to <signal> with nearby if/case conditions (heuristic)
REQUEST: states      | <path>               -> parameter/localparam/enum/state declarations
REQUEST: modules     | <path>               -> modules defined in the file, with line ranges
REQUEST: connections | <path> | <name>      -> instantiations whose ports/instance/type mention <name>
REQUEST: lines       | <path> | <start>-<end>   (or 'all')
REQUEST: search      | <name or keyword>    -> search ALL RTL files at once: exact matches, identifiers containing
                                               the keyword, and (if absent) RTL signals related by meaning

Rules:
- Use file paths EXACTLY as listed in the code structure (relative, no 'design/' prefix).
- lv1/correct_fsm_lv1.txt (if present) is a reference FSM description; read it with a 'lines' request.
- Up to 5 REQUEST lines per reply. Do not repeat a request you already made.
- Prefer narrow requests (assignments/always/references, or 'lines' with a small range) over whole files.
- Do not guess about code you have not seen.

LOG NAMES ARE NOT RTL NAMES (reason before you search):
- The log comes from a UVM testbench. Names in it (transaction/packet fields such as 'expected.some_field',
  scoreboard messages, class names) usually do NOT exist in the RTL. The RTL implements the same behavior with
  its own signals, named differently.
- For each failing item in the log, first decide: is this an RTL signal or a testbench field? The LOG -> RTL
  NAME MAPPING section of the first message tells you whether each log name exists in the RTL.
- If it is not an RTL signal, translate it: break the name into concepts (e.g. who/what/which property), find
  the spec passage that describes that behavior, and identify the RTL signals the spec names for it (buses,
  strobes, done/handshake signals, state variables). Then investigate THOSE signals.
- Never search for the same missing name in file after file. Use 'search' once; if it is not in the RTL,
  move on to the translated signals.
- In your first reply, before any request, write a line 'MAPPING:' stating which RTL signals you will
  investigate for the failing log item and why (cite the spec passage or mapping hint).

NOTES (required whenever you make requests):
Start every reply that makes requests with a line 'NOTES:' followed by 1-3 short sentences recording what you
learned from the code just shown that matters for the bug, citing file:line (e.g. lv1/foo.sv:120-135).
Older code is removed from the conversation to save space, but your NOTES are kept, so write down anything
you will need later.

OUTPUT FORMAT:
When you have enough evidence, reply with a line 'FINAL:' followed by ONE JSON object and nothing else
(no markdown fences, no prose before or after) that conforms to this JSON Schema:

""" + SCHEMA_JSON + """

Guidelines for the JSON:
- Every finding must cite source_references with the real file_path (relative path as listed), line_start
  and line_end taken from the code you were shown. Never invent line numbers.
- Use finding_type INFORMATION_GAP for things you could not verify, and list them in missing_information.
- Use SPEC_DISCREPANCY only when you can point to both the spec text and the RTL lines.
- If you did not confirm a bug, still report what you observed as OBSERVATION findings.
- Use empty lists rather than omitting fields.
"""

REQUEST_RE = re.compile(r"REQUEST\s*:\s*(.+)", re.IGNORECASE)
FINAL_RE = re.compile(r"FINAL\s*:", re.IGNORECASE)
NOTES_RE = re.compile(r"^\W*(?:NOTES?|MAPPING)\W*:\s*(.*)$", re.IGNORECASE)
IDENT_RE = re.compile(r"[A-Za-z_]\w*")
LOG_TOKEN_RE = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*")
FILE_REF_RE = re.compile(r"([\w./-]+\.(?:sv|svh|v|vh|txt))\s*(?::|,?\s+lines?\s*)\s*(\d+)(?:\s*-\s*(\d+))?",
                         re.IGNORECASE)
ALWAYS_RE = re.compile(r"\s*always(_ff|_comb|_latch)?\b")
TOKEN_RE = re.compile(r"\b(begin|end|case|casez|casex|endcase)\b")

KIND_ALIASES = {
    "assignments": "assignments", "assignment": "assignments", "assign": "assignments",
    "always": "always", "always_block": "always", "always_blocks": "always",
    "references": "references", "reference": "references", "refs": "references",
    "conditions": "conditions", "conditional": "conditions", "conditional_assignments": "conditions",
    "states": "states", "state": "states",
    "modules": "modules", "module": "modules",
    "connections": "connections", "connection": "connections", "instances": "connections",
    "lines": "lines", "line": "lines", "file": "lines",
    "search": "search", "find": "search", "grep": "search", "global_search": "search",
}
NEEDS_ARG = {"assignments", "always", "references", "conditions", "connections"}
GLOBAL_KINDS = {"search"}          # requests that take no file path: REQUEST: search | <term>
SOURCE_EXTS = (".sv", ".svh", ".v", ".vh")

# Concept vocabulary used to relate log/testbench names to RTL names by meaning. Keys are name fragments
# that appear in log or RTL identifiers; values are word stems that express the same idea (matched as
# prefixes of identifier parts and of spec words). Cache/bus/MESI oriented; extend for other designs.
CONCEPT_SYNONYMS = {
    "proc": ["proc", "cpu", "core"], "cpu": ["cpu", "proc", "core"], "core": ["core", "cpu", "proc"],
    "evict": ["evict", "replac", "victim", "writeback", "lru"],
    "replace": ["replac", "evict", "victim", "lru"], "victim": ["victim", "evict", "replac"],
    "writeback": ["writeback", "evict", "dirty"], "wb": ["writeback", "evict"],
    "dirty": ["dirty", "modif"], "modified": ["modif", "dirty"], "mod": ["modif", "dirty"],
    "blk": ["blk", "block"], "block": ["block", "blk"], "line": ["line", "blk", "block"],
    "addr": ["addr"], "address": ["addr"], "data": ["data"],
    "rd": ["rd", "read"], "read": ["read", "rd"], "wr": ["wr", "write"], "write": ["write", "wr"],
    "rdx": ["rdx", "read exclusive"], "inv": ["inv", "invalid"], "invalid": ["invalid", "inv"],
    "invalidate": ["invalid", "inv"], "excl": ["exclusive", "excl"], "exclusive": ["exclusive", "excl"],
    "shared": ["shared"], "snoop": ["snoop"], "bus": ["bus"], "sbus": ["bus"], "req": ["req", "request"],
    "gnt": ["gnt", "grant"], "grant": ["grant", "gnt"], "hit": ["hit"], "miss": ["miss"],
    "done": ["done", "ack"], "ack": ["ack", "done"], "state": ["state", "mesi"], "mesi": ["mesi", "state"],
    "lv1": ["lv1", "l1"], "lv2": ["lv2", "l2"], "l1": ["lv1", "l1"], "l2": ["lv2", "l2"],
    "mem": ["mem", "memory"], "free": ["free"], "lru": ["lru", "replac"],
}
# Fragments too generic to identify a concept on their own.
GENERIC_PARTS = {"i", "o", "in", "out", "reg", "sig", "val", "value", "en", "n", "q", "d", "c", "s", "the",
                 "expected", "actual", "obs", "exp", "pkt", "packet", "flag", "num", "is", "of", "to"}
SV_KEYWORDS = {
    "module", "endmodule", "input", "output", "inout", "wire", "reg", "logic", "always", "always_ff",
    "always_comb", "always_latch", "begin", "end", "if", "else", "case", "casez", "casex", "endcase",
    "assign", "parameter", "localparam", "posedge", "negedge", "or", "and", "not", "default", "integer",
    "genvar", "generate", "endgenerate", "for", "while", "function", "endfunction", "task", "endtask",
    "initial", "typedef", "enum", "struct", "packed", "signed", "unsigned", "bit", "int", "include", "define",
}
MAX_MAPPING_CHARS = 3000       # LOG -> RTL NAME MAPPING block in the header
MAX_LOG_NAMES = 6              # log names analysed in that block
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


class RTLAgent(BaseAgent):
    def __init__(self, llm, rtl_directory):
        super().__init__(llm=llm, system_prompt=SYSTEM_PROMPT)
        self.search = RTLSearch(rtl_directory)
        self.rtl_root = Path(rtl_directory)
        self.files = {}  # relative path -> absolute path, built from what is actually on disk
        for p in self.rtl_root.rglob("*"):
            if p.is_file() and p.suffix.lower() in INDEX_EXTS:
                self.files[p.relative_to(self.rtl_root).as_posix()] = str(p)
        self._cache = {}           # abs path -> (raw_lines, code_lines, always_ranges)
        self.last_transcript = ""  # full conversation of the last run, for debugging
        self._ident_index = None   # identifier -> {rel path: [line numbers]}, built on first use
        self._spec = ""

    # ------------------------------------------------------------------ main loop
    def investigate_llm_guided(self, logs, spec, code_structure, rounds=10, allowed_files=None):
        """Returns {"status": "SUCCESS", "result": RTLAnalysis}
        or, if the run could not finish, {"status": "PARTIAL", "result": RTLAnalysis, "error": ...}
        built from what the agent had learned so far. "FAILED" is returned only if even that fails."""
        # allowed_files is accepted for backward compatibility but unused: the index comes from disk.
        logs = _cap(logs, MAX_LOG_CHARS, "log")
        self._spec = spec or ""    # used to relate log names to RTL signals by meaning
        header = (
            f"LOG CONTEXT:\n{logs}\n\n"
            f"RTL SPECIFICATION:\n{_cap(spec, MAX_SPEC_CHARS, 'specification')}\n\n"
            f"CODE STRUCTURE:\n{code_structure}\n\n"
            f"{self._mapping_block(logs)}"
            "Request the code you need using the REQUEST format (starting with a NOTES: line), or give your "
            "findings with 'FINAL:' followed by the JSON object described in the system prompt."
        )
        st = {
            "logs": logs, "header": header,
            "history": [],     # [{"reply", "keys", "code"}]: what is still shown to the model
            "served": set(),   # request keys whose code is still visible in history
            "requested": [],   # every request served during the run, (kind, file, arg)
            "notes": [],       # [(round, "notes" | "reasoning", text)]: survives history trimming
            "last_reply": "",
            "budget": MAX_PROMPT_CHARS,  # lowered after timeouts
        }
        try:
            return self._loop(st, rounds)
        except Exception as e:  # a bug or unexpected error must not throw away what was learned
            return self._salvage(st, f"Unexpected error: {type(e).__name__}: {e}")

    def _loop(self, st, rounds):
        history, served = st["history"], st["served"]
        nudges = repairs = 0
        max_i = rounds + EXTRA_REPAIR_TURNS   # extra turns exist only to repair a bad FINAL

        for i in range(max_i):
            last = i >= rounds - 1            # no more code requests from here on
            final_try = i == max_i - 1        # absolutely the last call
            suffix = ("\n\nThis is your LAST turn. Do not make more requests. Reply with 'FINAL:' followed by "
                      "the JSON object, based on the code seen so far and your NOTES." if last else "")
            try:
                reply = self._ask(st, suffix)
            except RuntimeError as e:
                return self._salvage(st, str(e))

            st["last_reply"] = reply
            print(f"LLM reply (round {i + 1}):\n{reply}\n")
            self._record_notes(st, reply, i + 1)

            if FINAL_RE.search(reply):
                body = FINAL_RE.split(reply, 1)[1]
                analysis, err = self._parse_final(body)
                if analysis:
                    self._save_transcript(st, reply)
                    return {"status": "SUCCESS", "result": analysis}
                if repairs >= MAX_REPAIRS or final_try:
                    return self._salvage(st, f"Invalid final output: {err}", raw_final=body)
                repairs += 1
                history.append({"reply": reply, "keys": [], "code":
                                f"Your FINAL output was rejected. {err}\n"
                                "Reply again with 'FINAL:' followed by a single JSON object that matches the schema."})
                continue

            if final_try:
                return self._salvage(st, "No 'FINAL:' by the last round.")

            if last:
                history.append({"reply": reply, "keys": [], "code":
                                "No more requests are allowed. Reply now with 'FINAL:' and the JSON object."})
                continue

            reqs, errors = self._parse_requests(reply)

            if not reqs and not errors:
                if nudges >= 2:
                    return self._salvage(st, "Model never produced FINAL JSON.")
                nudges += 1
                history.append({"reply": reply, "keys": [], "code":
                                "Your reply had no 'REQUEST:' lines and no 'FINAL:' line. "
                                "Either make a request in the required format or reply with 'FINAL:'."})
                continue

            chunks, keys, used = list(errors), [], 0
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
                    served.add(key)   # only fully served results count as "already provided"
                    keys.append(key)
                used += len(out)
                st["requested"].append((r["kind"], r["file"], r["arg"]))
                chunks.append(tag + "\n" + out)
            history.append({"reply": reply, "keys": keys, "code": "\n\n".join(chunks)})

        return self._salvage(st, "Max rounds reached.")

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

    def _assemble(self, st):
        parts = [st["header"]]
        notes = self._notes_block(st)
        if notes:
            parts.append(notes)
        for h in st["history"]:
            parts.append("[YOUR REPLY]\n" + h["reply"])
            parts.append("[CODE RETURNED]\n" + h["code"])
        return "\n\n".join(parts)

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
    def _record_notes(self, st, reply, rnd):
        pre = FINAL_RE.split(reply, 1)[0]
        lines, grabbing, kind = [], False, "notes"
        for line in pre.splitlines():
            if REQUEST_RE.search(line):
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
            lines = [l.strip() for l in pre.splitlines() if l.strip() and not REQUEST_RE.search(l)]
        text = " ".join(l for l in lines if l).strip()
        if len(text) < 15:
            return
        st["notes"].append((rnd, kind, _cap(text, MAX_NOTE_CHARS, "note")))
        while sum(len(t) for _, _, t in st["notes"]) > MAX_NOTES_CHARS and len(st["notes"]) > 1:
            st["notes"].pop(0)

    # ------------------------------------------------------------------ graceful failure
    def _salvage(self, st, reason, raw_final=None):
        """Turn whatever was learned into an RTLAnalysis instead of returning a bare error."""
        print(f"Investigation stopped early: {reason}\nSalvaging partial findings...")
        analysis, method = None, None
        try:
            if raw_final:
                analysis = self._lenient_final(raw_final, reason)
                method = "repaired_final_json" if analysis else None
            if analysis is None and SALVAGE_WITH_LLM:
                analysis = self._llm_summary(st, reason)
                method = "llm_summary" if analysis else None
            if analysis is None:
                analysis, method = self._fallback_analysis(st, reason), "notes_only"
        except Exception as e:
            self._save_transcript(st, f"[STOPPED EARLY] {reason}\n[SALVAGE FAILED] {type(e).__name__}: {e}")
            return {"status": "FAILED", "error": reason, "salvage_error": f"{type(e).__name__}: {e}",
                    "notes": [t for _, _, t in st["notes"]], "raw": st["last_reply"]}
        self._save_transcript(st, f"[STOPPED EARLY] {reason}\n[PARTIAL RESULT via {method}]\n"
                                  + analysis.model_dump_json(indent=2))
        return {"status": "PARTIAL", "error": reason, "salvaged_by": method,
                "result": analysis, "raw": st["last_reply"]}

    def _llm_summary(self, st, reason):
        """One small call (no history) asking the model to write FINAL from its notes and the last code."""
        last_code = st["history"][-1]["code"] if st["history"] else "(none)"
        notes = self._notes_block(st) or "[YOUR NOTES SO FAR]\n(none)"
        seen = "\n".join(f"- {k} | {f} | {a}" for k, f, a in st["requested"][-40:]) or "(none)"
        prompt = (
            f"The investigation must stop now ({_cap(reason, 300, 'reason')}).\n"
            "Do NOT make requests. Using ONLY the evidence below, reply with 'FINAL:' and the JSON object.\n"
            "If no bug was confirmed, report what you observed as OBSERVATION findings and what you could not "
            "verify as INFORMATION_GAP findings. Put suspected causes in potential_root_causes marked "
            "'(unverified)'. State in limitations that the investigation ended early.\n\n"
            f"LOG CONTEXT:\n{_cap(st['logs'], 2500, 'log')}\n\n"
            f"{notes}\n\n"
            f"[CODE YOU REQUESTED DURING THE RUN]\n{seen}\n\n"
            f"[MOST RECENT CODE RETURNED]\n{_cap(last_code, 4000, 'code')}\n\n"
            f"[YOUR LAST REPLY]\n{_cap(st['last_reply'], 1000, 'reply')}"
        )
        prompt = _cap(prompt, SALVAGE_PROMPT_CHARS, "prompt")
        try:
            reply = (self.llm.generate_text(system_prompt=self.system_prompt, user_prompt=prompt) or "").strip()
        except Exception as e:
            print(f"Salvage LLM call failed ({type(e).__name__}: {e}); falling back to notes.")
            return None
        if not FINAL_RE.search(reply):
            return None
        body = FINAL_RE.split(reply, 1)[1]
        analysis, _ = self._parse_final(body)
        return analysis or self._lenient_final(body, reason)

    def _lenient_final(self, body, reason):
        """Accept a FINAL JSON that is valid JSON but breaks the schema: fill gaps, drop bad findings."""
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
        data.setdefault("task_summary", "Partial analysis (investigation ended early).")
        for f in ("relevant_modules", "findings", "potential_root_causes", "missing_information",
                  "recommended_next_steps", "limitations"):
            if not isinstance(data.get(f), list):
                data[f] = []
        findings = []
        for n, f in enumerate(data["findings"], 1):
            if not isinstance(f, dict):
                continue
            f.setdefault("finding_id", f"F{n}")
            f.setdefault("description", "")
            f.setdefault("explanation", "")
            if f.get("finding_type") not in RTLFinding.model_fields["finding_type"].annotation.__args__:
                f["finding_type"] = "OBSERVATION"
            f["source_references"] = [r for r in f.get("source_references") or []
                                      if isinstance(r, dict) and {"file_path", "line_start", "line_end"} <= r.keys()]
            try:
                findings.append(RTLFinding.model_validate(f))
            except ValidationError:
                continue
        data["findings"] = findings
        for f in ("relevant_modules", "potential_root_causes", "missing_information",
                  "recommended_next_steps", "limitations"):
            data[f] = [str(x) for x in data[f]]
        data["limitations"].append(f"Final JSON was repaired automatically after: {_cap(reason, 300, 'reason')}")
        try:
            return RTLAnalysis.model_validate(data)
        except ValidationError:
            return None

    def _fallback_analysis(self, st, reason):
        """No LLM needed: build the report from the recorded notes and the requests that were served."""
        notes = [n for n in st["notes"] if n[1] == "notes"] or st["notes"]
        findings = []
        for n, (rnd, kind, text) in enumerate(notes, 1):
            refs = [SourceReference(file_path=self._canonical(f), line_start=int(a), line_end=int(b or a))
                    for f, a, b in FILE_REF_RE.findall(text)][:5]
            findings.append(RTLFinding(
                finding_id=f"N{n}", description=text, finding_type="OBSERVATION", source_references=refs,
                explanation=f"Recorded by the agent in round {rnd} "
                            f"({'its NOTES' if kind == 'notes' else 'its reasoning text'}); "
                            "not confirmed by a final analysis."))
        findings.append(RTLFinding(
            finding_id="GAP1", description="The investigation ended before a final analysis was produced.",
            finding_type="INFORMATION_GAP", explanation=reason))
        last_tags = re.findall(r"^\[([^\]\n]+)\]$", st["history"][-1]["code"], re.M) if st["history"] else []
        return RTLAnalysis(
            task_summary=f"Partial results: the investigation stopped early ({_cap(reason, 200, 'reason')}). "
                         f"{len(notes)} observation(s) were recovered from the agent's notes; no bug was confirmed.",
            relevant_modules=sorted({self._canonical(f) for _, f, _ in st["requested"]}),
            findings=findings,
            potential_root_causes=[],
            missing_information=[reason],
            recommended_next_steps=(
                [f"Review the code the model received but never analyzed: {', '.join(last_tags[:10])}"]
                if last_tags else []) + ["Re-run the investigation (the notes above can seed a hypothesis)."],
            limitations=["The run ended early; findings are the agent's working notes, not a verified analysis.",
                         f"Requests served before stopping: {len(st['requested'])}."],
        )

    def _canonical(self, name):
        rel, path = self._resolve_file(name)
        return rel if rel and rel != "AMBIGUOUS" else name

    def _save_transcript(self, st, final_reply):
        self.last_transcript = self._assemble(st) + "\n\n[FINAL REPLY]\n" + final_reply

    def _parse_final(self, text):
        """Extract and validate the JSON object after 'FINAL:'. Returns (RTLAnalysis | None, error | None)."""
        body = text.strip()
        body = re.sub(r"^```(?:json)?\s*|\s*```$", "", body, flags=re.MULTILINE).strip()
        start, end = body.find("{"), body.rfind("}")
        if start < 0 or end <= start:
            return None, "No JSON object found after 'FINAL:'."
        try:
            return RTLAnalysis.model_validate_json(body[start:end + 1]), None
        except ValidationError as e:
            return None, f"JSON did not match the schema:\n{e}"
        except ValueError as e:
            return None, f"Invalid JSON: {e}"

    # ------------------------------------------------------------------ parsing
    def _parse_requests(self, reply):
        reqs, errors = [], []
        for line in reply.splitlines():
            m = REQUEST_RE.search(line.replace("`", "").replace("*", ""))
            if not m:
                continue
            parts = [p.strip().strip("'\"") for p in m.group(1).split("|")]
            kind = KIND_ALIASES.get(parts[0].lower().replace(" ", "_"))
            if kind is None:
                errors.append(f"Error: unknown request type '{parts[0]}'. "
                              f"Valid types: {', '.join(sorted(set(KIND_ALIASES.values())))}.")
                continue
            if kind in GLOBAL_KINDS:
                term = next((p for p in parts[1:] if p), "")
                if not term:
                    errors.append("Error: 'search' needs a name or keyword. Format: REQUEST: search | <term>")
                else:
                    reqs.append({"kind": kind, "file": "*", "arg": term})
                continue
            if len(parts) < 2 or not parts[1]:
                errors.append(f"Error: '{kind}' request is missing the file path. "
                              "Format: REQUEST: <type> | <path> | <arg>")
                continue
            arg = parts[2] if len(parts) > 2 else ""
            if kind in NEEDS_ARG and not arg:
                errors.append(f"Error: '{kind}' request for {parts[1]} needs a signal/name as the 3rd field.")
                continue
            reqs.append({"kind": kind, "file": parts[1], "arg": arg})
        if len(reqs) > MAX_REQUESTS_PER_ROUND:
            errors.append(f"Note: only the first {MAX_REQUESTS_PER_ROUND} requests were served; "
                          "ask for the rest in your next reply.")
            reqs = reqs[:MAX_REQUESTS_PER_ROUND]
        return reqs, errors

    # ------------------------------------------------------------------ file handling
    def _resolve_file(self, name):
        name = name.strip().strip("`'\"").replace("\\", "/")
        while name.startswith("./"):
            name = name[2:]
        if name.startswith("design/"):
            name = name[len("design/"):]
        if name in self.files:
            return name, self.files[name]
        low = name.lower()
        for k in self.files:                       # case-insensitive exact
            if k.lower() == low:
                return k, self.files[k]
        base = low.rsplit("/", 1)[-1]
        matches = [k for k in self.files if k.lower().rsplit("/", 1)[-1] == base]  # unique basename
        if len(matches) == 1:
            return matches[0], self.files[matches[0]]
        if len(matches) > 1:
            return "AMBIGUOUS", matches
        return None, None

    def _load(self, path):
        if path not in self._cache:
            raw = self.search.retrieve_lines(path, 1, 10 ** 9)
            code = _strip_comments(raw)
            self._cache[path] = (raw, code, self._always_ranges(path, code))
        return self._cache[path]

    # ------------------------------------------------------------------ always-block ranges
    def _always_ranges(self, path, code):
        starts = set()
        try:  # RTLSearch finds the starts...
            starts |= {b["line_start"] - 1 for b in self.search.extract_always_blocks(path)}
        except Exception:
            pass
        starts |= {i for i, l in enumerate(code) if ALWAYS_RE.match(l)}  # ...plus comment-safe detection
        starts = sorted(s for s in starts if 0 <= s < len(code) and ALWAYS_RE.match(code[s]))
        return [(s, self._block_end(code, s)) for s in starts]  # ...but the end is computed robustly

    @staticmethod
    def _next_code_line(code, j):
        for k in range(j + 1, len(code)):
            if code[k].strip():
                return code[k]
        return None

    def _block_end(self, code, s, limit=400):
        """Balance begin/end and case/endcase; handle begin-less always blocks."""
        n = len(code)
        depth = cdepth = 0
        seen_begin = seen_case = False
        for j in range(s, min(n, s + limit)):
            line = code[j]
            if re.search(r"\bendmodule\b", line):
                return max(s, j - 1)
            for t in TOKEN_RE.findall(line):
                if t == "begin":
                    depth += 1
                    seen_begin = True
                elif t == "end":
                    depth -= 1
                elif t == "endcase":
                    cdepth -= 1
                else:
                    cdepth += 1
                    seen_case = True
            nxt = self._next_code_line(code, j)
            continues = nxt is not None and re.match(r"\s*else\b", nxt)
            if seen_begin and depth <= 0 and cdepth <= 0 and not continues:
                return j
            if not seen_begin and seen_case and cdepth <= 0:
                return j
            if not seen_begin and not seen_case and ";" in line and not continues:
                return j
        return min(n - 1, s + limit - 1)

    # ------------------------------------------------------------------ dispatch
    def _handle(self, req):
        if req["kind"] == "search":
            out = self._search_all(req["arg"])
            if len(out) > MAX_SNIPPET_CHARS:
                out = out[:MAX_SNIPPET_CHARS] + "\n... [truncated; use a more specific term]"
            return out
        rel, path = self._resolve_file(req["file"])
        if rel == "AMBIGUOUS":
            return "Error: file name is ambiguous; use one of:\n" + "\n".join(sorted(path))
        if not path:
            close = difflib.get_close_matches(req["file"], list(self.files), n=5, cutoff=0.5)
            hint = ("Did you mean:\n" + "\n".join(close)) if close else \
                   ("Valid files:\n" + "\n".join(sorted(self.files)))
            return f"Error: file '{req['file']}' not found.\n{hint}"
        if not rel.lower().endswith(SOURCE_EXTS) and req["kind"] != "lines":
            return f"Error: {rel} is a text file; use 'REQUEST: lines | {rel} | all'."
        try:
            fn = {
                "assignments": self._assignments, "always": self._always,
                "references": self._references, "conditions": self._conditions,
                "states": self._states, "modules": self._modules,
                "connections": self._connections, "lines": self._lines,
            }[req["kind"]]
            out = fn(rel, path, req["arg"])
        except Exception as e:  # never let one bad request kill the run
            out = f"Error while extracting: {type(e).__name__}: {e}"
        if len(out) > MAX_SNIPPET_CHARS:
            out = out[:MAX_SNIPPET_CHARS] + "\n... [truncated; request a narrower range]"
        return out

    # ------------------------------------------------------------------ helpers
    def _show(self, rel, path, s, e, label):
        note = ""
        if e - s + 1 > MAX_BLOCK_LINES:
            e = s + MAX_BLOCK_LINES - 1
            note = f"\n... [truncated at {MAX_BLOCK_LINES} lines; use 'lines' to read on]"
        return (f"-- {rel} lines {s}-{e} ({label}) --\n"
                + self.search.retrieve_module_code(path, s, e) + note)

    def _no_match_hint(self, sig, rel, code):
        idents = set(re.findall(r"[A-Za-z_]\w*", "\n".join(code)))
        ci = [i for i in idents if i.lower() == sig.lower() and i != sig]
        close = difflib.get_close_matches(sig, idents, n=5, cutoff=0.7)
        sug = list(dict.fromkeys(ci + close))
        msg = f"'{sig}' not found in {rel}." + (f" Similar identifiers: {', '.join(sug)}" if sug else "")
        try:
            return msg + "\n" + self._where_else(sig, rel)
        except Exception:
            return msg

    def _where_else(self, sig, rel):
        """Tell the model whether the name exists anywhere in the RTL, so it stops grepping file by file."""
        index = self._index()
        exact = {f: ls for f, ls in index.get(sig, {}).items() if f != rel}
        if exact:
            return "It does appear in: " + ", ".join(f"{f} ({len(ls)} line(s))" for f, ls in sorted(exact.items()))
        sub_hits = self._containing(sig)
        if sub_hits:
            return (f"Identifiers containing '{sig}' elsewhere: "
                    + ", ".join(f"{i} [{', '.join(sorted(index[i]))}]" for i in sub_hits[:8]))
        rel_ids = self._related_identifiers(sig, limit=6)
        hint = (f"'{sig}' does not appear in ANY RTL file, so it is probably a testbench/log name or a guess. "
                "Do not search for it in other files; translate it into the RTL signals that implement it.")
        if rel_ids:
            hint += "\nRTL identifiers related by meaning: " + ", ".join(
                f"{i} [{', '.join(sorted(index[i])[:2])}]" for i, _ in rel_ids)
        return hint

    # ------------------------------------------------------------------ log name -> RTL signal reasoning aids
    def _index(self):
        """identifier -> {relative file: [line numbers]} over all RTL source files (comments stripped)."""
        if self._ident_index is None:
            index = {}
            for rel, path in self.files.items():
                if not rel.lower().endswith(SOURCE_EXTS):
                    continue
                try:
                    code = _strip_comments(self.search.retrieve_lines(path, 1, 10 ** 9))
                except Exception:
                    continue
                for n, line in enumerate(code, 1):
                    line = re.sub(r'"[^"]*"', '""', line)   # skip string literals (`include "x.sv")
                    for ident in set(IDENT_RE.findall(line)):
                        if ident.lower() not in SV_KEYWORDS:
                            index.setdefault(ident, {}).setdefault(rel, []).append(n)
            self._ident_index = index
        return self._ident_index

    @staticmethod
    def _parts(name):
        """'proc_evict_dirty_blk_addr' / 'procEvictAddr' -> ['proc', 'evict', 'dirty', 'blk', 'addr']."""
        name = name.rsplit(".", 1)[-1]
        name = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name)
        return [p for p in re.split(r"[_\W\d]+", name.lower()) if p]

    def _concepts(self, name):
        """Concept -> stems, for the meaningful fragments of a name."""
        out = {}
        for p in self._parts(name):
            if p in GENERIC_PARTS or len(p) < 2:
                continue
            out[p] = CONCEPT_SYNONYMS.get(p, [p])
        return out

    @staticmethod
    def _part_matches(part, stem):
        return part.startswith(stem) or (len(stem) >= 4 and stem in part) or (len(part) >= 3 and stem.startswith(part))

    def _concept_hits(self, concepts, parts):
        return {c for c, stems in concepts.items() if any(self._part_matches(p, st) for p in parts for st in stems)}

    def _containing(self, term):
        low = term.lower()
        if len(low) < 3:
            return []
        index = self._index()
        hits = [i for i in index if low in i.lower() and i != term]
        return sorted(hits, key=lambda i: -sum(len(v) for v in index[i].values()))

    def _spec_passages(self, concepts, limit=3):
        """Spec passages that talk about the same concepts, with the signal names they mention."""
        if not self._spec or not concepts:
            return []
        lines = self._spec.splitlines()
        scored = []
        for i, line in enumerate(lines):
            words = re.findall(r"[a-z]+", line.lower())
            hits = self._concept_hits(concepts, words)
            if len(hits) >= min(2, len(concepts)):
                scored.append((len(hits), i))
        out, used = [], set()
        for _, i in sorted(scored, key=lambda x: (-x[0], x[1])):
            if i in used:
                continue
            block = [lines[i].strip()]                 # the passage plus its immediate steps/bullets
            for j in range(i + 1, min(len(lines), i + 6)):
                if not lines[j].strip() or lines[j].lstrip().startswith("#"):
                    break
                block.append(lines[j].strip())
                used.add(j)
            used.add(i)
            text = " ".join(block)
            sigs = list(dict.fromkeys(re.findall(r"`([A-Za-z_]\w*)`", text)))
            out.append((_cap(re.sub(r"[*`]", "", text), 300, "passage"), sigs))
            if len(out) >= limit:
                break
        return out

    def _related_identifiers(self, name, limit=8, bonus=()):
        """RTL identifiers whose name fragments express the same concepts as `name`."""
        concepts = self._concepts(name)
        if not concepts:
            return []
        index, bonus = self._index(), set(bonus)
        scored = []
        for ident, files in index.items():
            hits = self._concept_hits(concepts, self._parts(ident))
            score = len(hits) + (1.5 if ident in bonus else 0)
            if score >= 1:
                refs = sum(len(v) for v in files.values())
                scored.append((score, refs, ident))
        scored.sort(key=lambda x: (-x[0], -x[1], x[2]))
        best = scored[0][0] if scored else 0
        return [(i, sc) for sc, _, i in scored if sc >= min(2, best)][:limit]

    def _relate(self, name, rel_limit=8):
        """Text block explaining how a (log) name relates to the RTL."""
        index = self._index()
        short = name.rsplit(".", 1)[-1]
        if short in index:
            files = index[short]
            return (f"- {name}: IS an RTL identifier, found in "
                    + ", ".join(f"{f} (lines {ls[:8]}{'...' if len(ls) > 8 else ''})" for f, ls in sorted(files.items())))
        concepts = self._concepts(short)
        lines = [f"- {name}: NOT found in any RTL file -> testbench/log name, not an RTL signal. "
                 "Do not search for it literally."]
        if concepts:
            lines.append("  meaning: " + " + ".join(
                c if CONCEPT_SYNONYMS.get(c, [c]) == [c] else f"{c} ({'/'.join(CONCEPT_SYNONYMS[c])})"
                for c in concepts))
        passages = self._spec_passages(concepts)
        spec_sigs = []
        for text, sigs in passages:
            spec_sigs += sigs
            lines.append(f"  spec: \"{text}\"" + (f"  -> signals: {', '.join(sigs)}" if sigs else ""))
        spec_sigs = [x for x in dict.fromkeys(spec_sigs) if x in index]
        if spec_sigs:
            lines.append("  spec-named signals present in RTL: " + ", ".join(
                f"{x} [{', '.join(sorted(index[x])[:3])}]" for x in spec_sigs[:8]))
        related = self._related_identifiers(short, limit=rel_limit, bonus=spec_sigs)
        if related:
            lines.append("  RTL identifiers with related names: " + ", ".join(
                f"{i} [{', '.join(sorted(index[i])[:2])}]" for i, _ in related))
        return "\n".join(lines)

    def _log_names(self, logs):
        """Signal/field-like names in the log, most relevant (miscompares, errors) first."""
        prio, other = [], []
        for line in (logs or "").splitlines():
            important = bool(re.search(r"MISCMP|MISMATCH|UVM_ERROR|UVM_FATAL|expected\.|mismatch|error", line, re.I))
            for tok in LOG_TOKEN_RE.findall(line):
                if tok.lower().startswith("uvm") or "_" not in tok:
                    continue
                end = line.find(tok) + len(tok)
                if line[end:end + 1] == "@" or re.search(r"\.(sv|svh|v|vh|log|txt)$", tok, re.I):
                    continue                            # object handles (s_packet@7935) and file names
                name = tok.split(".", 1)[1] if "." in tok and tok.split(".")[0] in ("expected", "actual", "exp", "obs") else tok
                leaf = name.rsplit(".", 1)[-1]
                if leaf.endswith("_c") or leaf.lower().startswith("uvm") or re.fullmatch(r"[A-Z0-9_]+", leaf):
                    continue                            # testbench classes and message tags (CHECK_DATA)
                (prio if important else other).append(name)
        return list(dict.fromkeys(prio + other))[:MAX_LOG_NAMES]

    def _mapping_block(self, logs):
        try:
            names = self._log_names(logs)
            if not names:
                return ""
            body = "\n".join(self._relate(n) for n in names)
            return ("LOG -> RTL NAME MAPPING (automatic, heuristic; verify against the code):\n"
                    + _cap(body, MAX_MAPPING_CHARS, "mapping") + "\n\n")
        except Exception as e:                          # a hint must never break the run
            print(f"Name mapping skipped ({type(e).__name__}: {e})")
            return ""

    def _search_all(self, term):
        """REQUEST: search | <term> -- one lookup across every RTL file."""
        index = self._index()
        term = term.strip().strip("`'\"")
        out = [f"-- search '{term}' across all RTL files --"]
        if term in index:
            for f, ls in sorted(index[term].items()):
                out.append(f"exact: {f} lines {ls[:15]}{' ...' if len(ls) > 15 else ''}")
        ci = [i for i in index if i.lower() == term.lower() and i != term]
        for i in ci:
            out.append(f"same name, different case: {i} in {', '.join(sorted(index[i]))}")
        contain = self._containing(term)[:15]
        if contain:
            out.append("identifiers containing it: " + ", ".join(
                f"{i} [{', '.join(sorted(index[i])[:3])}]" for i in contain))
        if len(out) == 1:
            out.append(self._relate(term))
        return "\n".join(out)

    # ------------------------------------------------------------------ extractors
    def _assignments(self, rel, path, sig):
        raw, code, blocks = self._load(path)
        pat = re.compile(rf"\b{re.escape(sig)}\b\s*(\[[^\]]*\]\s*)*(<=|=(?!=))")
        found = self.search.search_signal_assignments(sig, path)
        if not found:
            return self._no_match_hint(sig, rel, code)

        hits = sorted({r["line_no"] for r in found if pat.search(code[r["line_no"] - 1])})
        if not hits:
            refs = sorted({r["line_no"] for r in found})
            return (f"No direct assignment to '{sig}' in {rel} (it may be a port, or driven via a "
                    f"concatenation/instance port). Lines that mention it: {refs[:60]}. "
                    f"Use 'references' or 'lines' to read them.")

        spans = []
        for n in hits:
            blk = next(((s, e) for s, e in blocks if s <= n - 1 <= e), None)
            if blk:
                spans.append([blk[0] + 1, blk[1] + 1, "always block"])
            else:
                spans.append([max(1, n - 3), min(len(raw), n + 3), "context"])
        spans.sort()
        merged = [spans[0]]
        for s, e, lab in spans[1:]:
            if s <= merged[-1][1] + 1:
                merged[-1][1] = max(merged[-1][1], e)
                if lab == "always block":
                    merged[-1][2] = "always block"
            else:
                merged.append([s, e, lab])
        head = f"{len(hits)} assignment(s) to '{sig}' in {rel} at lines {hits}"
        return head + "\n\n" + "\n\n".join(self._show(rel, path, s, e, lab) for s, e, lab in merged)

    def _always(self, rel, path, sig):
        raw, code, blocks = self._load(path)
        pat = re.compile(rf"\b{re.escape(sig)}\b")
        sel = [(s + 1, e + 1) for s, e in blocks if any(pat.search(l) for l in code[s:e + 1])]
        if not sel:
            return f"No always block mentions '{sig}' in {rel}. " + self._no_match_hint(sig, rel, code)
        return "\n\n".join(self._show(rel, path, s, e, "always block") for s, e in sel)

    def _references(self, rel, path, sig):
        raw, code, _ = self._load(path)
        pat = re.compile(rf"\b{re.escape(sig)}\b")
        hits = [i for i, l in enumerate(code) if pat.search(l)]
        if not hits:
            return self._no_match_hint(sig, rel, code)
        shown = hits[:80]
        body = "\n".join(f"{i + 1}: {raw[i]}" for i in shown)
        more = f"\n... [{len(hits) - len(shown)} more]" if len(hits) > len(shown) else ""
        return f"-- {rel}: {len(hits)} line(s) mentioning '{sig}' --\n{body}{more}"

    def _conditions(self, rel, path, sig):
        res = self.search.find_conditional_assignments(sig, path)
        if not res:
            return self._no_match_hint(sig, rel, self._load(path)[1])
        lines = [f"{r['line_no']}: {r['line']}   <-- nearby condition: {r['condition'] or '(none found)'}"
                 for r in res]
        return f"-- {rel}: assignments to '{sig}' (condition lookup is heuristic) --\n" + "\n".join(lines)

    def _states(self, rel, path, arg):
        res = self.search.extract_state_definitions(path)
        if arg:
            res = [r for r in res if arg.lower() in (r["declaration"] + r["assignment"] + r["state_name"]).lower()]
        if not res:
            return f"No state/parameter declarations found in {rel}."
        return f"-- {rel}: declarations --\n" + "\n".join(
            f"{r['line_no']}: {r['declaration'] or r['state_name'] + ' = ' + r['assignment']}"
            if r["declaration"] != "enum-def" else f"{r['line_no']}: {r['assignment']}" for r in res)

    def _modules(self, rel, path, arg):
        mods = self.search.search_rtl_modules_in_file(Path(path))
        if not mods:
            return f"No modules found in {rel}."
        return f"-- {rel}: modules --\n" + "\n".join(
            f"{m['module_name']}: lines {m['line_start']}-{m['line_end']}" for m in mods)

    def _connections(self, rel, path, name):
        res = self.search.extract_module_connections(path)
        low = name.lower()
        res = [r for r in res if r["port_map"] and (
            low in r["module_type"].lower() or low in r["module_instance"].lower()
            or any(low in k.lower() or low in v.lower() for k, v in r["port_map"].items()))]
        if not res:
            return f"No instantiations in {rel} matching '{name}'."
        out = []
        for r in res[:15]:
            ports = ", ".join(f".{k}({v})" for k, v in r["port_map"].items())
            out.append(f"{r['line_no']}: {r['module_type']} {r['module_instance']} ({ports})")
        return f"-- {rel}: instantiations matching '{name}' --\n" + "\n".join(out)

    def _lines(self, rel, path, arg):
        raw, _, _ = self._load(path)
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
        return (f"-- {rel} lines {s}-{e} of {n} --\n"
                + self.search.retrieve_module_code(path, s, e) + note)