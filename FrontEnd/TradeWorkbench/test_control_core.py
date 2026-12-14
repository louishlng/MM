"""Regression checks for controls and snapshot arithmetic; no ORE runtime required."""
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from control_core import *

def sample(values=(80.,-20.),revision=1):
    return {"id":uid(),"name":"test","created":stamp(),"valuationDate":"2025-02-10","scope":"","currency":"USD","revision":revision,"engine":"ORE","marketId":"demo",
            "trades":[{"tradeId":"a","portfolio":"P","assetClass":"equity","tradeType":"Swap","economicsHash":"a"},{"tradeId":"b","portfolio":"Q","assetClass":"fx","tradeType":"Forward","economicsHash":"b"}],
            "values":{k:{"npvBase":v,"notionalBase":100} for k,v in zip(("a","b"),values)},"sensitivities":{},"stress":{},"var":{}}
class ControlTest(unittest.TestCase):
    def test_coverage(self):
        a=sample((80.,None))
        self.assertIsNone(measures(a)["grossNpv"]);self.assertEqual(cube(a,"portfolio")[0]["npv"],80)
        self.assertIsNone(measures(a)["var"])
    def test_breach(self):
        with TemporaryDirectory() as d, storage(Path(d)/"risk.sqlite") as c:
            limit={"id":"limit","name":"P gross NPV","scope":"P","currency":"USD","metric":"grossNpv","threshold":50,"warning":80,"enabled":True}
            c.execute("INSERT INTO limits VALUES (?,?)",("limit",encode(limit)))
            a=sample();store_capture(c,a);self.assertEqual(breach_list(c)[0]["state"],"OPEN")
            b=sample((None,2));store_capture(c,b);self.assertEqual(breach_list(c)[0]["state"],"OPEN")
            r=sample((20,2));store_capture(c,r);self.assertEqual(breach_list(c)[0]["state"],"RESOLVED")
            self.assertEqual(capture_read(c,a["id"])["values"]["a"]["npvBase"],80)
    def test_scope(self):
        a=sample();a["scope"]="P";a["trades"]=a["trades"][:1]
        self.assertIsNone(capture_scope_rows(a,""));self.assertEqual(measures(a)["grossNpv"],80)
    def test_market_dedup(self):
        with TemporaryDirectory() as d,storage(Path(d)/"x.sqlite") as c:
            m={"asOf":"2025-02-10","rows":[["2025-02-10","FX/RATE/EUR/USD","1.1"]]}
            k=market_store(c,m);self.assertEqual(k,market_store(c,m));self.assertEqual(market_read(c,k),m)
    def test_pnl(self):
        a=sample();b=sample((100,-25));a["created"]="2025-02-10T00:00:01Z";b["created"]="2025-02-10T00:00:02Z"
        r=compare_marks(a,b);self.assertEqual(r["markChange"],15);self.assertIsNone(r["officialPnl"])
        b["currency"]="HKD"
        with self.assertRaises(ValueError):compare_marks(a,b)
if __name__=="__main__": unittest.main()
