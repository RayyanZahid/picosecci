#!/usr/bin/env python3
"""Compare a candidate's test results with the last release, and block only on what got worse.

    new_failures.py --baseline released.json --candidate now.json --known known.json --always 'privacy*'

Results are JSON, {"test name": "passed" | "failed" | "skipped"}, or objects with a "result" field as
remember_passes.py writes them. "remembered" counts as passed. The known file lists old failures:

    {"menu.cjs": {"owner": "sam", "until": "2027-01-15", "why": "expects the old wording"}}

A candidate is blocked by a failure that the baseline did not have, by an old failure with no owner or
past its date, by any failure that matches --always, and by a test that ran before and is missing or
skipped now, unless --removed names it. Exit codes: 0 go, 1 blocked, 2 unreadable input.
"""
import argparse
import datetime
import fnmatch
import json
import sys

PASSED = {"passed", "remembered"}
STATES = PASSED | {"failed", "skipped"}


def read_results(path):
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    if not isinstance(raw, dict) or not raw:
        raise ValueError(f"{path} holds no results")
    out = {}
    for name, v in raw.items():
        state = v.get("result") if isinstance(v, dict) else v
        if state not in STATES:
            raise ValueError(f"{path}: {name} has the unknown result {state!r}")
        out[name] = state
    return out


def excuse(entry, today):
    """Why a known entry doesn't hold, or None when it does."""
    if not isinstance(entry, dict) or not str(entry.get("owner", "")).strip():
        return "it has no owner"
    try:
        until = datetime.date.fromisoformat(str(entry.get("until")))
    except ValueError:
        return "it has no end date"
    return f"its end date {until} has passed" if today > until else None


def compare(baseline, candidate, known, always, removed, today):
    match = lambda name, globs: any(fnmatch.fnmatch(name, g) for g in globs)
    blocked, tolerated, fixed = [], [], []
    for name in sorted(set(baseline) | set(candidate)):
        before, now = baseline.get(name), candidate.get(name)
        if now in PASSED:
            if before == "failed":
                fixed.append(name)
        elif now == "failed":
            if match(name, always):
                blocked.append((name, "it must always pass"))
            elif before != "failed":
                blocked.append((name, "new failure"))
            elif name not in known:
                blocked.append((name, "old failure that nobody has taken"))
            elif why := excuse(known[name], today):
                blocked.append((name, "old failure, but " + why))
            else:
                tolerated.append(name)
        elif not match(name, removed) and (before not in (None, "skipped") or match(name, always)):
            blocked.append((name, "it did not run"))
    for g in always:
        if not any(fnmatch.fnmatch(n, g) for n in candidate):
            blocked.append((g, "no test with this name ran"))
    return blocked, tolerated, fixed


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--known", help="JSON file of old failures with owner and end date")
    parser.add_argument("--always", action="append", default=[], help="glob of tests that must pass; repeatable")
    parser.add_argument("--removed", action="append", default=[], help="glob of tests taken out on purpose; repeatable")
    args = parser.parse_args(argv)
    try:
        baseline, candidate = read_results(args.baseline), read_results(args.candidate)
        known = {}
        if args.known:
            with open(args.known, encoding="utf-8") as f:
                known = json.load(f)
            if not isinstance(known, dict):
                raise ValueError(f"{args.known} is not an object")
    except (OSError, ValueError) as e:
        print(f"new-failures: {e}", file=sys.stderr)
        return 2
    today = datetime.datetime.now(datetime.timezone.utc).date()
    blocked, tolerated, fixed = compare(baseline, candidate, known, args.always, args.removed, today)
    for name, why in blocked:
        print(f"BLOCKED {name}: {why}")
    for name in tolerated:
        print(f"old {name}: {known[name]['owner']} until {known[name]['until']}")
    for name in fixed:
        print(f"fixed {name}")
    print(f"new-failures: {len(blocked)} block, {len(tolerated)} old, {len(fixed)} fixed")
    return 1 if blocked else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
