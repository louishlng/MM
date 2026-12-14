from datetime import date
import unittest,xml.etree.ElementTree as ET
from lifecycle_core import lifecycle, confirmed_events
D=date.fromisoformat
def fixture():
    return {"initial":[100,100,100],"spots":[100,100,100],"strike":.8,"call":1,"coupon":.01,"nominal":10000,"notes":2,"issue_price":1,
      "t":ET.fromstring("<FCNTerms><Position>Long</Position></FCNTerms>"),"issue":D("2026-01-01"),"first":D("2026-01-02"),"expiry":D("2026-01-05"),"settlement":D("2026-01-07"),"periods":[(D("2026-01-01"),D("2026-01-05"),D("2026-01-07"))],
      "events":[(D("2026-01-02"),0,1,3,D("2026-01-06")),(D("2026-01-05"),0,0,0,D("2026-01-07"))],
      "fix":{},"tickers":["A","B","C"],"cash_exp":0,"phys_exp":0}
class LifecycleTest(unittest.TestCase):
 def test_missing(self):
    p=fixture();p["fix"][D("2026-01-05")]=[50,90,100];r=lifecycle(p,D("2026-01-05"));self.assertEqual(r["status"],"FIXINGS REQUIRED");self.assertIsNone(r["terminal"]);self.assertEqual(len(r["cash"]),1)
 def test_autocall(self):
    p=fixture();p["fix"][D("2026-01-02")]=[110,100,105];r=lifecycle(p,D("2026-01-06"));self.assertEqual(r["status"],"AUTOCALLED");self.assertEqual(next(x for x in r["cash"] if "coupon" in x["type"])["amount"],66.66)
 def test_physical(self):
    p=fixture();p["fix"]={D("2026-01-02"):[90,105,100],D("2026-01-05"):[50,100,120]};r=lifecycle(p,D("2026-01-07"));self.assertEqual(r["delivery"][0]["shares"],250);self.assertEqual(r["status"],"PHYSICAL")
 def test_confirmation_exact(self):
    p=fixture();r=lifecycle(p,D("2026-01-01"));e=r["cash"][0];wrong={**{k:v for k,v in e.items() if k!="status"},"amount":10};self.assertNotEqual(confirmed_events(r,[{"action":"CONFIRMED","event":wrong,"created":"test"}])["cash"][0]["status"],"CONFIRMED BY USER")
if __name__=="__main__":unittest.main()
