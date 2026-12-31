import json
from git_fixture import GitFixture


class MixedModuleMark(GitFixture):
    def test_mixed_pytestmark_only_reports_statically_valid_skips(self):
        before = "import pytest\ndef test_ok():\n    assert True\n"
        paths = ("test_a.py", "test_b.py", "test_c.py", "test_d.py")
        skip = "pytest.mark.skip(reason='halt')"
        expressions = (
            f"[pytest.mark.xfail, {skip}]",
            f"[{skip}, pytest.mark.xfail()]",
            "[pytest.mark.xfail]",
            f"[None, {skip}]",
        )
        base = self.commit(dict.fromkeys(paths, before))
        head = self.commit(dict(zip(paths, (
            before + f"pytestmark = {expression}\n" for expression in expressions
        ))))
        result = self.scan(base, head)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            [(f["rule"], f["path"]) for f in json.loads(result.stdout)["findings"]],
            [("AP-T003", "test_a.py"), ("AP-T003", "test_b.py")],
        )
