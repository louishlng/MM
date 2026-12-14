import unittest,math
from datetime import date
from counterparty_core import *
from control_core import digest
def groups():
    return [{"setKey":"a","counterparty":"C","nettingSet":"N1","identified":True,"noteOnly":False,"trades":[{"tradeId":"a1","npv":100},{"tradeId":"a2","npv":-70}]},
            {"setKey":"b","counterparty":"C","nettingSet":"N2","identified":True,"noteOnly":False,"trades":[{"tradeId":"b1","npv":50}]}]
def agreement(csa=True):return {"legalNetting":True,"csa":csa,"receiveThreshold":5,"postThreshold":5,"mta":1,"frequencyDays":1,"settlementLagDays":1,"mporDays":2}
def balance(v):return {"currency":"USD","lots":[{"asset":"Cash","currency":"USD","amount":v,"fxToBase":1,"haircutPct":0,"eligible":True,"direction":"RECEIVED"}]}
class CCRTest(unittest.TestCase):
 def test_unconfirmed_is_gross(self):
    r=current_exposure(groups(),{}, {},{},"USD");self.assertEqual(r[0]["currentExposure"],100);self.assertFalse(r[0]["legalNetting"])
 def test_missing_balance_unknown(self):
    r=current_exposure(groups(),{"a":agreement()},{},{},"USD");self.assertIsNone(r[0]["currentExposure"]);self.assertIsNone(r[0]["variationMarginCall"])
 def test_csa_margin(self):
    r=current_exposure(groups(),{"a":agreement()},{"a":balance(20)},{},"USD")[0];self.assertEqual(r["netMark"],30);self.assertEqual(r["currentExposure"],10);self.assertEqual(r["variationMarginCall"],5)
 def test_fx_haircut(self):
    lots=[{"amount":100,"currency":"HKD","fxToBase":.128,"direction":"RECEIVED","haircutPct":10,"eligible":True}]
    self.assertAlmostEqual(effective_balance(lots,"USD")["signed"],11.52)
 def test_pfe_joint_not_sum(self):
    r=current_exposure(groups(),{"a":agreement(False),"b":agreement(False)},{},{"C":"P"},"USD")
    d=date.fromisoformat("2026-06-01");p={"a":{d:{str(i):100 if i<2 else 0 for i in range(40)}},"b":{d:{str(i):100 if 2<=i<4 else 0 for i in range(40)}}}
    # use 95% nearest rank: each set tail at rank 38 is zero, combined tail 100.
    z=profiles(p,r,"2026-05-12",.95,"static",{"positiveMarkPct":0,"hazardMultiplier":1},.02,.4,.03,True)
    self.assertEqual([x["peakPfe"] for x in z["sets"]],[0,0]);self.assertEqual(z["jointGroups"][0]["peakPfe"],100)
    z2=profiles({"a":p["a"]},r,"2026-05-12",.95,"static",{"positiveMarkPct":0,"hazardMultiplier":1},.02,.4,.03,True)
    self.assertEqual(z2["jointGroups"],[])
 def test_path_rectangular(self):
    hdr="setKey,asOf,date,pathId,currency,npv\n";text=hdr+"a,2026-05-12,2026-05-13,1,USD,5\na,2026-05-12,2026-05-13,2,USD,8\na,2026-05-12,2026-05-14,1,USD,3\n"
    with self.assertRaises(ValueError):parse_paths(text,"USD","2026-05-12",{"a"})
 def test_limit_missing_pfe(self):
    r=current_exposure(groups(),{}, {},{},"USD");limits=[{"target":"GROUP:C","metric":"PFE","threshold":500,"warning":80}]
    self.assertEqual(limit_checks(limits,r)[0]["status"],"UNAVAILABLE")
 def test_report_header(self):
    d=attach_report_header({"summary":{"exposure":100},"current":[]},{"id":"run1","kind":"CURRENT","currency":"USD"});self.assertEqual(d["summary"]["id"],"run1");self.assertEqual(d["metricsSummary"]["exposure"],100)
 def test_set_identity(self):
    a={"tradeId":"a","counterparty":"C","nettingSet":"N","tradeType":"Swap"}
    self.assertNotEqual(set_key(a),set_key({**a,"counterparty":"D"}))
    self.assertNotEqual(set_key({**a,"nettingSet":""}),set_key({**a,"tradeId":"b","nettingSet":""}))
if __name__=="__main__":unittest.main()
