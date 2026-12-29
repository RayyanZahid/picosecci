#!/usr/bin/env python3
"""Tests for remember_passes.py: python3 -I scripts/remember-passes/test_remember_passes.py. Needs strace."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "remember_passes.py")


class Remember(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root, self.store = os.path.join(self.tmp.name, "root"), os.path.join(self.tmp.name, "store")
        os.mkdir(self.root)

    def write(self, name, text):
        path = os.path.join(self.root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def go(self, *tests, extra=(), salt="s", env=None):
        out = os.path.join(self.tmp.name, "out.json")
        r = subprocess.run(
            [sys.executable, "-I", SCRIPT, "--store", self.store, "--root", self.root, "--salt", salt,
             "--tests", "-", "--json", out, *extra, "--", "sh", "{test}"],
            input="\n".join(tests), capture_output=True, text=True, env={**os.environ, **(env or {})}, timeout=60)
        self.assertIn(r.returncode, (0, 1), r.stderr)
        with open(out, encoding="utf-8") as f:
            self.last = json.load(f)
        self.text = r.stdout
        return {k: v["result"] for k, v in self.last.items()}, r.returncode

    def twice(self, test="a.sh"):
        self.assertEqual(self.go(test), ({test: "passed"}, 0), self.text if hasattr(self, "text") else "")
        self.assertEqual(self.go(test), ({test: "remembered"}, 0), self.text)

    def test_a_pass_is_remembered_until_a_file_it_read_changes(self):
        self.write("a.sh", "cat data/x.txt")
        self.write("data/x.txt", "1")
        self.write("data/other.txt", "1")
        self.twice()
        self.write("data/other.txt", "2")
        self.assertEqual(self.go("a.sh")[0], {"a.sh": "remembered"})
        self.write("data/x.txt", "2")
        self.assertEqual(self.go("a.sh")[0], {"a.sh": "passed"})
        self.write("data/x.txt", "1")  # back to what already passed
        self.assertEqual(self.go("a.sh")[0], {"a.sh": "remembered"})

    def test_the_test_file_itself_counts(self):
        self.write("a.sh", "true")
        self.twice()
        self.write("a.sh", "false")
        self.assertEqual(self.go("a.sh"), ({"a.sh": "failed"}, 1))

    def test_a_failure_is_never_remembered(self):
        self.write("a.sh", "exit 3")
        for _ in range(2):
            self.assertEqual(self.go("a.sh"), ({"a.sh": "failed"}, 1))

    def test_a_file_that_was_missing_and_appears(self):
        self.write("a.sh", "test ! -e off.txt")
        self.twice()
        self.write("off.txt", "")
        self.assertEqual(self.go("a.sh"), ({"a.sh": "failed"}, 1))

    def test_a_new_file_in_a_listed_folder(self):
        self.write("a.sh", 'test "$(ls d | wc -l)" = 1')
        self.write("d/one", "")
        self.twice()
        self.write("d/two", "")
        self.assertEqual(self.go("a.sh"), ({"a.sh": "failed"}, 1))

    def test_a_child_in_another_folder(self):
        self.write("a.sh", "cd deep/er && (cat ../x.txt)")
        self.write("deep/er/keep", "")
        self.write("deep/x.txt", "1")
        self.twice()
        self.write("deep/x.txt", "2")
        self.assertEqual(self.go("a.sh")[0], {"a.sh": "passed"})

    def test_a_background_child_counts_and_does_not_hold_the_run(self):
        self.write("a.sh", "(cat x.txt >/dev/null; sleep 50) & sleep 0.5")
        self.write("x.txt", "1")
        began = time.monotonic()
        self.twice()
        self.assertLess(time.monotonic() - began, 20)
        self.write("x.txt", "2")
        self.assertEqual(self.go("a.sh")[0], {"a.sh": "passed"})

    def test_a_link_and_its_target(self):
        self.write("a.sh", "cat link")
        self.write("one", "1")
        self.write("two", "1")
        os.symlink("one", os.path.join(self.root, "link"))
        self.twice()
        self.write("one", "9")
        self.assertEqual(self.go("a.sh")[0], {"a.sh": "passed"})
        os.remove(os.path.join(self.root, "link"))
        os.symlink("two", os.path.join(self.root, "link"))
        self.assertEqual(self.go("a.sh")[0], {"a.sh": "passed"})

    def test_names_with_odd_characters(self):
        for name in ("sp ace.txt", "umläut.txt", "a>b.txt", 'q"uote.txt'):
            with self.subTest(name):
                self.write("a.sh", "cat '" + name + "'")
                self.write(name, "1")
                self.twice()
                self.write(name, "2")
                self.assertEqual(self.go("a.sh")[0], {"a.sh": "passed"})

    def test_its_own_output_does_not_count(self):
        self.write("a.sh", "echo $$ > out.txt; cat out.txt")
        self.twice()

    def test_a_file_changed_during_the_run_is_not_trusted(self):
        self.write("a.sh", "cat x.txt; touch -c -d 2020-01-01 x.txt")
        self.write("x.txt", "1")
        self.go("a.sh")
        self.assertIn("changed during the run", self.last["a.sh"]["not_remembered"])

    def test_a_child_that_inherits_its_folder(self):
        # access and execve carry no folder, so it has to come from the parent process
        self.write("a.py", "import os\nos.chdir('deep')\nif os.fork() == 0:\n    os._exit(os.access('x', os.F_OK))\n"
                           "assert os.wait()[1] == 0\n")
        self.write("a.sh", "python3 -I a.py")
        self.write("deep/keep", "")
        self.twice()
        self.write("deep/x", "")
        self.assertEqual(self.go("a.sh"), ({"a.sh": "failed"}, 1))

    def test_an_input_that_is_overwritten_or_removed(self):
        for end in ("echo 2 > x.txt", "rm x.txt", "mv x.txt y.txt", "echo 2 > n; mv n x.txt"):
            with self.subTest(end):
                self.write("a.sh", f"cat x.txt; {end}")
                self.write("x.txt", "1")
                self.assertEqual(self.go("a.sh")[0], {"a.sh": "passed"})
                self.assertIn("which was there before", self.last["a.sh"].get("not_remembered", ""))

    def test_output_in_a_listed_folder_does_not_hide_new_names(self):
        self.write("a.sh", "ls d; echo $$ > d/out")
        self.write("d/one", "")
        self.twice()
        self.write("d/two", "")
        self.assertEqual(self.go("a.sh")[0], {"a.sh": "passed"})

    def test_a_linked_source_counts(self):
        self.write("a.sh", "rm -f y; ln x.txt y")
        self.write("x.txt", "1")
        self.go("a.sh")
        self.assertIn("not_remembered", self.last["a.sh"])  # the link changes x.txt's own change time

    def test_the_network_is_not_remembered_and_this_machine_is(self):
        code = "import socket\ns=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)\ns.connect(('%s',9))\n"
        self.write("far.py", code % "192.0.2.1")
        self.write("near.py", code % "127.0.0.1")
        self.write("far.sh", "python3 -I far.py")
        self.write("near.sh", "python3 -I near.py")
        self.go("far.sh", "near.sh")
        self.assertIn("network", self.last["far.sh"].get("not_remembered", ""))
        self.go("far.sh", extra=("--ignore-address", "192.0.2.*"))
        self.assertNotIn("not_remembered", self.last["far.sh"])
        self.write("dns.py", "import socket\ns=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)\ns.connect(('127.0.0.53',53))\n")
        self.write("dns.sh", "python3 -I dns.py")
        self.go("dns.sh")
        self.assertIn("name lookup", self.last["dns.sh"].get("not_remembered", ""))
        self.assertEqual(self.go("far.sh", "near.sh")[0], {"far.sh": "passed", "near.sh": "remembered"})

    def test_salt_variables_always_and_age(self):
        self.write("a.sh", "true")
        self.twice()
        self.assertEqual(self.go("a.sh", salt="t")[0], {"a.sh": "passed"})
        self.assertEqual(self.go("a.sh", extra=("--always", "a.*"))[0], {"a.sh": "passed"})
        self.assertEqual(self.go("a.sh", extra=("--max-age-hours", "0"))[0], {"a.sh": "passed"})
        self.go("a.sh", extra=("--env", "MODE"), env={"MODE": "1"})
        self.assertEqual(self.go("a.sh", extra=("--env", "MODE"), env={"MODE": "1"})[0], {"a.sh": "remembered"})
        self.assertEqual(self.go("a.sh", extra=("--env", "MODE"), env={"MODE": "2"})[0], {"a.sh": "passed"})

    def test_report_only_runs_everything_and_names_a_wrong_skip(self):
        hidden = os.path.join(self.tmp.name, "outside")  # outside the root, so no record can know it
        self.write("a.sh", f"test ! -e {hidden}")
        self.twice()
        self.assertEqual(self.go("a.sh", extra=("--report-only",)), ({"a.sh": "passed"}, 0))
        self.assertTrue(self.last["a.sh"]["would_skip"])
        open(hidden, "w").close()
        self.assertEqual(self.go("a.sh", extra=("--report-only",))[1], 1)
        self.assertIn("WRONG SKIP a.sh", self.text)

    def test_a_damaged_record_means_the_test_runs(self):
        self.write("a.sh", "true")
        self.twice()
        for f in os.listdir(self.store):
            with open(os.path.join(self.store, f), "w") as h:
                h.write('{"format": 1')
        self.assertEqual(self.go("a.sh")[0], {"a.sh": "passed"})

    def test_a_timeout_fails(self):
        self.write("a.sh", "sleep 30")
        self.assertEqual(self.go("a.sh", extra=("--timeout", "1")), ({"a.sh": "timeout"}, 1))


if __name__ == "__main__":
    unittest.main(verbosity=1)
