

import re
from pathlib import Path
from collections import Counter, defaultdict


# ============================================================
# 1. GENERAL LOG PATTERNS
# ============================================================

TIME_PATTERN = re.compile(
    r"(?:@\s*|\bat\s+|\btime\s*[:=]\s*)"
    r"(\d+(?:\.\d+)?)\s*(fs|ps|ns|us|ms|s)\b",
    re.IGNORECASE
)

TIME_SCALE = {
    "fs": 0.000001,
    "ps": 0.001,
    "ns": 1,
    "us": 1000,
    "ms": 1000000,
    "s": 1000000000,
}

ERROR_PATTERN = re.compile(
    r"\b(UVM_ERROR|UVM_FATAL|UVM_WARNING|"
    r"ASSERTION(?:\s+FAILED)?|ERROR|FATAL)\b"
    r"|(?:\*[EF],)",
    re.IGNORECASE
)

SEED_PATTERN = re.compile(
    r"\b(?:SVSEED(?:\s+set\s+from\s+command\s+line)?"
    r"|(?:random[_\s-]?)?seed)\s*[:=]?\s*(\d+)\b",
    re.IGNORECASE
)

TEST_PATTERN = re.compile(
    r"\b([A-Za-z_]\w*_test(?:_\d+)?)\b",
    re.IGNORECASE
)

CPU_PATTERN = re.compile(
    r"\b(?:CPU|CORE|PROC)[_\s-]*(\d+)\b",
    re.IGNORECASE
)

ADDRESS_PATTERN = re.compile(
    r"\b(?:addr(?:ess)?|block_addr)\s*[:=]\s*"
    r"((?:\d+)?'[hH][0-9a-fA-F_]+|0[xX][0-9a-fA-F_]+)",
    re.IGNORECASE
)

HEX_PATTERN = re.compile(
    r"(?:\d+)?'[hH][0-9a-fA-F_]+|0[xX][0-9a-fA-F_]+"
)

FIELD_PATTERN = re.compile(
    r"\b([A-Za-z_]\w*)\s*[:=]\s*"
    r"([A-Za-z_][\w-]*|(?:\d+)?'[hHbBdD][\w_]+|"
    r"0[xX][0-9a-fA-F_]+|\d+)"
)

EXPECTED_PATTERN = re.compile(
    r"\bexpected\s*[:=]\s*(\S+)",
    re.IGNORECASE
)

OBSERVED_PATTERN = re.compile(
    r"\b(?:observed|actual|received|got)\s*[:=]\s*(\S+)",
    re.IGNORECASE
)

BUS_ACTIVITY_PATTERN = re.compile(
    r"\b(?:bus[_\s-]?activity|bus[_\s-]?request|"
    r"bus[_\s-]?transaction|bus_req_type)\b",
    re.IGNORECASE
)

SUMMARY_PATTERN = re.compile(
    r"\b(UVM_ERROR|UVM_FATAL|UVM_WARNING)\s*:\s*(\d+)",
    re.IGNORECASE
)


# ============================================================
# 2. HELPER FUNCTIONS
# ============================================================

def extract_timestamp(line):
    """Return simulation time in nanoseconds, if present."""
    match = TIME_PATTERN.search(line)

    if not match:
        return None

    value = float(match.group(1))
    unit = match.group(2).lower()

    return value * TIME_SCALE[unit]


def extract_seed(lines):
    """Extract a simulation seed when explicitly reported."""
    for line in lines:
        match = SEED_PATTERN.search(line)
        if match:
            return int(match.group(1))

    return None


def extract_test_names(lines):
    """Collect test names mentioned in the log."""
    names = set()

    for line in lines:
        for match in TEST_PATTERN.finditer(line):
            names.add(match.group(1))

    return sorted(names)



def extract_fields(text):
    """
    Extract explicit key=value and key:value fields.

    Ignore timestamp units mistakenly interpreted as fields.
    """
    fields = {}

    excluded_keys = {
        "ns", "ps", "fs", "us", "ms", "s"
    }

    for match in FIELD_PATTERN.finditer(text):
        key = match.group(1)
        value = match.group(2)

        if key.lower() in excluded_keys:
            continue

        fields[key] = value

    return fields



def extract_cpu_ids(text):
    """Find CPU/core identifiers without fixed CPU counts."""
    return sorted({
        f"CPU{match.group(1)}"
        for match in CPU_PATTERN.finditer(text)
    })


def extract_addresses(text):
    """Find addresses explicitly labeled in the log."""
    addresses = set()

    for match in ADDRESS_PATTERN.finditer(text):
        address = match.group(1)
        addresses.add(normalize_address(address))

    return sorted(addresses)


def normalize_address(address):
    """Normalize hexadecimal address notation."""
    address = address.strip().replace("_", "")

    if "'h" in address.lower():
        address = address.lower().split("'h")[-1]

    if address.lower().startswith("0x"):
        address = address[2:]

    return "0x" + address.lower().lstrip("0").zfill(1)


def extract_expected_observed(text):
    """Extract explicitly labeled expected/observed values."""
    expected_match = EXPECTED_PATTERN.search(text)
    observed_match = OBSERVED_PATTERN.search(text)

    expected = (
        expected_match.group(1).rstrip(",;")
        if expected_match else None
    )
    observed = (
        observed_match.group(1).rstrip(",;")
        if observed_match else None
    )

    return expected, observed


# ============================================================
# 3. REGRESSION RESULTS
# ============================================================

def extract_test_results(lines):
    """
    Extract explicitly reported regression information.

    Do not infer a test passed merely because no error was
    found. Missing information remains None.
    """
    summary = {
        "total_tests": None,
        "passed": None,
        "failed": None,
        "uvm_error_count": None,
        "uvm_fatal_count": None,
        "uvm_warning_count": None,
    }

    for line in lines:
        for match in SUMMARY_PATTERN.finditer(line):
            severity = match.group(1).upper()
            count = int(match.group(2))

            if severity == "UVM_ERROR":
                summary["uvm_error_count"] = count
            elif severity == "UVM_FATAL":
                summary["uvm_fatal_count"] = count
            elif severity == "UVM_WARNING":
                summary["uvm_warning_count"] = count

        patterns = {
            "total_tests": r"\btotal[_\s]+tests\s*[:=]\s*(\d+)",
            "passed": r"\b(?:passed|tests[_\s]+passed)\s*[:=]\s*(\d+)",
            "failed": r"\b(?:failed|tests[_\s]+failed)\s*[:=]\s*(\d+)",
        }

        for key, pattern in patterns.items():
            match = re.search(pattern, line, re.IGNORECASE)
            if match:
                summary[key] = int(match.group(1))

    return summary


# ============================================================
# 4. ERROR AND EVENT EXTRACTION
# ============================================================

def extract_errors(lines):
    """
    Extract error/warning events with source line numbers.

    Nearby multiline context is preserved for investigation.
    """
    events = []

    for index, line in enumerate(lines):
        match = ERROR_PATTERN.search(line)

        if not match:
            continue

        # UVM summary counts are not individual errors.
        if SUMMARY_PATTERN.search(line) and not re.search(
            r"@\s*\d+", line
        ):
            continue

        start = max(0, index - 3)
        end = min(len(lines), index + 5)

        context = "".join(lines[start:end])

        # Extract event facts only from the actual error line.
        expected, observed = extract_expected_observed(line)

        event = {
            "evidence_id": f"LOG-{len(events) + 1:04d}",
            "line_number": index + 1,
            "error_type": match.group(0).upper(),
            "timestamp_ns": extract_timestamp(line),
            "cpu_ids": extract_cpu_ids(line),
            "addresses": extract_addresses(line),
            "expected": expected,
            "observed": observed,
            "fields": extract_fields(line),
            "raw_message": line.strip(),
            "context": context.strip(),
        }

        events.append(event)

    return events


# ============================================================
# 5. TRANSACTION EXTRACTION
# ============================================================

def extract_transactions(lines):
    """
    Extract log lines containing CPU, address, or bus activity.

    This is a first-pass transaction extractor.
    It does not interpret hardware protocol behavior.
    """
    transactions = []

    for index, line in enumerate(lines):

    # Error messages are extracted separately.
        if ERROR_PATTERN.search(line):
         continue

        cpu_ids = extract_cpu_ids(line)
        addresses = extract_addresses(line)
        bus_activity = bool(BUS_ACTIVITY_PATTERN.search(line))

        if not (cpu_ids or addresses or bus_activity):
            continue

        transaction = {
            "evidence_id": f"TXN-{len(transactions) + 1:04d}",
            "line_number": index + 1,
            "timestamp_ns": extract_timestamp(line),
            "cpu_ids": cpu_ids,
            "addresses": addresses,
            "fields": extract_fields(line),
            "raw_message": line.strip(),
        }

        transactions.append(transaction)

    return transactions


# ============================================================
# 6. RELATED EVENT SEARCH
# ============================================================

def trace_related_events(events, transactions):
    """
    Find earlier transactions associated with each error.

    Match using shared addresses or CPU identifiers.
    These are correlations, not proven causal links.
    """
    results = []

    for error in events:
        related = []
        error_time = error["timestamp_ns"]

        for txn in transactions:
            txn_time = txn["timestamp_ns"]

            # Require known timestamps to establish ordering.
            if error_time is None or txn_time is None:
                continue

            if txn_time >= error_time:
                continue

            shared_addresses = set(
                error["addresses"]
            ) & set(txn["addresses"])

            shared_cpus = set(
                error["cpu_ids"]
            ) & set(txn["cpu_ids"])

            if shared_addresses or shared_cpus:
                related.append({
                    "transaction_id": txn["evidence_id"],
                    "timestamp_ns": txn_time,
                    "shared_addresses": sorted(shared_addresses),
                    "shared_cpus": sorted(shared_cpus),
                })

        results.append({
            "error_id": error["evidence_id"],
            "related_transactions": related,
        })

    return results


# ============================================================
# 7. FAILURE PATTERN COMPARISON
# ============================================================

def compare_failure_patterns(events):
    """
    Count repeated error types and mismatch pairs.

    This describes patterns only, not root causes.
    """
    error_counts = Counter()
    mismatch_counts = Counter()

    for event in events:
        error_counts[event["error_type"]] += 1

        expected = event["expected"]
        observed = event["observed"]

        if expected is not None and observed is not None:
            mismatch_counts[(expected, observed)] += 1

    return {
        "error_types": dict(error_counts),
        "mismatch_patterns": [
            {
                "expected": expected,
                "observed": observed,
                "count": count,
            }
            for (expected, observed), count
            in mismatch_counts.items()
        ],
    }


# ============================================================
# 8. MAIN PARSER
# ============================================================

def parse_log(log_path):
    """
    Parse one simulation log and return structured evidence.

    Only information from the log is extracted.
    No RTL, waveform, or protocol analysis is performed.
    """
    path = Path(log_path)

    if not path.is_file():
        raise FileNotFoundError(
            f"Log file not found: {path}"
        )

    with path.open(
        "r", encoding="utf-8", errors="replace"
    ) as file:
        lines = file.readlines()

    summary = extract_test_results(lines)
    events = extract_errors(lines)
    transactions = extract_transactions(lines)

    related_events = trace_related_events(
        events, transactions
    )

    patterns = compare_failure_patterns(events)

    # Warnings are retained, but not treated as failures.
    failures = [
        event for event in events
        if event["error_type"] not in (
            "UVM_WARNING", "WARNING"
        )
    ]

    timed_failures = [
        event for event in failures
        if event["timestamp_ns"] is not None
    ]

    first_failure = (
        min(
            timed_failures,
            key=lambda event: event["timestamp_ns"]
        )
        if timed_failures else None
    )

    return {
        "source_file": str(path),
        "seed": extract_seed(lines),
        "tests_observed": extract_test_names(lines),
        "total_tests": summary["total_tests"],
        "passed": summary["passed"],
        "failed": summary["failed"],
        "uvm_error_count": summary["uvm_error_count"],
        "uvm_fatal_count": summary["uvm_fatal_count"],
        "uvm_warning_count": summary["uvm_warning_count"],
        "first_failure": first_failure,
        "events": events,
        "transactions": transactions,
        "related_events": related_events,
        "failure_patterns": patterns,
    }
