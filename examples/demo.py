"""Run three real, offline CLI comparisons in a disposable Git repository."""

import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
BASE = """import unittest


def test_trim():
    assert " x ".strip() == "x"
    assert "".strip() == ""


def test_lower():
    assert "AB".lower() == "ab"


def test_split():
    assert "x,y".split(",") == ["x", "y"]
"""
CANDIDATE = """import unittest


def test_trim():
    assert " x ".strip() == "x"


@unittest.skip("pending review")
def test_split():
    assert "x,y".split(",") == ["x", "y"]
"""


def git(repo, *args):
    # Keep the synthetic commits independent of the caller's Git identity and hooks.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0",
               GIT_AUTHOR_DATE="2000-01-01T00:00:00Z", GIT_COMMITTER_DATE="2000-01-01T00:00:00Z")
    return subprocess.check_output(
        ["git", "-C", str(repo), "-c", "user.name=AgentProof Demo",
         "-c", "user.email=demo@example.invalid", *args],
        env=env, text=True, timeout=30,
    ).strip()


def commit(repo, message, source):
    path = repo / "test_strings.py"
    path.write_text(source, encoding="utf-8", newline="\n")
    git(repo, "add", "--", path.name)
    git(repo, "commit", "-qm", message)
    return git(repo, "rev-parse", "HEAD")


def compare(repo, label, base, head, expected_code, expected_rules=()):
    print(f"\n{label} (expected exit {expected_code})", flush=True)
    result = subprocess.run(
        [sys.executable, "-m", "agentproof", "--repo", str(repo),
         "--base", base, "--head", head],
        cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        check=False, timeout=60,
    )
    print(result.stdout, end="")
    print(f"CLI exit {result.returncode}", flush=True)
    if result.returncode != expected_code:
        raise SystemExit("Unexpected CLI exit code")
    if sorted(re.findall(r"\bAP-T\d+\b", result.stdout)) != sorted(expected_rules):
        raise SystemExit("Unexpected advisory findings")


def main():
    with tempfile.TemporaryDirectory(prefix="agentproof-demo-") as directory:
        repo = Path(directory)
        git(repo, "init", "-q", "--template=")
        base = commit(repo, "Add string tests", BASE)
        comment = commit(repo, "Document test scope", "# String examples\n" + BASE)
        candidate = commit(repo, "Revise string tests", CANDIDATE)
        broken = commit(repo, "Introduce a syntax error", CANDIDATE + "\ndef test_broken(\n")

        compare(repo, "Comment only", base, comment, 0)
        compare(repo, "One fewer assert, one deleted test, one new skip", comment, candidate, 0,
                ("AP-T001", "AP-T002", "AP-T003"))
        compare(repo, "Unparseable candidate", candidate, broken, 2)


if __name__ == "__main__":
    main()
