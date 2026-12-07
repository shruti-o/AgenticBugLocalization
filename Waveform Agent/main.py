import argparse,json
from pathlib import Path
from agents.waveform_agent import WaveformAgent

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--log',required=True); p.add_argument('--vcd',nargs='+',required=True)
    p.add_argument('--spec'); p.add_argument('--spec-text'); p.add_argument('--output',default='waveform_report.json')
    a=p.parse_args()
    result=WaveformAgent().analyze_log(a.log,a.vcd,a.spec,a.spec_text)
    Path(a.output).write_text(json.dumps(result,indent=2)); print(json.dumps(result,indent=2))
if __name__=='__main__': main()
