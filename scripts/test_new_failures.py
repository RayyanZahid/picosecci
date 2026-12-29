#!/usr/bin/env python3
"""Tests for new_failures.py: python3 -I scripts/test_new_failures.py"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "new_failures.py")
OWNED = {"owner": "sam", "until": "2999-01-01"}


class NewFailures(unittest.TestCase):
    def go(self, before, now, known=None, *extra):
        with tempfile.TemporaryDirectory() as d:
            args = []
            for name, data in (("baseline", before), ("candidate", now), ("known", known or {})):
                p = os.path.join(d, name)
                with open(p, "w", encoding="utf-8") as f:
                    f.write(data if isinstance(data, str) else json.dumps(data))
                args += [f"--{name}", p]
            r = subprocess.run([sys.executable, "-I", SCRIPT, *args, *extra], capture_output=True, text=True)
            self.out = r.stdout + r.stderr
            return r.returncode

    def test_a_new_failure_blocks(self):
        self.assertEqual(self.go({"a": "passed"}, {"a": "failed"}), 1)
        self.assertEqual(self.go({"a": "passed"}, {"a": "passed", "b": "failed"}), 1)

    def test_an_old_failure_needs_an_owner_and_a_date(self):
        red = {"a": "failed"}
        self.assertEqual(self.go(red, red, {"a": OWNED}), 0, self.out if hasattr(self, "out") else "")
        self.assertEqual(self.go(red, red), 1)
        self.assertEqual(self.go(red, red, {"a": {"owner": "", "until": "2999-01-01"}}), 1)
        self.assertEqual(self.go(red, red, {"a": {"owner": "sam"}}), 1)
        self.assertEqual(self.go(red, red, {"a": {"owner": "sam", "until": "2020-01-01"}}), 1)

    def test_a_known_entry_does_not_excuse_a_new_failure(self):
        self.assertEqual(self.go({"a": "passed"}, {"a": "failed"}, {"a": OWNED}), 1)

    def test_always_blocks_old_failures_and_tests_that_did_not_run(self):
        red = {"privacy-1": "failed"}
        self.assertEqual(self.go(red, red, {"privacy-1": OWNED}, "--always", "privacy*"), 1)
        self.assertEqual(self.go({"a": "passed"}, {"a": "passed"}, None, "--always", "privacy*"), 1)
        self.assertEqual(self.go({"p": "skipped"}, {"p": "skipped"}, None, "--always", "p"), 1)

    def test_a_missing_or_skipped_test_blocks_unless_removed(self):
        before = {"a": "passed", "b": "failed"}
        self.assertEqual(self.go(before, {"a": "passed"}), 1)
        self.assertEqual(self.go(before, {"a": "skipped", "b": "passed"}), 1)
        self.assertEqual(self.go(before, {"a": "passed"}, None, "--removed", "b"), 0)

    def test_fixed_and_remembered(self):
        self.assertEqual(self.go({"a": "failed"}, {"a": {"result": "remembered"}}), 0)
        self.assertIn("fixed a", self.out)

    def test_running_out_of_time_has_its_own_reason(self):
        self.assertEqual(self.go({"a": "passed"}, {"a": "timeout"}), 1)
        self.assertIn("BLOCKED a: it ran out of time", self.out)
        self.assertEqual(self.go({"a": "timeout"}, {"a": "timeout"}, {"a": OWNED}), 0)
        self.assertEqual(self.go({"a": "timeout"}, {"a": "failed"}, {"a": OWNED}), 1)
        self.assertIn("new failure", self.out)

    def test_untaken_old_failures_can_warn(self):
        red = {"a": "failed", "p": "passed"}
        self.assertEqual(self.go(red, red, None, "--warn-untaken"), 0)
        self.assertIn("WARNING a", self.out)
        self.assertEqual(self.go(red, {"a": "failed", "p": "failed"}, None, "--warn-untaken"), 1)
        self.assertEqual(self.go(red, red, None, "--warn-untaken", "--always", "a"), 1)
        self.assertEqual(self.go(red, red, {"a": {"owner": "sam", "until": "2020-01-01"}}, "--warn-untaken"), 1)

    def test_rested_needs_an_earlier_pass_and_never_covers_always(self):
        rest = {"a": "rested"}
        self.assertEqual(self.go({"a": "passed"}, rest), 0)
        self.assertIn("1 rested", self.out)
        self.assertEqual(self.go(rest, rest), 0)
        for before in ({"a": "failed"}, {"a": "timeout"}, {"a": "skipped"}, {"b": "passed"}):
            self.assertEqual(self.go(before, {**rest, "b": "passed"}, {"a": OWNED}), 1)
        self.assertEqual(self.go({"a": "passed"}, rest, None, "--always", "a"), 1)
        self.assertEqual(self.go(rest, {"a": "failed"}, {"a": OWNED}, "--warn-untaken"), 1)
        self.assertIn("new failure", self.out)

    def test_unreadable_input_is_not_a_go(self):
        self.assertEqual(self.go({"a": "passed"}, "{"), 2)
        self.assertEqual(self.go({"a": "passed"}, {}), 2)
        self.assertEqual(self.go({"a": "passed"}, {"a": "maybe"}), 2)


if __name__ == "__main__":
    unittest.main(verbosity=1)
