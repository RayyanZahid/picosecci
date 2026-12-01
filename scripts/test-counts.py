#!/usr/bin/env python3
"""Count the passed, skipped and failed tests in JUnit XML reports, and fail on too few passes or too many skips.

    scripts/test-counts.py --min-passed 412 --max-skipped 3 reports/*.xml

Most test runners write JUnit XML: vitest (--reporter=junit), node --test (--test-reporter=junit),
jest (jest-junit) and pytest (--junitxml). A skipped test doesn't fail a run, so a job that lost its
build output can stay green with fewer tests run. Set --min-passed to the passed count from a run you
trust and --max-skipped to the skips you expect.

Exit codes: 0 when the counts are within the limits, 1 when they are not or a test failed, 2 when a
report is missing or unreadable. On GitHub Actions it also writes passed, skipped and failed to the
step's outputs and a line to the job summary.
"""
import argparse
import os
import sys
import xml.etree.ElementTree as ET


def count(paths):
    passed = skipped = failed = 0
    for path in paths:
        for case in ET.parse(path).getroot().iter("testcase"):
            tags = {child.tag for child in case}
            if tags & {"failure", "error"}:
                failed += 1
            elif "skipped" in tags:
                skipped += 1
            else:
                passed += 1
    return passed, skipped, failed


def append(env, text):
    path = os.environ.get(env)
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--min-passed", type=int, default=1, help="fail when fewer tests passed (default 1)")
    parser.add_argument("--max-skipped", type=int, default=0, help="fail when more tests skipped (default 0)")
    parser.add_argument("reports", nargs="+", help="JUnit XML files")
    args = parser.parse_args(argv)

    try:
        passed, skipped, failed = count(args.reports)
    except (OSError, ET.ParseError) as e:
        print(f"test-counts: cannot read a report: {e}", file=sys.stderr)
        return 2

    line = f"passed {passed}, skipped {skipped}, failed {failed}"
    problems = []
    if failed:
        problems.append(f"{failed} failed")
    if skipped > args.max_skipped:
        problems.append(f"{skipped} skipped, more than the {args.max_skipped} allowed")
    if passed < args.min_passed:
        problems.append(f"{passed} passed, fewer than the {args.min_passed} expected")

    print(f"test-counts: {line}")
    for p in problems:
        print(f"test-counts: {p}", file=sys.stderr)
    append("GITHUB_OUTPUT", f"passed={passed}\nskipped={skipped}\nfailed={failed}\n")
    append("GITHUB_STEP_SUMMARY", f"Tests: {line}{' (' + '; '.join(problems) + ')' if problems else ''}\n")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
