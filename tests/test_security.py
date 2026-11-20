import sys, unittest
sys.path.insert(0, "backend")
from app import security as s

class SecurityTests(unittest.TestCase):
    def test_hash_roundtrip(self):
        h = s.hash_password("correct horse battery")
        self.assertTrue(s.verify_password("correct horse battery", h))
        self.assertFalse(s.verify_password("wrong password!!", h))
    def test_hash_is_salted_and_not_plain(self):
        a, b = s.hash_password("same-password-1"), s.hash_password("same-password-1")
        self.assertNotEqual(a, b)
        self.assertNotIn("same-password-1", a)
    def test_short_password_rejected(self):
        with self.assertRaises(ValueError): s.hash_password("short")
    def test_missing_or_garbage_hash_never_verifies(self):
        self.assertFalse(s.verify_password("x"*12, None))
        self.assertFalse(s.verify_password("x"*12, ""))
        self.assertFalse(s.verify_password("x"*12, "scrypt$bad"))
        self.assertFalse(s.verify_password("x"*12, "md5$1$2$3$4$5"))
    def test_tokens_unique_and_only_hash_matches(self):
        t1, h1 = s.new_session_token(); t2, h2 = s.new_session_token()
        self.assertNotEqual(t1, t2); self.assertEqual(s.hash_token(t1), h1)
        self.assertNotEqual(h1, t1); self.assertGreaterEqual(len(t1), 40)

if __name__ == "__main__": unittest.main()
