"""Run one independent investigation per matching log/VCD pair."""
import argparse,json
from pathlib import Path
from agents.waveform_agent import WaveformAgent

def main():
    p=argparse.ArgumentParser(); p.add_argument('--data',required=True); p.add_argument('--spec',required=True); p.add_argument('--output',default='reports'); p.add_argument('--limit',type=int); p.add_argument('--max-rounds',type=int,default=10); a=p.parse_args()
    root=Path(a.data); out=Path(a.output); out.mkdir(parents=True,exist_ok=True)
    pairs=[]
    for log in sorted(root.glob('*_runx.log')):
        vcd=log.with_name(log.name.replace('_runx.log','_waves.vcd'))
        if vcd.is_file(): pairs.append((log,vcd))
        else: print('Missing VCD:',log.name)
    print(f'{len(pairs)} matching filename pairs; verify they came from the same simulation run.')
    if not pairs: return
    agent=WaveformAgent(max_rounds=a.max_rounds)
    for log,vcd in pairs[:a.limit]:
        print('Investigating',log.name,flush=True)
        result=agent.analyze_log(log,[vcd],a.spec)
        (out/(log.stem+'.json')).write_text(json.dumps(result,indent=2),encoding='utf-8')
        print(result['response_status'],flush=True)
if __name__=='__main__': main()
