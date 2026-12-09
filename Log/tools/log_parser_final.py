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
CPU_PACKET_PATTERN = re.compile(r'\bcpu_mon_packet\s+from\s+CPU\d+', re.I)
PACKET_LABEL_PATTERN = re.compile(r'\b(expected|observed|actual|received)\s+(?:SBUS|CPU|BUS)?\s*Packet\b', re.I)
DRIVER_PACKET_PATTERN = re.compile(r'\[cpu_driver_c\]\s+Input Data to Send:', re.I)
INDEXED_CPU_PATTERN = re.compile(r'\b(?:cpu|inst_cpu_(?:lv1|apb)_if)\[(\d+)\]', re.I)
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
    return sorted({f'CPU{m.group(1)}' for pattern in (CPU_PATTERN, INDEXED_CPU_PATTERN) for m in pattern.finditer(text)})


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
    if SUMMARY_PATTERN.match(line):
        return None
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
        cpu_packet = CPU_PACKET_PATTERN.search(line)
        driver_packet = DRIVER_PACKET_PATTERN.search(line)
        if not (match or cpu_packet or driver_packet):
            continue
        fields = {}
        # Stop at next UVM message or next labeled packet; cap protects against huge logs.
        for j in range(i + 1, min(len(lines), i + 90)):
            if UVM_HEADER_PATTERN.match(lines[j]) or PACKET_LABEL_PATTERN.search(lines[j]) or SIM_ERROR_PATTERN.match(lines[j]):
                break
            row = TABLE_ROW_PATTERN.match(lines[j])
            if row:
                fields[row.group(1)] = row.group(4).strip()
        if fields:
            packets.append({'evidence_id': f'PKT-{len(packets)+1:04d}',
                            'line_number': i + 1, 'timestamp_ns': extract_timestamp(line),
                            'kind': ('matched' if re.search(r'expected\s*&\s*received', line, re.I) else match.group(1).lower()) if match else ('cpu_driver_input' if driver_packet else 'cpu_monitor'), 'fields': fields,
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
                       if e['expected'] is not None and e['observed'] is not None and e['expected'] != e['observed'])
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
    enrich_evidence(events, packets)
    miscompares = enrich_bus_mismatches(lines, events, packets)
    occurrences = group_failures(events)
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
             'miscompares': miscompares,
            'related_events': correlate(events, transactions, packets),
            'failure_occurrences': occurrences,
            'timestamp_unit_assumption': 'Bare UVM timestamps assumed ns; verify timescale',
            'first_reported_failure': failures[0] if failures else None,
            'failure_patterns': compare_failure_patterns(events)}


# Evidence correlation: never equate proximity with causality.
ASSERT_NAME = re.compile(r"\bAssertion\s+([\w.$\[\]]+)\s+(?:has\s+)?failed\b", re.I)
ADDRESS_VALUE = re.compile(r"(?:\d+)?'[hH][0-9a-fA-F_]+|0[xX][0-9a-fA-F_]+")


def enrich_evidence(events, packets):
    for pkt in packets:
        pkt['cpu_ids'] = extract_cpu_ids(pkt['raw_message'])
        proc = pkt['fields'].get('bus_req_proc_num', '')
        m = re.fullmatch(r'REQ_PROC(\d+)', proc)
        if m:
            pkt['cpu_ids'] = sorted(set(pkt['cpu_ids'] + ['CPU'+m.group(1)]))
        pkt['addresses'] = sorted({normalize_address(v) for k,v in pkt['fields'].items()
            if k.lower() in ('addr','address','req_address','block_addr','cpu_address') and ADDRESS_VALUE.fullmatch(v)})
    for e in events:
        raw = e['raw_message']
        m = ASSERT_NAME.search(raw)
        e['assertion_name'] = m.group(1) if m else None
        m = SIM_ERROR_PATTERN.match(raw)
        e['simulator_code'] = m.group(2) if m else None
        e['failure_type'] = 'assertion' if e['assertion_name'] or e['simulator_code']=='ASRTST' else ('missing_bus_activity' if 'expected activity is not observed on the system bus' in raw.lower() else e['error_type'].lower())
        m = re.search(r'starting\s+(\d+(?:\.\d+)?)\s*(fs|ps|ns|us|ms|s)\b', raw, re.I)
        e['assertion_start_ns'] = float(m.group(1))*TIME_SCALE[m.group(2).lower()] if m else None
        e['packet_ids'] = []
        e['assertion_cycles'] = None
        cycles = re.search(r'\((\d+)\s+cycles?,\s*starting', raw, re.I)
        if cycles:
            e['assertion_cycles'] = int(cycles.group(1))
        # Only attach an immediately following expected packet at the same time
        # for the explicit missing-bus scoreboard report.
        if e['failure_type'] == 'missing_bus_activity' and e['timestamp_ns'] is not None:
            candidates = [p for p in packets if p['kind']=='expected' and p['timestamp_ns']==e['timestamp_ns'] and p['line_number']==e['line_number']+1]
            if len(candidates)==1:
                pkt=candidates[0]
                e['packet_ids']=[pkt['evidence_id']]
                e['cpu_ids']=sorted(set(e['cpu_ids']+pkt['cpu_ids']))
                e['addresses']=sorted(set(e['addresses']+pkt['addresses']))
                e['expected_activity']=pkt['fields'].get('bus_req_type')
                e['observed_activity']='not observed (scoreboard report)'


# Explicit comparator messages are evidence, not additional severity events.
MISCMP_FIELD = re.compile(r"\[MISCMP\]\s+Miscompare for (.+?):\s*lhs\s*=\s*(.*?)\s*:\s*rhs\s*=\s*(.*?)\s*$", re.I)
SCOREBOARD_SOURCE = re.compile(r"^\s*UVM_\w+\s+(.+?)\(\d+\)\s*@.*?:\s*(.*?)\s*\[([^\]]+)\]", re.I)


def scoreboard_source(raw):
    m = SCOREBOARD_SOURCE.match(raw)
    return m.groups() if m else None


def enrich_bus_mismatches(lines, events, packets):
    """Link contiguous scoreboard dumps; never pair by timestamp alone."""
    reports = []
    for i, line in enumerate(lines):
        m = MISCMP_FIELD.search(line)
        if m:
            reports.append(dict(evidence_id='CMP-%04d' % (len(reports)+1),
                line_number=i+1, timestamp_ns=extract_timestamp(line),
                field=m.group(1), lhs=m.group(2), rhs=m.group(3),
                raw_message=line.strip()))
    by_line = {p['line_number']: p for p in packets}
    cmp_by_line = {r['line_number']: r for r in reports}
    for e in events:
        raw = e['raw_message'].lower()
        if 'system bus activity mismatch' in raw:
            e['failure_type'] = 'bus_activity_mismatch'
            roles = ('expected', 'received')
        elif 'additional activity is observed on the system bus' in raw:
            e['failure_type'] = 'additional_bus_activity'
            roles = ('received',)
        else:
            continue
        source = scoreboard_source(e['raw_message'])
        t = e['timestamp_ns']
        if source is None or t is None:
            continue
        selected = {}
        # Each packet must be the next UVM record, with no intervening error
        # or unrelated message. Blank lines and table rows are allowed.
        pos = e['line_number']  # zero-based index of next line
        for role in roles:
            while pos < len(lines) and not lines[pos].strip():
                pos += 1
            p = by_line.get(pos+1)
            if not p or p['kind'] != role or p['timestamp_ns'] != t or scoreboard_source(p['raw_message']) != source:
                break
            selected[role] = p
            pos += 1
            while pos < len(lines) and not (UVM_HEADER_PATTERN.match(lines[pos]) or event_type(lines[pos])):
                pos += 1
        e['packet_ids'] = [p['evidence_id'] for p in selected.values()]
        for p in selected.values():
            for key in ('cpu_ids', 'addresses'):
                e[key] = sorted(set(e[key] + p[key]))
        e['expected_packet_id'] = selected.get('expected', {}).get('evidence_id')
        e['observed_packet_id'] = selected.get('received', {}).get('evidence_id')
        e['packet_pair_complete'] = all(role in selected for role in roles)
        if 'expected' in selected and 'received' in selected:
            a, b = selected['expected']['fields'], selected['received']['fields']
            e['field_differences'] = {k: {'expected': a[k], 'observed': b[k]}
                                      for k in sorted(a.keys() & b.keys()) if a[k] != b[k]}
            e['unpaired_fields'] = sorted(a.keys() ^ b.keys())
        # Nearby explicit comparator records are candidates, not proven links.
        e['nearby_miscompare_ids'] = [cmp_by_line[n]['evidence_id']
            for n in range(max(1, e['line_number']-3), e['line_number'])
            if n in cmp_by_line and cmp_by_line[n]['timestamp_ns'] == t]
    return reports


def group_failures(events):
    groups=[]
    for e in events:
        if e['error_type']=='UVM_WARNING':
            continue
        name=e['assertion_name']
        previous=groups[-1] if groups else None
        # Pair adjacent complementary simulator/UVM reports only; retain both IDs.
        if previous and name and e['timestamp_ns'] is not None and previous['timestamp_ns']==e['timestamp_ns'] and previous['assertion_name'] and previous['assertion_name'].split('.')[-1]==name.split('.')[-1] and e['line_number']-previous['line_number']==1 and previous['report_types']==['SIM_ERROR'] and e['error_type']=='UVM_ERROR':
            previous['evidence_ids'].append(e['evidence_id'])
            previous['report_types'].append(e['error_type'])
        else:
            groups.append(dict(occurrence_id='FAIL-%04d'%(len(groups)+1), timestamp_ns=e['timestamp_ns'], line_number=e['line_number'], assertion_name=name, failure_type=e['failure_type'], evidence_ids=[e['evidence_id']], report_types=[e['error_type']]))
    return groups


def correlate(events, transactions, packets, limit=10):
    result=trace_related_events(events, transactions)
    for e,r in zip(events,result):
        earlier=[p for p in packets if p['timestamp_ns'] is not None and e['timestamp_ns'] is not None and p['timestamp_ns']<e['timestamp_ns'] and p['line_number']<e['line_number']]
        matches=[]
        for p in earlier:
            a=sorted(set(p['addresses']) & set(e['addresses']))
            c=sorted(set(p['cpu_ids']) & set(e['cpu_ids']))
            if a or c:
                matches.append(dict(packet_id=p['evidence_id'], timestamp_ns=p['timestamp_ns'], shared_addresses=a, shared_cpus=c, kind=p['kind']))
        r['related_packets']=matches
        r['direct_packet_ids']=list(e['packet_ids'])
        r['nearby_prior_packets']=[p['evidence_id'] for p in earlier[-limit:]]
        r['nearby_prior_transactions']=[t['evidence_id'] for t in transactions if t['timestamp_ns'] is not None and e['timestamp_ns'] is not None and t['timestamp_ns']<e['timestamp_ns'] and t['line_number']<e['line_number']][-limit:]
    return result


def compare_logs(log_paths):
    """Compare occurrence signatures across separate runs; IDs are file-local."""
    runs=[parse_log(path) for path in log_paths]
    patterns={}
    for run in runs:
        for g in run['failure_occurrences']:
            key=g['assertion_name'].split('.')[-1] if g['assertion_name'] else g['failure_type']
            patterns.setdefault(key, []).append(dict(source_file=run['source_file'], seed=run['seed'], occurrence_id=g['occurrence_id'], evidence_ids=g['evidence_ids']))
    return dict(runs=[{k:r[k] for k in ('source_file','seed','test_status')} for r in runs], patterns=patterns)
