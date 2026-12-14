import unittest
from access_core import *
class AccessTest(unittest.TestCase):
 def test_roles(self):
    self.assertTrue(allowed("viewer","GET","/api/control"))
    self.assertFalse(allowed("viewer","POST","/api/blotter/trades"))
    self.assertTrue(allowed("viewer","POST","/api/institution/assistant"))
    self.assertTrue(allowed("trader","POST","/api/control/preview"))
    self.assertFalse(allowed("trader","POST","/api/control/limits"))
    self.assertFalse(allowed("risk","POST","/api/blotter/trades"))
    self.assertFalse(allowed("risk","GET","/api/institution/users"))
    self.assertTrue(allowed("admin","POST","/api/institution/users"))
 def test_password_hash(self):
    hashed=hash_password("temporary-long-test-password")
    self.assertTrue(verify_password("temporary-long-test-password",hashed))
    self.assertFalse(verify_password("temporary-wrong-password",hashed))
    self.assertNotIn("temporary",hashed)
    with self.assertRaises(ValueError):hash_password("short")
if __name__=="__main__":unittest.main()
