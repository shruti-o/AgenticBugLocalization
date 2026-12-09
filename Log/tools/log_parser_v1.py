
import re
from pathlib import Path

# Initial patterns; we will refine these using real logs.
EVENT_PATTERN = re.compile(
    r"\b(UVM_ERROR|UVM_FATAL|ASSERTION|ASSERTION FAILED)\b"
    r"|(?:\*E,|\*F,)",
    re.IGNORECASE
)

TIME_PATTERN = re.compile(
    r"(?:@\s*|\bat\s+|\btime\s*[:=]\s*)"
    r"(\d+(?:\.\d+)?)\s*(fs|ps|ns|us|ms|s)\b",
    re.IGNORECASE
)

TEST_PATTERN = re.compile(
    r"\b([A-Za-z_]\w*_test)\b"
)

SIGNAL_PATTERN = re.compile(
    r"\b(bus_rd|bus_rdx|invalidate|lv2_rd|lv2_wr)\b"
)

TIME_SCALE = {
    "fs": 0.000001,
    "ps": 0.001,
    "ns": 1,
    "us": 1000,
    "ms": 1000000,
    "s": 1000000000,
}


def parse_log(log_path):
    path = Path(log_path)
    if not path.is_file():
        raise FileNotFoundError(path)

    events = []
    test_names = set()

    with path.open("r", encoding="utf-8", errors="replace") as f:
        for line_number, line in enumerate(f, start=1):
            line = line.rstrip("\n")

            for name in TEST_PATTERN.findall(line):
                test_names.add(name)

            match = EVENT_PATTERN.search(line)
            if not match:
                continue

            time_match = TIME_PATTERN.search(line)
            timestamp_ns = None

            if time_match:
                value = float(time_match.group(1))
                unit = time_match.group(2).lower()
                timestamp_ns = value * TIME_SCALE[unit]

            signals = sorted(set(SIGNAL_PATTERN.findall(line)))

            event = {
                "evidence_id": f"LOG-{len(events) + 1:04d}",
                "line_number": line_number,
                "error_type": match.group(0).upper(),
                "timestamp_ns": timestamp_ns,
                "signals": signals,
                "raw_message": line.strip(),
            }
            events.append(event)

    timed_events = [
        event for event in events
        if event["timestamp_ns"] is not None
    ]

    first_failure = (
        min(timed_events, key=lambda e: e["timestamp_ns"])
        if timed_events else None
    )

    return {
        "source_file": str(path),
        "tests_observed": sorted(test_names),
        "total_tests": None,
        "passed": None,
        "failed": None,
        "first_failure": first_failure,
        "events": events,
    }
