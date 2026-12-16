from pathlib import Path
import re
from typing import List, Dict, Optional, Any

class UVMSearch:
    def __init__(self, uvm_directory: str):
        self.uvm_directory = Path(uvm_directory)
        # Compile regex patterns
        self.sequence_class_pattern = re.compile(r'\bclass\s+(\w+)\s*.*extends\s+uvm_sequence\b', re.IGNORECASE)
        self.sequencer_class_pattern = re.compile(r'\bclass\s+(\w+)\s*.*extends\s+uvm_sequencer\b', re.IGNORECASE)
        self.driver_class_pattern = re.compile(r'\bclass\s+(\w+)\s*.*extends\s+uvm_driver\b', re.IGNORECASE)
        self.monitor_class_pattern = re.compile(r'\bclass\s+(\w+)\s*.*extends\s+uvm_monitor\b', re.IGNORECASE)
        self.scoreboard_class_pattern = re.compile(r'\bclass\s+(\w+)\s*.*extends\s+uvm_scoreboard\b', re.IGNORECASE)
        self.agent_class_pattern = re.compile(r'\bclass\s+(\w+)\s*.*extends\s+uvm_agent\b', re.IGNORECASE)
        self.transaction_class_pattern = re.compile(r'\bclass\s+(\w+)\s*.*extends\s+uvm_sequence_item\b', re.IGNORECASE)
        self.start_item_pattern = re.compile(r'\bstart_item\s*\(', re.IGNORECASE)
        self.finish_item_pattern = re.compile(r'\bfinish_item\s*\(', re.IGNORECASE)
        self.sequence_start_pattern = re.compile(r'\b(\w+)\.start\s*\(', re.IGNORECASE)
        self.drive_pattern = re.compile(r'\bdrive\s*\(', re.IGNORECASE)
        self.sample_pattern = re.compile(r'\bsample\s*\(', re.IGNORECASE)
        self.compare_pattern = re.compile(r'\bcompare\s*\(', re.IGNORECASE)
        self.analysis_port_pattern = re.compile(r'\banalysis_port\.write\s*\(', re.IGNORECASE)
        self.connect_pattern = re.compile(r'\bconnect\s*\(', re.IGNORECASE)
        self.analysis_port_inst_pattern = re.compile(r'\buvm_analysis_port\<.*\>\s+\w+', re.IGNORECASE)
        self.export_inst_pattern = re.compile(r'\buvm_export\<.*\>\s+\w+', re.IGNORECASE)
        self.transaction_ref_pattern = re.compile(r'\b(\w+)\s*\.([A-Za-z_]\w*)', re.IGNORECASE)

    # ========================
    # COMPONENT SEARCH
    # ========================
    def search_uvm_component(self, component_name: str, file_path: str) -> str:
        """
        Locate the definition and usage of a UVM component (sequence, driver, monitor, etc.)
        Returns context string of relevant lines.
        """
        lines = Path(file_path).read_text(encoding="utf-8", errors="replace").splitlines()
        pattern = re.compile(rf'\bclass\s+{re.escape(component_name)}\b|\b{re.escape(component_name)}\s*=\s*new\b|\b{re.escape(component_name)}\b', re.IGNORECASE)
        out = []
        for idx, line in enumerate(lines):
            if pattern.search(line):
                out.append(f"{idx+1}: {line}")
        return "\n".join(out[:100])

    # ========================
    # TRANSACTION REFERENCES
    # ========================
    def search_transaction_references(self, transaction_name: str, file_path: str) -> str:
        """
        Find all references to a given transaction type/instance.
        Returns context string.
        """
        lines = Path(file_path).read_text(encoding="utf-8", errors="replace").splitlines()
        pattern = re.compile(rf'\b{re.escape(transaction_name)}\b', re.IGNORECASE)
        out = []
        for idx, line in enumerate(lines):
            if pattern.search(line):
                out.append(f"{idx+1}: {line}")
        return "\n".join(out[:100])

    # =========================
    # SEQUENCE CALLS
    # =========================
    def extract_sequence_calls(self, sequence_name: str, file_path: str) -> str:
        """
        Locate all places where sequence is started or items are created.
        Returns context string.
        """
        lines = Path(file_path).read_text(encoding="utf-8", errors="replace").splitlines()
        out = []
        for idx, line in enumerate(lines):
            if self.start_item_pattern.search(line) or self.sequence_start_pattern.search(line):
                if sequence_name in line:
                    out.append(f"{idx+1}: {line}")
        return "\n".join(out[:100])

    # =========================
    # DRIVER OPERATIONS
    # =========================
    def extract_driver_operations(self, driver_name: str, file_path: str) -> str:
        """
        Extract drive methods, handshaking, interface assignments for driver.
        Returns context string.
        """
        lines = Path(file_path).read_text(encoding="utf-8", errors="replace").splitlines()
        out = []
        for idx, line in enumerate(lines):
            if driver_name in line and (self.drive_pattern.search(line) or "write" in line or "interface" in line):
                out.append(f"{idx+1}: {line}")
        return "\n".join(out[:100])

    # =========================
    # MONITOR OPERATIONS
    # =========================
    def extract_monitor_operations(self, monitor_name: str, file_path: str) -> str:
        """
        Sampling logic, transaction creation for monitor.
        Returns context string.
        """
        lines = Path(file_path).read_text(encoding="utf-8", errors="replace").splitlines()
        out = []
        for idx, line in enumerate(lines):
            if monitor_name in line and (self.sample_pattern.search(line) or "analysis_port.write" in line or "transaction" in line):
                out.append(f"{idx+1}: {line}")
        return "\n".join(out[:100])

    # =========================
    # SCOREBOARD OPERATIONS
    # =========================
    def extract_scoreboard_operations(self, scoreboard_name: str, file_path: str) -> str:
        """
        Scoreboard expected/actual transaction handling and comparison.
        Returns context string.
        """
        lines = Path(file_path).read_text(encoding="utf-8", errors="replace").splitlines()
        out = []
        for idx, line in enumerate(lines):
            if scoreboard_name in line and (self.compare_pattern.search(line) or "expected" in line or "actual" in line):
                out.append(f"{idx+1}: {line}")
        return "\n".join(out[:100])

    # ========================
    # COMPONENT CONNECTIONS
    # ========================
    def extract_component_connections(self, file_path: str) -> str:
        """
        Identify connections, analysis ports, exports, TLM connections.
        Returns context string.
        """
        lines = Path(file_path).read_text(encoding="utf-8", errors="replace").splitlines()
        out = []
        for idx, line in enumerate(lines):
            if self.connect_pattern.search(line) or self.analysis_port_inst_pattern.search(line) or self.export_inst_pattern.search(line):
                out.append(f"{idx+1}: {line}")
        return "\n".join(out[:100])

    # ========================
    # RAW FILE LINES
    # ========================
    def retrieve_lines(self, file_path: str, line_start: int, line_end: int) -> List[str]:
        lines = Path(file_path).read_text(encoding="utf-8", errors="replace").splitlines()
        return lines[line_start-1:line_end]

    # ========================
    # UTIL: MODULE CODE (lines)
    # ========================
    def retrieve_module_code(self, file_path: str, line_start: int, line_end: int) -> str:
        lines = Path(file_path).read_text(encoding="utf-8", errors="replace").splitlines()
        excerpt = lines[line_start-1:line_end]
        return "\n".join(f"{i + line_start}: {line}" for i, line in enumerate(excerpt))

    # ==========================
    # SEARCH ALL COMPONENT CLASSES
    # ==========================
    def search_all_uvm_components(self) -> List[Dict]:
        results = []
        for file_path in self.uvm_directory.rglob("*"):
            if file_path.suffix not in [".sv", ".svh"]:
                continue
            try:
                comp_infos = self.search_uvm_components_in_file(file_path)
                results.extend(comp_infos)
            except OSError:
                continue
        return results

    def search_uvm_components_in_file(self, file_path: Path) -> List[Dict]:
        results = []
        lines = Path(file_path).read_text(encoding="utf-8", errors="replace").splitlines()
        patterns = [
            ("sequence", self.sequence_class_pattern),
            ("sequencer", self.sequencer_class_pattern),
            ("driver", self.driver_class_pattern),
            ("monitor", self.monitor_class_pattern),
            ("scoreboard", self.scoreboard_class_pattern),
            ("agent", self.agent_class_pattern),
            ("transaction", self.transaction_class_pattern)
        ]
        for idx, line in enumerate(lines):
            for comp_type, pattern in patterns:
                m = pattern.search(line)
                if m:
                    comp_name = m.group(1)
                    # Find endclass for component
                    end_idx = idx
                    for j in range(idx, len(lines)):
                        if re.search(r'\bendclass\b', lines[j]):
                            end_idx = j
                            break
                    results.append({
                        "file_path": str(file_path),
                        "line_start": idx+1,
                        "line_end": end_idx+1,
                        "component_name": comp_name,
                        "component_type": comp_type
                    })
        return results

    # ==========================
    # (OPTIONAL) REGISTER EVIDENCE
    # ==========================
    def make_source_reference(self, file_path: str, line_start: int, line_end: int, name: Optional[str] = None) -> Dict:
        return {
            "file_path": str(file_path),
            "line_start": line_start,
            "line_end": line_end,
            "name": name
        }