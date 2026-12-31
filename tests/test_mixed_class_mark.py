import json
from git_fixture import GitFixture


class MixedClassMark(GitFixture):
    def test_literal_xfail_does_not_hide_skip(self):
        before = "import pytest\nclass TestExample:\n    def test_check(self):\n        assert True\n"

        def source(marks):
            return before.replace("    def test_check", "    pytestmark = " + marks + "\n    def test_check")

        skip = "pytest.mark.skip(reason='halt')"
        paths = (
            "test_xfail_alone.py",
            "test_xfail_call.py",
            "test_xfail_first.py",
            "test_not_marker.py",
        )
        base = self.commit({path: before for path in paths})
        head = self.commit(dict(zip(paths, (
            source("[pytest.mark.xfail]"),
            source(f"[{skip}, pytest.mark.xfail()]"),
            source(f"[pytest.mark.xfail, {skip}]"),
            source(f"[None, {skip}]"),
        ))))
        result = self.scan(base, head)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(
            [(f["rule"], f["path"]) for f in report["findings"]],
            [("AP-T003", "test_xfail_call.py"), ("AP-T003", "test_xfail_first.py")],
        )
