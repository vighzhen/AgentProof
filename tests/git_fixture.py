"""Run the public CLI against isolated, disposable Git histories."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest


ROOT = Path(__file__).resolve().parents[1]


class GitFixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)
        self.git_env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        self.git_env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        self.git("init", "-q", "--template=")

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-C", self.repo, "-c", "user.name=Fixture",
             "-c", "user.email=fixture@example.invalid", *args],
            env=self.git_env, text=True, timeout=30,
        ).strip()

    def commit(self, changes):
        for name, source in changes.items():
            path = self.repo / name
            if source is None:
                path.unlink()
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(textwrap.dedent(source).lstrip("\n"), encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-qm", "fixture")
        return self.git("rev-parse", "HEAD")

    def scan(self, base, head=None, output_format="json", *extra):
        command = [sys.executable, "-m", "agentproof", "--repo", str(self.repo),
                   "--base", base, "--format", output_format]
        if head is not None:
            command.extend(["--head", head])
        command.extend(extra)
        return subprocess.run(
            command, cwd=ROOT, env=self.git_env, capture_output=True, text=True, timeout=30,
        )
