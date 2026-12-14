import unittest,math
from capital_core import *
class CapitalTest(unittest.TestCase):
 def test_sa_unmargined(self):
    r=saccr({"marketValue":100,"collateral":20,"addon":50,"attested":True})
    self.assertAlmostEqual(r["ead"],182)
 def test_sa_margin_floor_cap(self):
    r=saccr({"marketValue":100,"collateral":90,"addon":20,"margined":True,"threshold":50,"mta":5,"nica":0,"unmarginedCollateral":90,"unmarginedAddon":20,"attested":True})
    self.assertTrue(r["capApplied"]);self.assertAlmostEqual(r["ead"],42)
 def test_sa_excess_collateral(self):
    r=saccr({"marketValue":0,"collateral":100,"addon":10,"attested":True});self.assertEqual(r["replacementCost"],0);self.assertTrue(.05<r["multiplier"]<1)
 def test_missing_attestation(self):
    with self.assertRaises(ValueError):saccr({"marketValue":0,"collateral":0,"addon":1})
 def test_frtb_same_bucket(self):
    p={"attested":True,"sensitivities":"riskClass,measure,bucket,factor,sensitivity,riskWeight\nGIRR,DELTA,USD,A,100,0.1\nGIRR,DELTA,USD,B,100,0.1","correlations":"riskClass,measure,level,left,right,correlation\nGIRR,DELTA,WITHIN,USD/A,USD/B,0.5"}
    r=frtb(p);self.assertAlmostEqual(r["deltaVegaMaximum"],math.sqrt(325));self.assertIsNone(r["capitalWithExternalComponents"])
    p["correlations"]=""
    with self.assertRaises(ValueError):frtb(p)
 def test_cva(self):
    r=bacva({"attested":True,"charges":"counterparty,scva\nA,100\nB,100"})
    self.assertAlmostEqual(r["reducedAggregationBeforeDiscount"],math.sqrt(25000));self.assertAlmostEqual(r["reducedCapitalKernel"],.65*math.sqrt(25000))
 def test_cva_netting(self):
    r=bacva({"attested":True,"inputMode":"netting","charges":"counterparty,nettingSet,ead,effectiveMaturity,riskWeight,imm\nA,N1,1400,2,0.05,true"});self.assertAlmostEqual(r["standalone"][0]["scva"],100);self.assertAlmostEqual(r["reducedCapitalKernel"],65)
if __name__=="__main__":unittest.main()
