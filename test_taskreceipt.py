import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CLI = Path(__file__).with_name("taskreceipt.py")


class TaskReceiptTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.git("init", "-q")
        self.source = self.root / "example.txt"
        self.source.write_text("original\n", encoding="utf-8")
        (self.root / ".gitignore").write_text("ignored/\n", encoding="utf-8")
        self.git("add", ".")
        self.git("-c", "user.name=TaskReceipt Tests", "-c", "user.email=test@example.com",
                 "commit", "-qm", "Begin fixture")

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.root, capture_output=True, check=True)

    def cli(self, *args, code=0, cwd=None):
        run = subprocess.run(
            [sys.executable, str(CLI), *args], cwd=cwd or self.root,
            text=True, capture_output=True,
        )
        self.assertEqual(run.returncode, code, run.stdout + run.stderr)
        return run.stdout

    def start(self, *extra):
        self.cli("start", "--goal", "Improve export", "--check", "tests", *extra)

    def run_check(self, script="pass", *, code=0, cwd=None):
        return self.cli("run", "tests", "--", sys.executable, "-c", script, code=code, cwd=cwd)

    def test_pending_pass_stale_and_rerun(self):
        self.start()
        self.assertIn("tests: pending", self.cli("verify", code=1))
        self.run_check()
        self.assertIn("tests: passed", self.cli("verify"))
        self.source.write_text("edited\n", encoding="utf-8")
        self.assertIn("tests: stale", self.cli("verify", code=1))
        self.run_check()
        self.assertIn("tests: passed", self.cli("verify"))
        self.git("add", "example.txt")
        self.git("-c", "user.name=TaskReceipt Tests", "-c", "user.email=test@example.com",
                 "commit", "-qm", "Commit verified files")
        self.assertIn("tests: passed", self.cli("verify"))

    def test_untracked_files_count_and_ignored_files_do_not(self):
        self.start()
        self.run_check()
        ignored = self.root / "ignored"
        ignored.mkdir()
        (ignored / "cache").write_bytes(b"generated")
        self.cli("verify")
        (self.root / "new file.txt").write_bytes(b"new source")
        self.assertIn("tests: stale", self.cli("verify", code=1))

    def test_failed_and_mutating_runs_do_not_pass_verification(self):
        self.start()
        self.run_check()
        self.run_check("raise SystemExit(7)", code=7)
        self.assertIn("tests: failed (exit 7)", self.cli("verify", code=1))
        self.run_check("from pathlib import Path; Path('example.txt').write_bytes(b'changed')",
                       code=1)
        self.assertIn("tests: changed", self.cli("verify", code=1))

    def test_replacing_a_task_resets_only_that_worktree(self):
        self.start()
        self.run_check()
        self.cli("start", "--goal", "Second task", "--check", "tests", code=2)
        self.assertIn("tests: passed", self.cli("verify"))
        linked = self.root / "linked"
        self.git("worktree", "add", "--detach", os.fspath(linked), "HEAD")
        self.cli("status", cwd=linked, code=2)
        self.cli("start", "--goal", "Linked task", "--check", "tests", cwd=linked)
        self.run_check(cwd=linked)
        self.cli("start", "--replace", "--goal", "Second task", "--check", "tests")
        self.assertIn("tests: pending", self.cli("status"))
        self.assertIn("tests: passed", self.cli("verify", cwd=linked))

    def test_commands_run_from_the_worktree_root(self):
        self.start()
        nested = self.root / "nested"
        nested.mkdir()
        self.run_check("from pathlib import Path; assert Path('example.txt').is_file()",
                       cwd=nested)
        self.assertIn("tests: passed", self.cli("verify"))


if __name__ == "__main__":
    unittest.main()
