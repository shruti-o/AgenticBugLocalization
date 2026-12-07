"""Bounded, deterministic log excerpts; original log remains untouched."""
import re
from collections import Counter

ERROR = re.compile(r'^UVM_(?:ERROR|FATAL)\s+(?!:)|\*[EF],')
TIME = re.compile(r'@\s*(\d+)|\(time\s+(\d+)\s+\w+\)', re.I)

def summarize_log(log):
    lines = log.splitlines()
    if len(log) <= 16000:
        return {'text': log, 'line_count': len(lines), 'condensed': False}
    groups = {}
    for i, line in enumerate(lines):
        if not ERROR.search(line): continue
        assertion = re.search(r'\bassert_\w+', line)
        reporter = re.search(r'\[([^]]+)\]', line)
        location = re.search(r'[^\s]+\.sv(?:\(\d+\)|,\d+)', line)
        key = (assertion.group() if assertion else (reporter.group() if reporter else re.sub(r'\d+', '#', line)[:100]), location.group() if location else '')
        g = groups.setdefault(key, {'count':0, 'first':[], 'last':None})
        g['count'] += 1
        sample = {'line':i+1,'text':line[:1000]}
        if len(g['first']) < 2: g['first'].append(sample)
        g['last'] = sample
    ranked = sorted(groups.items(), key=lambda x:x[1]['first'][0]['line'])
    selected = ranked[:24]
    indices = sorted({s['line']-1 for _,g in selected[:8] for s in g['first'][:1]})
    nearby = [{'line':j+1,'text':lines[j][:500]} for j in sorted({j for i in indices for j in range(max(0,i-2),min(len(lines),i+3))})]
    summary = [{'line':i+1,'text':l[:500]} for i,l in enumerate(lines) if re.search(r'SVSEED set|Test (?:PASS|FAIL)|UVM_(?:ERROR|FATAL)\s*:',l)][:20]
    return {'condensed':True,'line_count':len(lines),'error_groups':[{'key':k,**g} for k,g in selected], 'omitted_groups':max(0,len(ranked)-len(selected)), 'total_error_records':sum(g['count'] for g in groups.values()),'near_first_failures':nearby,'run_summary':summary,'note':'Samples are not exhaustive; counts are log records, not unique failures.'}
