"""Deterministic digital VCD reader and bounded waveform queries."""
import re
from bisect import bisect_right, bisect_left
from pathlib import Path
from fractions import Fraction

UNITS = {'s':1,'ms':10**-3,'us':10**-6,'ns':10**-9,'ps':10**-12,'fs':10**-15}

class Waveform:
    def __init__(self, path):
        self.path = str(Path(path).resolve())
        self.signals = {}
        self.data = {}
        self.endtime = 0
        self.timescale = None
        scope = []
        header = True
        time = 0
        with open(path, encoding='utf-8') as f:
            tokens = (token for line in f for token in line.split())
            for token in tokens:
                if header or token in ('$comment', '$date', '$version'):
                    if not token.startswith('$'):
                        raise ValueError('Invalid VCD header')
                    args = []
                    for item in tokens:
                        if item == '$end': break
                        args.append(item)
                    if token == '$scope': scope.append(args[1])
                    elif token == '$upscope': scope.pop()
                    elif token == '$timescale':
                        m = re.fullmatch(r'(1|10|100)(s|ms|us|ns|ps|fs)', ''.join(args))
                        if not m: raise ValueError('Invalid VCD timescale')
                        self.timescale = (int(m[1]), m[2])
                    elif token == '$var':
                        kind, width, code, name = args[:4]
                        if kind in ('real','realtime','string','event'): continue
                        name = '.'.join(scope + [name + ''.join(args[4:])])
                        self.signals[name] = (code, int(width))
                        self.data.setdefault(code, [])
                    elif token == '$enddefinitions': header = False
                    continue
                if token.startswith('#'):
                    new = int(token[1:])
                    if new < time: raise ValueError('Nonmonotonic VCD time')
                    time = new
                    self.endtime = time
                    continue
                if token.startswith('$'): continue
                if token[0] in 'bBrRsS':
                    value, code = token[1:].lower(), next(tokens)
                elif token[0] in '01xXzZ':
                    value, code = token[0].lower(), token[1:]
                else: continue
                if code in self.data:
                    self.data[code].append((time, value))
        if header or self.timescale is None: raise ValueError('Incomplete VCD header or missing timescale')

    def series(self, signal):
        code, width = self.signals[signal]
        return self.data[code], width

    def window(self, start, end):
        if not 0 <= start <= end <= self.endtime: raise ValueError('Window outside VCD duration')

    def ticks(self, value, unit):
        scale, native = self.timescale
        return Fraction(str(value))*Fraction(str(UNITS[unit]))/(scale*Fraction(str(UNITS[native])))

def load_vcd(vcd_path): return Waveform(vcd_path)
def get_timescale(vcd): return {'multiplier':vcd.timescale[0], 'unit':vcd.timescale[1], 'end_tick':vcd.endtime}
def list_available_signals(vcd): return sorted(vcd.signals)
def resolve_signal_names(vcd, signal_patterns):
    return {p: [s for s in sorted(vcd.signals) if p.lower() in s.lower()] for p in signal_patterns}
def _value(value, width):
    return value.rjust(width, value[0] if value[0] in 'xz' else '0')
def get_signal_value_at(vcd, signal_name, timestamp):
    vcd.window(timestamp,timestamp)
    series,width=vcd.series(signal_name)
    i=bisect_right(series,timestamp,key=lambda x:x[0])-1
    return None if i<0 else _value(series[i][1],width)
def get_signal_transitions(vcd, signal_name, start, end, limit=200):
    vcd.window(start,end)
    series,width=vcd.series(signal_name)
    lo=bisect_left(series,start,key=lambda x:x[0]); hi=bisect_right(series,end,key=lambda x:x[0])
    if hi-lo>limit: raise ValueError(f'{hi-lo} records exceed limit {limit}; narrow window')
    return [{'timestamp':t,'value':_value(v,width)} for t,v in series[lo:hi]]
def signal_window(vcd, signal, start, end):
    series,width=vcd.series(signal)
    i=bisect_left(series,start,key=lambda x:x[0])-1
    return {'signal':signal,'start':start,'end':end,'value_before_start':None if i<0 else _value(series[i][1],width),'transitions':get_signal_transitions(vcd,signal,start,end)}
def _edges(window, old, new):
    prev=window['value_before_start']; result=[]
    for event in window['transitions']:
        if prev==old and event['value']==new: result.append(event['timestamp'])
        prev=event['value']
    return result
def detect_rising_edges(window): return _edges(window,'0','1')
def detect_falling_edges(window): return _edges(window,'1','0')
def detect_unknown_values(window):
    return {'unknown_at_start': window['value_before_start'] is None or any(c in window['value_before_start'] for c in 'xz'), 'records':[e for e in window['transitions'] if any(c in e['value'] for c in 'xz')]}
def detect_stuck_signal(window):
    values=[window['value_before_start']]+[e['value'] for e in window['transitions']]
    return None if values[0] is None else len(set(values))==1

def check_signal_sequence(events, expected_sequence):
    if not expected_sequence: return True
    i=0
    for event in events:
        if event==expected_sequence[i]:
            i+=1
            if i==len(expected_sequence): return True
    return False

def calculate_cycle_latency(clock_edges,start_event,end_event):
    if end_event<start_event: raise ValueError('Reversed events')
    return sum(start_event<t<=end_event for t in clock_edges)

def edge_query(vcd, signal, start, end, action):
    vcd.window(start,end)
    series,width=vcd.series(signal)
    if width != 1: raise ValueError('Edge queries require a one-bit signal')
    lo=bisect_left(series,start,key=lambda x:x[0]); hi=bisect_right(series,end,key=lambda x:x[0])
    prev=series[lo-1][1] if lo else None
    old,new=('1','0') if action=='falling_edges' else ('0','1')
    edges=[]
    for t,val in series[lo:hi]:
        if prev==old and val==new: edges.append(t)
        prev=val
    if action=='latency':
        return {'signal':signal,'start':start,'end':end,'analysis':sum(start<t<=end for t in edges),'definition':'known rising edges in (start,end]'}
    if len(edges)>200: raise ValueError(f'{len(edges)} edges exceed limit 200; narrow window')
    return {'signal':signal,'start':start,'end':end,'analysis':edges}
