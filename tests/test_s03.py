import unittest
from core.s03 import forecast_schedule


class FutureScheduleTest(unittest.TestCase):
    def test_future_keeps_history_and_switches_at_cutoff(self):
        a={'mode':'shut'}; b={'mode':'produce_bhp','target':12}
        history={'end_day':5,'events':[{'day':0,'wells':{'W':a}}]}
        future={'end_day':8,'events':[{'day':5,'wells':{'W':b}}]}
        joined=forecast_schedule(history,future)
        self.assertEqual(joined['events'],history['events']+future['events'])
        self.assertEqual(joined['end_day'],8)
        with self.assertRaises(ValueError):
            forecast_schedule(history,{**future,'events':[{'day':6,'wells':{'W':b}}]})
