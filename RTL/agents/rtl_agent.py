import difflib
import json
import re
from pathlib import Path

from pydantic import ValidationError

from agents.base_agent import BaseAgent
from tools.rtl_search import RTLSearch
from schemas.rtl_analysis import RTLAnalysis

SCHEMA_JSON = json.dumps(RTLAnalysis.model_json_schema(), indent=2)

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

Rules:
- Use file paths EXACTLY as listed in the code structure (relative, no 'design/' prefix).
- lv1/correct_fsm_lv1.txt (if present) is a reference FSM description; read it with a 'lines' request.
- Up to 5 REQUEST lines per reply. Do not repeat a request you already made.
- Do not guess about code you have not seen.

OUTPUT FORMAT:
When you have enough evidence, reply with a line 'FINAL:' followed by ONE JSON object and nothing else
(no markdown fences, no prose before or after) that conforms to this JSON Schema:

""" + SCHEMA_JSON + """

Guidelines for the JSON:
- Every finding must cite source_references with the real file_path (relative path as listed), line_start
  and line_end taken from the code you were shown. Never invent line numbers.
- Use finding_type INFORMATION_GAP for things you could not verify, and list them in missing_information.
- Use SPEC_DISCREPANCY only when you can point to both the spec text and the RTL lines.
- Use empty lists rather than omitting fields.
"""

REQUEST_RE = re.compile(r"REQUEST\s*:\s*(.+)", re.IGNORECASE)
FINAL_RE = re.compile(r"FINAL\s*:", re.IGNORECASE)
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
}
NEEDS_ARG = {"assignments", "always", "references", "conditions", "connections"}
SOURCE_EXTS = (".sv", ".svh", ".v", ".vh")
INDEX_EXTS = SOURCE_EXTS + (".txt",)

MAX_REQUESTS_PER_ROUND = 5
MAX_BLOCK_LINES = 200
MAX_LINES_REQUEST = 250
MAX_SNIPPET_CHARS = 14000
MAX_HISTORY_CHARS = 30000
MAX_SNIPPET_CHARS = 9000    
MAX_LINES_REQUEST = 150 
EXTRA_REPAIR_TURNS = 3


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
    
    def _ask(self, prompt, header, history, attempts=3):
        """Call the LLM with retries; on repeated timeouts, shrink the prompt and try again."""
        import time
        last_err = None
        for a in range(attempts):
            try:
                return self.llm.generate_text(
                    system_prompt=self.system_prompt, user_prompt=prompt
                ).strip()
            except Exception as e:                      # APITimeoutError, rate limits, etc.
                last_err = e
                print(f"LLM call failed ({type(e).__name__}); attempt {a + 1}/{attempts}")
                time.sleep(5 * (a + 1))
                # shrink older code results so the retry is smaller
                for h in history[:-1]:
                    if len(h["code"]) > 2000:
                        h["code"] = h["code"][:2000] + "\n... [shortened after a timeout]"
                prompt = self._build_prompt(header, history)
        raise RuntimeError(f"LLM unavailable after {attempts} attempts: {last_err}")
        
    # ------------------------------------------------------------------ main loop
    def investigate_llm_guided(self, logs, spec, code_structure, rounds=10, allowed_files=None):
        # allowed_files is accepted for backward compatibility but unused: the index comes from disk.
        header = (
            f"LOG CONTEXT:\n{logs}\n\n"
            f"RTL SPECIFICATION:\n{spec}\n\n"
            f"CODE STRUCTURE:\n{code_structure}\n\n"
            "Request the code you need using the REQUEST format, or give your findings with "
            "'FINAL:' followed by the JSON object described in the system prompt."
        )
        history, served, nudges, repairs = [], set(), 0, 0
        max_i = rounds + EXTRA_REPAIR_TURNS   # extra turns exist only to repair a bad FINAL

        for i in range(max_i):
            last = i >= rounds - 1            # no more code requests from here on
            final_try = i == max_i - 1        # absolutely the last call
            prompt = self._build_prompt(header, history)
            if last:
                prompt += ("\n\nThis is your LAST turn. Do not make more requests. "
                           "Reply with 'FINAL:' followed by the JSON object, based on the code seen so far.")

            try:
                reply = self._ask(prompt, header, history)
            except RuntimeError as e:
                self._save_transcript(header, history, f"[ABORTED] {e}")
                return {"status": "FAILED", "error": str(e)}
                
            print(f"LLM reply (round {i + 1}):\n{reply}\n")

            if FINAL_RE.search(reply):
                analysis, err = self._parse_final(FINAL_RE.split(reply, 1)[1])
                if analysis:
                    self._save_transcript(header, history, reply)
                    return {"status": "SUCCESS", "result": analysis}
                if repairs >= MAX_REPAIRS or final_try:
                    self._save_transcript(header, history, reply)
                    return {"status": "FAILED", "error": f"Invalid final output: {err}", "raw": reply}
                repairs += 1
                history.append({"reply": reply, "keys": [], "code":
                                f"Your FINAL output was rejected. {err}\n"
                                "Reply again with 'FINAL:' followed by a single JSON object that matches the schema."})
                continue

            if final_try:
                self._save_transcript(header, history, reply)
                return {"status": "FAILED", "error": "No 'FINAL:' by the last round.", "raw": reply}

            if last:
                history.append({"reply": reply, "keys": [], "code":
                                "No more requests are allowed. Reply now with 'FINAL:' and the JSON object."})
                continue

            reqs, errors = self._parse_requests(reply)

            if not reqs and not errors:
                if nudges >= 2:
                    self._save_transcript(header, history, reply)
                    return {"status": "FAILED", "error": "Model never produced FINAL JSON.", "raw": reply}
                nudges += 1
                history.append({"reply": reply, "keys": [], "code":
                                "Your reply had no 'REQUEST:' lines and no 'FINAL:' line. "
                                "Either make a request in the required format or reply with 'FINAL:'."})
                continue

            chunks, keys = list(errors), []
            for r in reqs:
                key = (r["kind"], r["file"].lower(), r["arg"])
                if key in served:
                    chunks.append(f"[{r['kind']} | {r['file']} | {r['arg']}]\n"
                                  "Already provided earlier in this conversation; see above.")
                    continue
                served.add(key)
                keys.append(key)
                chunks.append(f"[{r['kind']} | {r['file']} | {r['arg']}]\n" + self._handle(r))
            history.append({"reply": reply, "keys": keys, "code": "\n\n".join(chunks)})
            self._trim_history(history, served)

        return {"status": "FAILED", "error": "Max rounds reached."}
        
    

    def _build_prompt(self, header, history):
        parts = [header]
        for h in history:
            parts.append("[YOUR REPLY]\n" + h["reply"])
            parts.append("[CODE RETURNED]\n" + h["code"])
        return "\n\n".join(parts)

    def _trim_history(self, history, served):
        """Keep the prompt bounded: blank the oldest code results first."""
        total = sum(len(h["code"]) for h in history)
        for h in history[:-1]:
            if total <= MAX_HISTORY_CHARS:
                break
            placeholder = "[older code omitted to save space; re-request it if needed]"
            total -= len(h["code"]) - len(placeholder)
            h["code"] = placeholder
            for k in h["keys"]:
                served.discard(k)
            h["keys"] = []

    def _save_transcript(self, header, history, final_reply):
        self.last_transcript = self._build_prompt(header, history) + "\n\n[FINAL REPLY]\n" + final_reply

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
        return f"'{sig}' not found in {rel}." + (f" Similar identifiers: {', '.join(sug)}" if sug else "")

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