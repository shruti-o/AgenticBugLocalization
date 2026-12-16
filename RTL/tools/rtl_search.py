from pathlib import Path
import re
from typing import List, Dict, Tuple, Optional, Any

class RTLSearch:
    def __init__(self, rtl_directory: str):
        self.rtl_directory = Path(rtl_directory)

    # ========================
    # MODULE SEARCH
    # ========================
    def search_rtl_modules(self, module_name: str) -> List[Dict]:
        """
        Locate all files and locations where 'module_name' is defined.
        Returns a list of dict: {'file_path', 'line_start', 'line_end', 'module_name'}
        """
        results = []
        module_pattern = re.compile(rf'\bmodule\s+{re.escape(module_name)}\b', re.IGNORECASE)
        for file_path in self.rtl_directory.rglob("*"):
            if file_path.suffix not in [".v", ".sv", ".vh", ".svh"]:
                continue
            try:
                lines = file_path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue

            for idx, line in enumerate(lines):
                if module_pattern.search(line):
                    # Try to capture module scope by searching for 'endmodule'
                    end_idx = None
                    for j in range(idx, len(lines)):
                        if re.search(r'\bendmodule\b', lines[j]):
                            end_idx = j
                            break
                    results.append({
                        "file_path": str(file_path),
                        "line_start": idx + 1,
                        "line_end": (end_idx + 1 if end_idx else idx + 1),
                        "module_name": module_name
                    })
        return results

    # ========================
    # RETRIEVE MODULE CODE
    # ========================
    def retrieve_module_code(self, file_path: str, line_start: int, line_end: int) -> str:
        """
        Retrieve code excerpt from file_path, from line_start to line_end (inclusive).
        Returns a string with line numbers.
        """
        lines = Path(file_path).read_text(encoding="utf-8", errors="replace").splitlines()
        excerpt = lines[line_start-1:line_end]
        return "\n".join(f"{i + line_start}: {line}" for i, line in enumerate(excerpt))

    # ========================
    # SIGNAL SEARCH & EXTRACT
    # ========================
    def search_signal_assignments(self, signal: str, file_path: str) -> List[Dict]:
        """
        Find all assignments and references to 'signal' in file_path.
        Returns a list of dict: {'line_no', 'line', 'assignment_type'}
        (assignment_type is 'assign', 'always', 'reference', etc.)
        """
        # Basic heuristic regex for assignment/reference
        assign_pattern = re.compile(rf'\b{re.escape(signal)}\b\s*(<=|=)')
        reference_pattern = re.compile(rf'\b{re.escape(signal)}\b')
        always_pattern = re.compile(r'\balways\b')
        results = []
        lines = Path(file_path).read_text(encoding="utf-8", errors="replace").splitlines()
        for idx, line in enumerate(lines):
            if assign_pattern.search(line):
                results.append({
                    "line_no": idx + 1,
                    "line": line,
                    "assignment_type": "assignment"
                })
            elif always_pattern.search(line) and reference_pattern.search(line):
                results.append({
                    "line_no": idx + 1,
                    "line": line,
                    "assignment_type": "always_block"
                })
            elif reference_pattern.search(line):
                results.append({
                    "line_no": idx + 1,
                    "line": line,
                    "assignment_type": "reference"
                })
        return results

    # ========================
    # EXTRACT MODULE CONNECTIONS
    # ========================
    # Words that can precede "(" in RTL but never name a module type or instance.
    _NOT_INSTANCE = {
        "module", "endmodule", "macromodule", "input", "output", "inout", "wire", "reg", "logic", "always",
        "always_ff", "always_comb", "always_latch", "begin", "end", "if", "else", "case", "casez", "casex",
        "endcase", "assign", "parameter", "localparam", "posedge", "negedge", "or", "and", "not", "default",
        "integer", "genvar", "generate", "endgenerate", "for", "while", "repeat", "forever", "function",
        "endfunction", "task", "endtask", "initial", "return", "typedef", "enum", "struct", "wait", "assert",
    }

    def extract_module_connections(self, file_path: str) -> List[Dict]:
        """
        Find all module instantiations and port connections in an RTL file, including parameterized ones:
            type inst ( .port(sig), ... );
            type #( .P(V), ... ) inst ( .port(sig), ... );
        Parentheses are matched with a balance count (port expressions may contain parentheses) and comments are
        ignored. Returns list of dict: {'module_instance', 'module_type', 'line_no', 'port_map'}, where line_no is
        the line of the module type and port_map maps port name -> connected expression (named connections only).
        """
        text = Path(file_path).read_text(encoding="utf-8", errors="replace")
        # blank out comments but keep newlines, so line numbers stay correct
        text = re.sub(r"/\*.*?\*/", lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.DOTALL)
        text = re.sub(r"//[^\n]*", "", text)

        def after_matching_paren(i):
            """Index just after the ')' that closes the '(' at text[i], or -1."""
            depth = 0
            for j in range(i, len(text)):
                if text[j] == "(":
                    depth += 1
                elif text[j] == ")":
                    depth -= 1
                    if depth == 0:
                        return j + 1
            return -1

        head = re.compile(r"\b([A-Za-z_]\w*)\s*(#\s*\()?")
        inst = re.compile(r"\s*([A-Za-z_]\w*)\s*(\[[^\]]*\]\s*)?\(")    # instance name, optional array range
        port = re.compile(r"\.(\w+)\s*\(")
        results, pos = [], 0
        while True:
            m = head.search(text, pos)
            if not m:
                return results
            pos = m.end()
            module_type = m.group(1)
            if module_type.lower() in self._NOT_INSTANCE:
                continue
            k = m.end()
            if m.group(2):                                  # skip the #( parameter list )
                k = after_matching_paren(m.end() - 1)
                if k < 0:
                    continue
            m2 = inst.match(text, k)
            if not m2 or m2.group(1).lower() in self._NOT_INSTANCE:
                continue
            end = after_matching_paren(m2.end() - 1)
            if end < 0 or not re.match(r"\s*;", text[end:]):
                continue
            body = text[m2.end():end - 1]
            port_map = {}
            for pm in port.finditer(body):
                close = after_matching_paren(m2.end() + pm.end() - 1)
                if close > 0:
                    port_map[pm.group(1)] = " ".join(text[m2.end() + pm.end():close - 1].split())
            if port_map or not body.strip():               # named ports, or an instance with no ports
                results.append({
                    "module_instance": m2.group(1),
                    "module_type": module_type,
                    "line_no": text.count("\n", 0, m.start()) + 1,
                    "port_map": port_map,
                })
                pos = end

    # ========================
    # EXTRACT ALWAYS BLOCKS
    # ========================
    def extract_always_blocks(self, file_path: str) -> List[Dict]:
        """
        Locate all 'always' blocks.
        Returns list: {'line_start', 'line_end', 'sensitivity_list', 'block_text'}
        """
        results = []
        lines = Path(file_path).read_text(encoding="utf-8", errors="replace").splitlines()
        n = len(lines)
        for idx, line in enumerate(lines):
            if line.strip().startswith('always'):
                sensitivity = ""
                m = re.match(r'always\s*@\s*(\([^\)]*\))', line)
                if m:
                    sensitivity = m.group(1)
                # Find block end (end/endmodule)
                end_idx = idx
                depth = 0
                for j in range(idx, n):
                    if 'begin' in lines[j]:
                        depth += 1
                    if 'end' in lines[j]:
                        depth -= 1
                        if depth <= 0:
                            end_idx = j
                            break
                block_text = "\n".join(f"{i + 1}: {lines[i]}" for i in range(idx, end_idx + 1))
                results.append({
                    "line_start": idx + 1,
                    "line_end": end_idx + 1,
                    "sensitivity_list": sensitivity,
                    "block_text": block_text
                })
        return results

    # ========================
    # EXTRACT STATE DEFINITIONS
    # ========================
    def extract_state_definitions(self, file_path: str) -> List[Dict]:
        """
        Identify FSM state declarations, parameters, and possible assignments.
        Returns list: {'line_no', 'state_name', 'assignment', 'declaration'}
        """
        results = []
        lines = Path(file_path).read_text(encoding="utf-8", errors="replace").splitlines()
        for idx, line in enumerate(lines):
            # Look for `parameter`, `localparam`, `typedef enum` and assignments to state registers
            if 'parameter' in line or 'localparam' in line:
                results.append({"line_no": idx+1, "declaration": line.strip(), "assignment": "", "state_name": ""})
            elif re.search(r'\btypedef\s+enum\b', line):
                results.append({"line_no": idx+1, "declaration": 'enum-def', "assignment": line.strip(), "state_name": ""})
            elif re.search(r'\bstate(_reg)?\b.*=', line):
                m = re.search(r'\b(state\w*)\b\s*=\s*(\w+)', line)
                if m:
                    results.append({
                        "line_no": idx+1,
                        "state_name": m.group(1),
                        "assignment": m.group(2),
                        "declaration": ""
                    })
        return results

    # =============================
    # FIND CONDITIONAL ASSIGNMENTS
    # =============================
    def find_conditional_assignments(self, signal: str, file_path: str) -> List[Dict]:
        """
        Locate assignments to 'signal' and their surrounding if/case conditions.
        Returns list: {'line_no', 'condition', 'line'}
        """
        results = []
        lines = Path(file_path).read_text(encoding="utf-8", errors="replace").splitlines()
        for idx, line in enumerate(lines):
            if re.search(rf'\b{re.escape(signal)}\b\s*(<=|=)', line):
                # Walk backwards to find surrounding "if" or "case"
                cond = ""
                for b in range(max(0, idx-5), idx):
                    if "if" in lines[b] or "case" in lines[b]:
                        cond = lines[b].strip()
                        break
                results.append({"line_no": idx+1, "condition": cond, "line": line.strip()})
        return results

    # ==========================
    # UTIL: RETRIEVE FILE LINES
    # ==========================
    def retrieve_lines(self, file_path: str, line_start: int, line_end: int) -> List[str]:
        """
        Grab a raw list of lines for quoting/evidence.
        """
        lines = Path(file_path).read_text(encoding="utf-8", errors="replace").splitlines()
        return lines[line_start-1:line_end]

    # ==========================
    # (OPTIONAL) REGISTER EVIDENCE
    # ==========================
    # This would be handled by a shared utility, but prepping the reference looks like this:
    def make_source_reference(self, file_path: str, line_start: int, line_end: int, signal: Optional[str] = None) -> Dict:
        """
        Bundle a normalized source reference.
        """
        return {
            "file_path": str(file_path),
            "line_start": line_start,
            "line_end": line_end,
            "signal": signal
        }
        
    def search_all_rtl_modules(self) -> List[Dict]:
      """
      Find all modules in all RTL files within the rtl_directory.
      Returns a list of dict: {'file_path', 'line_start', 'line_end', 'module_name'}
      """
      results = []
      for file_path in self.rtl_directory.rglob("*"):
          if file_path.suffix not in [".v", ".sv", ".vh", ".svh"]:
              continue
          try:
              modules = self.search_rtl_modules_in_file(file_path)
              results.extend(modules)
          except OSError:
              continue
      return results
      
      
    def search_rtl_modules_in_file(self, file_path: Path) -> List[Dict]:
      """
      Find ALL modules defined in the given RTL file.
      Returns a list of dict: {'file_path', 'line_start', 'line_end', 'module_name'}
      """
      results = []
      lines = Path(file_path).read_text(encoding="utf-8", errors="replace").splitlines()
      module_pattern = re.compile(r'\bmodule\s+(\w+)\b', re.IGNORECASE)
      idx = 0
      n = len(lines)
      while idx < n:
          line = lines[idx]
          m = module_pattern.search(line)
          if m:
              module_name = m.group(1)
              start = idx
              # Find end of module
              end = start
              for j in range(start, n):
                  if re.search(r'\bendmodule\b', lines[j]):
                      end = j
                      break
              results.append({
                  "file_path": str(file_path),
                  "line_start": start + 1,
                  "line_end": end + 1,
                  "module_name": module_name
              })
              idx = end + 1
          else:
              idx += 1
      return results
      
    
      
    