"""Deterministic evidence extraction from UVM/Cadence simulation logs.

No RTL, waveform, or protocol interpretation. Bare Cadence '@ <number>:'
values are assumed to be nanoseconds; verify against the simulator timescale.
"""
import re
from collections import Counter
from pathlib import Path

TIME_SCALE = {'fs': 1e-6, 'ps': 1e-3, 'ns': 1, 'us': 1e3, 'ms': 1e6, 's': 1e9}
TIME_PATTERN = re.compile(r'(?:@\s*|\bat\s+|\btime\s*[:=]?\s*)(\d+(?:\.\d+)?)\s*(fs|ps|ns|us|ms|s)\b', re.I)
BARE_TIME_PATTERN = re.compile(r'\bUVM_(?:INFO|WARNING|ERROR|FATAL)\b[^\n]*?@\s*(\d+(?:\.\d+)?)\s*:', re.I)
CADENCE_TIME_PATTERN = re.compile(r'\(time\s+(\d+(?:\.\d+)?)\s+(fs|ps|ns|us|ms|s)\)', re.I)
UVM_EVENT_PATTERN = re.compile(r'^\s*(UVM_ERROR|UVM_FATAL|UVM_WARNING)\b', re.I)
SIM_ERROR_PATTERN = re.compile(r'^\s*(?:xmsim|xrun|xmelab|xmvlog):\s*\*([EF]),([A-Z0-9_]+)', re.I)
ASSERTION_PATTERN = re.compile(r'^\s*(?:Assertion\s+[^\n]*?Failed\b|ASSERTION(?:\s+FAILED)?\b)', re.I)
SEED_PATTERN = re.compile(r'\b(?:SVSEED(?:\s+set\s+from\s+command\s+line)?|(?:random[_\s-]?)?seed)\s*[:=]?\s*(\d+)\b', re.I)
TEST_PATTERN = re.compile(r'\b([A-Za-z_]\w*_test(?:_\d+)?)\b', re.I)
CPU_PATTERN = re.compile(r'\b(?:CPU|CORE|PROC)[_\s-]*(\d+)\b', re.I)
ADDRESS_PATTERN = re.compile(r'\b(?:addr(?:ess)?|block_addr)\s*[:=]\s*((?:\d+)?\'[hH][0-9a-fA-F_]+|0[xX][0-9a-fA-F_]+)', re.I)
FIELD_PATTERN = re.compile(r'\b([A-Za-z_]\w*)\s*[:=]\s*([A-Za-z_][\w-]*|(?:\d+)?\'[hHbBdD][\w_]+|0[xX][0-9a-fA-F_]+|\d+)')
EXPECTED_PATTERN = re.compile(r'\bexpected\s*[:=]\s*(\S+)', re.I)
OBSERVED_PATTERN = re.compile(r'\b(?:observed|actual|received|got)\s*[:=]\s*(\S+)', re.I)
BUS_ACTIVITY_PATTERN = re.compile(r'\b(?:bus[_\s-]?activity|bus[_\s-]?request|bus[_\s-]?transaction|bus_req_type|cpu_mon_packet|CHECK_DATA)\b', re.I)
SUMMARY_PATTERN = re.compile(r'^\s*(UVM_ERROR|UVM_FATAL|UVM_WARNING)\s*:\s*(\d+)\s*$', re.I)
UVM_HEADER_PATTERN = re.compile(r'^\s*UVM_(?:INFO|WARNING|ERROR|FATAL)\b')
PACKET_LABEL_PATTERN = re.compile(r'\b(expected|observed|actual|received)\s+(?:SBUS|CPU|BUS)?\s*Packet\b', re.I)
TABLE_ROW_PATTERN = re.compile(r'^\s*([A-Za-z_]\w*)\s{2,}(\S+)\s{2,}(\d+)\s*(.*?)\s*$')


def extract_timestamp(line):
    match = TIME_PATTERN.search(line) or CADENCE_TIME_PATTERN.search(line)
    if match:
        return float(match.group(1)) * TIME_SCALE[match.group(2).lower()]
    match = BARE_TIME_PATTERN.search(line)
    return float(match.group(1)) if match else None


def extract_seed(lines):
    for line in lines:
        match = SEED_PATTERN.search(line)
        if match:
            return int(match.group(1))
    return None


def extract_test_names(lines):
    return sorted({m.group(1) for line in lines for m in TEST_PATTERN.finditer(line)})


def extract_fields(text):
    return {m.group(1): m.group(2) for m in FIELD_PATTERN.finditer(text)
            if m.group(1).lower() not in TIME_SCALE}


def extract_cpu_ids(text):
    return sorted({f'CPU{m.group(1)}' for m in CPU_PATTERN.finditer(text)})


def normalize_address(address):
    address = address.strip().replace('_', '').lower()
    if "'h" in address:
        address = address.split("'h")[-1]
    if address.startswith('0x'):
        address = address[2:]
    return '0x' + (address.lstrip('0') or '0')


def extract_addresses(text):
    return sorted({normalize_address(m.group(1)) for m in ADDRESS_PATTERN.finditer(text)})


def extract_expected_observed(text):
    exp = EXPECTED_PATTERN.search(text)
    obs = OBSERVED_PATTERN.search(text)
    return (exp.group(1).rstrip(',;') if exp else None,
            obs.group(1).rstrip(',;') if obs else None)


def event_type(line):
    """Match actual severity records, not incidental words or report summaries."""
    match = UVM_EVENT_PATTERN.match(line)
    if match:
        return match.group(1).upper()
    match = SIM_ERROR_PATTERN.match(line)
    if match:
        return 'SIM_FATAL' if match.group(1).upper() == 'F' else 'SIM_ERROR'
    if ASSERTION_PATTERN.match(line):
        return 'ASSERTION'
    return None


def extract_test_results(lines):
    result = {'total_tests': None, 'passed': None, 'failed': None,
              'uvm_error_count': None, 'uvm_fatal_count': None,
              'uvm_warning_count': None, 'test_status': None}
    for line in lines:
        match = SUMMARY_PATTERN.match(line)
        if match:
            result['uvm_' + match.group(1).split('_')[1].lower() + '_count'] = int(match.group(2))
        for key, pattern in {
            'total_tests': r'\btotal[_\s]+tests\s*[:=]\s*(\d+)',
            'passed': r'\b(?:passed|tests[_\s]+passed)\s*[:=]\s*(\d+)',
            'failed': r'\b(?:failed|tests[_\s]+failed)\s*[:=]\s*(\d+)',
        }.items():
            match = re.search(pattern, line, re.I)
            if match:
                result[key] = int(match.group(1))
        match = re.match(r'^\s*Test\s+(PASS|FAIL)\s*$', line, re.I)
        if match:
            result['test_status'] = match.group(1).upper()
    return result


def extract_packet_tables(lines):
    """Capture labeled multiline packet dumps, without guessing field meanings."""
    packets = []
    for i, line in enumerate(lines):
        match = PACKET_LABEL_PATTERN.search(line)
        if not match:
            continue
        fields = {}
        # Stop at next UVM message or next labeled packet; cap protects against huge logs.
        for j in range(i + 1, min(len(lines), i + 90)):
            if UVM_HEADER_PATTERN.match(lines[j]) or PACKET_LABEL_PATTERN.search(lines[j]):
                break
            row = TABLE_ROW_PATTERN.match(lines[j])
            if row:
                fields[row.group(1)] = row.group(4).strip()
        if fields:
            packets.append({'evidence_id': f'PKT-{len(packets)+1:04d}',
                            'line_number': i + 1, 'timestamp_ns': extract_timestamp(line),
                            'kind': match.group(1).lower(), 'fields': fields,
                            'raw_message': line.strip()})
    return packets


def extract_errors(lines):
    events = []
    for i, line in enumerate(lines):
        kind = event_type(line)
        if not kind:
            continue
        expected, observed = extract_expected_observed(line)
        events.append({'evidence_id': f'LOG-{len(events)+1:04d}',
                       'line_number': i + 1, 'error_type': kind,
                       'timestamp_ns': extract_timestamp(line),
                       'cpu_ids': extract_cpu_ids(line), 'addresses': extract_addresses(line),
                       'expected': expected, 'observed': observed,
                       'fields': extract_fields(line), 'raw_message': line.strip(),
                       'context': ''.join(lines[max(0, i-3):min(len(lines), i+5)]).strip()})
    return events


def extract_transactions(lines):
    transactions = []
    for i, line in enumerate(lines):
        if event_type(line):
            continue
        cpu_ids = extract_cpu_ids(line)
        addresses = extract_addresses(line)
        if not (cpu_ids or addresses or BUS_ACTIVITY_PATTERN.search(line)):
            continue
        transactions.append({'evidence_id': f'TXN-{len(transactions)+1:04d}',
                             'line_number': i+1, 'timestamp_ns': extract_timestamp(line),
                             'cpu_ids': cpu_ids, 'addresses': addresses,
                             'fields': extract_fields(line), 'raw_message': line.strip()})
    return transactions


def trace_related_events(events, transactions):
    results = []
    for error in events:
        related = []
        for txn in transactions:
            et, tt = error['timestamp_ns'], txn['timestamp_ns']
            if et is None or tt is None or tt >= et:
                continue
            addresses = sorted(set(error['addresses']) & set(txn['addresses']))
            cpus = sorted(set(error['cpu_ids']) & set(txn['cpu_ids']))
            if addresses or cpus:
                related.append({'transaction_id': txn['evidence_id'], 'timestamp_ns': tt,
                                'shared_addresses': addresses, 'shared_cpus': cpus})
        results.append({'error_id': error['evidence_id'], 'related_transactions': related})
    return results


def compare_failure_patterns(events):
    counts = Counter(e['error_type'] for e in events)
    mismatch = Counter((e['expected'], e['observed']) for e in events
                       if e['expected'] is not None and e['observed'] is not None)
    return {'error_types': dict(counts),
            'mismatch_patterns': [{'expected': exp, 'observed': obs, 'count': count}
                                  for (exp, obs), count in mismatch.items()]}


def parse_log(log_path):
    path = Path(log_path)
    if not path.is_file():
        raise FileNotFoundError(f'Log file not found: {path}')
    lines = path.read_text(encoding='utf-8', errors='replace').splitlines(keepends=True)
    summary = extract_test_results(lines)
    events = extract_errors(lines)
    transactions = extract_transactions(lines)
    packets = extract_packet_tables(lines)
    failures = [e for e in events if e['error_type'] != 'UVM_WARNING']
    timed = [e for e in failures if e['timestamp_ns'] is not None]
    first_failure = min(timed, key=lambda e: (e['timestamp_ns'], e['line_number'])) if timed else None
    return {'source_file': str(path), 'seed': extract_seed(lines),
            'tests_observed': extract_test_names(lines),
            'total_tests': summary['total_tests'], 'passed': summary['passed'],
            'failed': summary['failed'], 'test_status': summary['test_status'],
            'uvm_error_count': summary['uvm_error_count'],
            'uvm_fatal_count': summary['uvm_fatal_count'],
            'uvm_warning_count': summary['uvm_warning_count'],
            'first_failure': first_failure, 'events': events,
            'transactions': transactions, 'packets': packets,
            'related_events': trace_related_events(events, transactions),
            'failure_patterns': compare_failure_patterns(events)}
