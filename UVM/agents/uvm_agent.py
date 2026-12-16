import difflib
import json
import re
import time
from pathlib import Path

from pydantic import ValidationError

from agents.base_agent import BaseAgent
from tools.uvm_search import UVMSearch
from schemas.uvm_analysis import UVMAnalysis, UVMFinding, SourceReference

# Compact (no indentation) to keep the system prompt, which is re-sent every turn, small.
SCHEMA_JSON = json.dumps(UVMAnalysis.model_json_schema(), separators=(",", ":"))

SYSTEM_PROMPT = """You are a UVM debugging assistant. You cannot see the UVM source until you request it.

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

NOTES (required whenever you make requests):
Start every reply that makes requests with a line 'NOTES:' followed by 1-3 short sentences recording what you
learned from the code just shown that matters for the bug, citing file:line (e.g. cache_scoreboard_c.sv:420-440).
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
- Use SPEC_DISCREPANCY only when you can point to both the spec text and the UVM lines.
- If you did not confirm a bug, still report what you observed as OBSERVATION findings.
- Use empty lists rather than omitting fields.
"""

REQUEST_RE = re.compile(r"REQUEST\s*:\s*(.+)", re.IGNORECASE)
FINAL_RE = re.compile(r"FINAL\s*:", re.IGNORECASE)
NOTES_RE = re.compile(r"^\W*NOTES?\W*:\s*(.*)$", re.IGNORECASE)
FILE_REF_RE = re.compile(r"([\w./-]+\.(?:sv|svh|v|vh|txt))\s*(?::|,?\s+lines?\s*)\s*(\d+)(?:\s*-\s*(\d+))?",
                         re.IGNORECASE)

KIND_ALIASES = {
    "component": "component", "sequence_calls": "sequence_calls", "driver_ops": "driver_ops",
    "monitor_ops": "monitor_ops", "scoreboard_ops": "scoreboard_ops", "transaction_refs": "transaction_refs",
    "connections": "connections", "lines": "lines",
}
NEEDS_ARG = {"component", "sequence_calls", "driver_ops", "monitor_ops", "scoreboard_ops", "transaction_refs"}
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


class UVMAgent(BaseAgent):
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
    def investigate_llm_guided(self, logs, spec, code_structure, rounds=10):
        """Returns {"status": "SUCCESS", "result": UVMAnalysis}
        or, if the run could not finish, {"status": "PARTIAL", "result": UVMAnalysis, "error": ...}
        built from what the agent had learned so far. "FAILED" is returned only if even that fails."""
        logs = _cap(logs, MAX_LOG_CHARS, "log")
        header = (
            f"LOG CONTEXT:\n{logs}\n\n"
            f"UVM SPECIFICATION:\n{_cap(spec, MAX_SPEC_CHARS, 'specification')}\n\n"
            f"CODE STRUCTURE:\n{code_structure}\n\n"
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
        """Turn whatever was learned into an UVMAnalysis instead of returning a bare error."""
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
        for f in ("relevant_components", "findings", "potential_root_causes", "missing_information",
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
            if f.get("finding_type") not in UVMFinding.model_fields["finding_type"].annotation.__args__:
                f["finding_type"] = "OBSERVATION"
            f["source_references"] = [r for r in f.get("source_references") or []
                                      if isinstance(r, dict) and {"file_path", "line_start", "line_end"} <= r.keys()]
            try:
                findings.append(UVMFinding.model_validate(f))
            except ValidationError:
                continue
        data["findings"] = findings
        for f in ("relevant_components", "potential_root_causes", "missing_information",
                  "recommended_next_steps", "limitations"):
            data[f] = [str(x) for x in data[f]]
        data["limitations"].append(f"Final JSON was repaired automatically after: {_cap(reason, 300, 'reason')}")
        try:
            return UVMAnalysis.model_validate(data)
        except ValidationError:
            return None

    def _fallback_analysis(self, st, reason):
        """No LLM needed: build the report from the recorded notes and the requests that were served."""
        notes = [n for n in st["notes"] if n[1] == "notes"] or st["notes"]
        findings = []
        for n, (rnd, kind, text) in enumerate(notes, 1):
            refs = [SourceReference(file_path=self._canonical(f), line_start=int(a), line_end=int(b or a))
                    for f, a, b in FILE_REF_RE.findall(text)][:5]
            findings.append(UVMFinding(
                finding_id=f"N{n}", description=text, finding_type="OBSERVATION", source_references=refs,
                explanation=f"Recorded by the agent in round {rnd} "
                            f"({'its NOTES' if kind == 'notes' else 'its reasoning text'}); "
                            "not confirmed by a final analysis."))
        findings.append(UVMFinding(
            finding_id="GAP1", description="The investigation ended before a final analysis was produced.",
            finding_type="INFORMATION_GAP", explanation=reason))
        last_tags = re.findall(r"^\[([^\]\n]+)\]$", st["history"][-1]["code"], re.M) if st["history"] else []
        return UVMAnalysis(
            task_summary=f"Partial results: the investigation stopped early ({_cap(reason, 200, 'reason')}). "
                         f"{len(notes)} observation(s) were recovered from the agent's notes; no bug was confirmed.",
            relevant_components=sorted({self._canonical(f) for _, f, _ in st["requested"]}),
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
        """Extract and validate the JSON object after 'FINAL:'. Returns (UVMAnalysis | None, error | None)."""
        body = text.strip()
        body = re.sub(r"^```(?:json)?\s*|\s*```$", "", body, flags=re.MULTILINE).strip()
        start, end = body.find("{"), body.rfind("}")
        if start < 0 or end <= start:
            return None, "No JSON object found after 'FINAL:'."
        try:
            return UVMAnalysis.model_validate_json(body[start:end + 1]), None
        except ValidationError as e:
            return None, f"JSON did not match the schema:\n{e}"
        except ValueError as e:
            return None, f"Invalid JSON: {e}"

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