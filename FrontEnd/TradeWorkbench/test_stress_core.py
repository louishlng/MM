import unittest
from stress_core import *
class StressTest(unittest.TestCase):
 def test_validation(self):
    self.assertEqual(validate_shocks({"equity":-20,"rates":0},"ORE"),{"equity":-20})
    for s,e in [({"equity":-101},"ORE"),({"dividend":5},"ORE"),({"normalvol":2},"FCN"),({"credit":4,"issuer":5},"FCN")]:
        with self.assertRaises(ValueError):validate_shocks(s,e)
 def test_incomplete_not_zero(self):
    ts=[{"tradeId":"a","portfolio":"P"},{"tradeId":"b","portfolio":"P"}];s={"id":"x","name":"test","shocks":{"equity":-20}}
    a=results_for(ts,{"a":10,"b":20},{"a":2},s,5);self.assertIsNone(a["loss"]);self.assertEqual(a["status"],"INCOMPLETE")
    b=results_for(ts,{"a":10,"b":20},{"a":2,"b":23},s,5);self.assertEqual(b["loss"],5);self.assertEqual(b["budgetStatus"],"BREACH")
 def test_reverse_grid(self):
    r=reverse_summary([{"multiplier":.5,"loss":None},{"multiplier":1,"loss":12} ],10)
    self.assertEqual(r["firstTestedCrossing"],1);self.assertTrue(r["earlierUnavailable"])
    self.assertEqual(reverse_summary([{"multiplier":1,"loss":2}],10)["status"],"NO CROSSING ON TESTED GRID")
if __name__=="__main__":unittest.main()
