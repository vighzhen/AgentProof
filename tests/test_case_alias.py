import unittest

from agentproof.testsyntax import tests_in as parse_tests


class CaseAliasTests(unittest.TestCase):
    def test_class_skip(self):
        for setup, base, expected in [
            ("import unittest as ut", "ut.TestCase", True),
            ("Base = unittest.TestCase", "Base", True),
            ("Base = unittest.IsolatedAsyncioTestCase", "Base", True),
            ("import unittest as ut\nBase = ut.TestCase", "Base", True),
            ("Base = unittest.TestCase\nBase = object", "Base", False),
            ("import unittest as ut\nut = other", "ut.TestCase", False),
            ("import unittest as ut\nut.TestCase = object", "unittest.TestCase", False),
            ("unittest.TestCase = object\nBase = unittest.TestCase", "Base", False),
            ("unittest.TestCase = object\nfrom unittest import TestCase as Base", "Base", False),
            ("Base = unittest.TestCase\nunittest.TestCase = object", "Base", True),
            ("unittest.TestCase = object", "unittest.IsolatedAsyncioTestCase", True),
            ("import unittest as ut\nut.TestCase = object\nut = object", "unittest.TestCase", False),
            ("import other as ut", "ut.TestCase", False),
            ("if flag:\n    Base = unittest.TestCase", "Base", False),
        ]:
            with self.subTest(setup=setup):
                source = (f"import unittest\n{setup}\n@unittest.skip('fixture')\n"
                          f"class TestPay({base}):\n    def test_pay(self): assert True\n")
                entry = parse_tests(source)[0]["TestPay.test_pay"][0]
                self.assertEqual(bool(entry.skip), expected)
