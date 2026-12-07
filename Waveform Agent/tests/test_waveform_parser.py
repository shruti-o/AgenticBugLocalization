import unittest
from tools.waveform_parser import *
class TestParser(unittest.TestCase):
    def test_queries(self):
        v=load_vcd('data/example.vcd')
        self.assertEqual(get_signal_value_at(v,'tb.valid',12),'1')
        self.assertEqual(detect_rising_edges(signal_window(v,'tb.clk',5,20)),[5,15])
        self.assertEqual(get_timescale(v)['unit'],'ns')
        self.assertEqual(calculate_cycle_latency([5,15],5,20),1)
        self.assertEqual(v.ticks(1,'us'),1000)
        self.assertTrue(detect_stuck_signal(signal_window(v,'tb.valid',11,20)))
if __name__=='__main__': unittest.main()
