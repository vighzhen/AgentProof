import unittest

from agentproof.testsyntax import tests_in as parse_tests


class TestXfailMix(unittest.TestCase):
    def test_module_and_class_markers(self):
        cases = (
            ("pytest.mark.xfail(reason='known')", True),
            ("pytest.mark.xfail(strict=True)", True),
            ("pytest.mark.xfail(True, reason='known')", True),
            ("pytest.mark.xfail", True),
            ("None", False),
            ("pytest.mark.xfail(**options)", False),
            ("pytest.mark.xfail(reason=reason)", False),
        )
        for scope in ("module", "class"):
            for expression, expected in cases:
                with self.subTest(scope=scope, expression=expression):
                    xfail = expression
                    mark = f"pytestmark = [{xfail}, pytest.mark.skip(reason='maintenance')]"
                    if scope == "module":
                        source = f"import pytest\n{mark}\ndef test_case(): assert True\n"
                    else:
                        source = f"import pytest\nclass TestCases:\n    {mark}\n    def test_case(self): assert True\n"
                    result = parse_tests(source)
                    self.assertIsNotNone(result)
                    ((signature, (test,)),) = result[0].items()
                    self.assertIs(test.skip is not None, expected, signature)
