import unittest,json
from agents.waveform_agent import WaveformAgent
class FakeLLM:
    def generate_structured(self,system_prompt,user_prompt,output_schema):
        history=json.loads(user_prompt)['query_history']
        if not history:
            return output_schema.model_validate({'queries':[{'action':'value','file':'V1','signal':'tb.valid','start':15}]})
        return output_schema.model_validate({'final':True,'findings':[{'observation':'valid is 1','reasoning':'Acceptance not captured','evidence_ids':[history[0]['evidence_id']],'relation':'UNCERTAIN'}]})
class TestAgent(unittest.TestCase):
    def test_standalone(self):
        r=WaveformAgent(FakeLLM()).analyze_log('data/example.log',['data/example.vcd'],spec_path='data/example.md')
        self.assertEqual(r['response_status'],'SUCCESS',r)
        self.assertEqual(r['evidence'][0]['observations']['value'],'1')
