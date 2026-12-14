"""Unit checks using small synthetic fixtures, not live market prices."""
import unittest
from governance_core import *
from test_control_core import sample

class GovernanceTest(unittest.TestCase):
    def setUp(self):
        self.market={"asOf":"2025-02-10","source":"ORE example",
                     "rows":[["2025-02-10","IR_SWAP/RATE/USD/1Y","0.03"],
                             ["2025-02-10","FX/RATE/EUR/USD","1.2"],
                             ["2025-02-10","FX/RATE/EUR/USD","1.2"],
                             ["2025-02-10","SWAPTION/RATE_NVOL/USD/1Y/1Y/ATM","-0.01"]]}
    def test_quality(self):
        q=quality(self.market,"2025-02-10");self.assertEqual(q["flagged"],3);self.assertEqual(q["duplicateRows"],2)
    def test_comparison(self):
        rows=quote_comparison(self.market,self.market)
        self.assertEqual(next(x for x in rows if x["identifier"].startswith("FX"))["status"],"AMBIGUOUS")
        self.assertEqual(quote_unit("BASIS_SWAP/BASIS_SPREAD/USD"),("bp",10000))
    def test_ipv(self):
        r=ipv(self.market,"date,quote,independentValue\n2025-02-10,IR_SWAP/RATE/USD/1Y,0.031\n2025-02-10,FX/RATE/EUR/USD,1.2\n2025-02-10,MISSING,1",0.0001)
        self.assertEqual([x["status"] for x in r],["EXCEPTION","AMBIGUOUS","UNMATCHED"])
        with self.assertRaises(ValueError):ipv(self.market,"date,quote,independentValue\n2025-02-10,x",.1)
    def test_reconcile(self):
        a=sample();r=reconcile(a,"tradeId,date,currency,npv\na,2025-02-10,USD,79",.5)
        self.assertEqual(r[0]["status"],"EXCEPTION");self.assertEqual(r[1]["status"],"MISSING INDEPENDENT MARK")
    def test_pnl_ledger(self):
        a=sample();b=sample((100,-25));a["created"]="2025-02-10T00:00:01Z";b["created"]="2025-02-10T00:00:02Z"
        r=compare_marks(a,b);changed=adjusted_pnl(r,"tradeId,amount\na,5\nb,-2",True)
        self.assertEqual(changed["cashAdjustedPnl"],18)
        with self.assertRaises(ValueError):adjusted_pnl(compare_marks(a,b),"tradeId,amount\na,0",True)
    def test_unit(self):
        self.assertEqual(quote_unit("FX_OPTION/RATE_LNVOL/EUR/USD/1Y/25RR"),("vol pts",100))
        self.assertEqual(quote_unit("SWAPTION/RATE_NVOL/USD/1Y/1Y/ATM"),("bp",10000))
if __name__=="__main__":unittest.main()
