
from tools.log_parser_final import parse_log


class LogAgent:
    def __init__(self):
        self.name = "LogAgent"

    def analyze(self, log_path):
        result = parse_log(log_path)

        return {
            "agent": self.name,
            "mode": "deterministic",
            "analysis": result,
        }
