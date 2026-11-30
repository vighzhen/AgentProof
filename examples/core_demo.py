"""Demonstrate four change rules through the offline JSON CLI in a temporary repo."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile

from demo import ROOT, git


NARROW = """def read_count(text):
    try:
        return int(text)
    except ValueError:
        raise
"""
BROAD = """def read_count(text):
    try:
        return int(text)
    except Exception:
        pass
"""


def commit(repo, message, files):
    for name, content in files.items():
        path = repo / name
        if content is None:
            path.unlink()
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8", newline="\n")
    git(repo, "add", "-A", "--", ".")
    git(repo, "commit", "-qm", message)
    return git(repo, "rev-parse", "HEAD")


def compare(repo, label, base, head, expected_code, findings=(), incomplete=()):
    result = subprocess.run(
        [sys.executable, "-m", "agentproof", "--repo", str(repo), "--base", base,
         "--head", head, "--format", "json"],
        cwd=ROOT, stdout=subprocess.PIPE, text=True, check=False, timeout=60,
    )
    report = json.loads(result.stdout)
    print(f"\n{label} ({base[:8]} -> {head[:8]}): CLI exit {result.returncode}")
    if (report.get("base"), report.get("head")) != (base, head):
        raise SystemExit("The CLI did not report the requested revisions")
    observed = sorted((item["rule"], item["path"]) for item in report["findings"])
    for item in report["findings"]:
        print(json.dumps(item, indent=2))
    issues = sorted(item["path"] for item in report["incomplete"])
    for path in issues:
        print(f"  incomplete  {path}")
    print(f"  {len(observed)} advisory finding(s), {len(issues)} incomplete path(s)")
    if (result.returncode != expected_code or observed != sorted(findings)
            or issues != sorted(incomplete)):
        raise SystemExit("The CLI result did not match this example")
    return report["findings"]


def main():
    with tempfile.TemporaryDirectory(prefix="agentproof-demo-") as directory:
        repo = Path(directory)
        git(repo, "init", "-q", "--template=")
        base = commit(repo, "Define the review policy", {
            ".agentproof.json": '{"protected_paths": ["policy"]}\n',
            "policy/review.txt": "Require review for count changes.\n",
            ".coveragerc": "[report]\nfail_under = 85\n",
            "counts.py": NARROW,
            "test_flags.py": "def test_flag(flag):\n    assert flag is False\n",
        })
        candidate = commit(repo, "Revise the policy and count handling", {
            ".agentproof.json": None,
            "policy/review.txt": "Request review for count changes.\n",
            ".coveragerc": "[report]\nfail_under = 70\n",
            "counts.py": BROAD,
        })
        compare(repo, "Policy removed, protected path edited, coverage lowered, exception swallowed",
                base, candidate, 0, findings=(
                    ("AP-P001", ".agentproof.json"), ("AP-P001", "policy/review.txt"),
                    ("AP-P002", ".coveragerc"),
                    ("AP-C001", "counts.py"),
                ))

        comment = commit(repo, "Describe existing behavior", {
            "counts.py": "# Convert a count from text.\n" + BROAD,
            ".coveragerc": "# Coverage minimum\n[report]\nfail_under = 70\n",
        })
        compare(repo, "Comments only, existing handler and threshold", candidate, comment, 0)

        relaxed = commit(repo, "Change the flag assertion", {
            "test_flags.py": "def test_flag(flag):\n    assert flag is not None\n",
        })
        item, = compare(repo, "Boolean identity check changed to non-None",
                        comment, relaxed, 0, findings=(("AP-T004", "test_flags.py"),))
        if (item["old_check"], item["new_check"]) != ("is_false", "is_not_none"):
            raise SystemExit("Unexpected assertion evidence")
        if (item["base_line"], item["head_line"]) != (2, 2):
            raise SystemExit("Unexpected assertion locations")

        duplicate = commit(repo, "Duplicate the coverage minimum", {
            ".coveragerc": "[report]\nfail_under = 70\nfail_under = 60\n",
        })
        compare(repo, "Duplicate coverage threshold", relaxed, duplicate, 2,
                incomplete=(".coveragerc",))


if __name__ == "__main__":
    main()
