# remember-passes

Runs a list of tests and skips each one that already passed on exactly the files it reads. You don't list the files. Each test runs under `strace`, and the script records every file below `--root` that the test or its child processes looked at, including names that were looked for and not found.

```bash
python3 -I scripts/remember-passes/remember_passes.py \
  --store ~/.cache/remember-passes --root . \
  --salt "$(node --version) $(sha256sum package-lock.json)" \
  --always 'privacy*' --jobs 4 --tests tests.txt --json results.json \
  -- node {test}
```

`tests.txt` has one test on each line, and `{test}` in the command becomes that line. It needs Linux, Python 3 and `strace`.

## Start with report-only

Add `--report-only` first. Every test still runs, and the script says which ones it would have skipped. When a test it would have skipped fails, it prints `WRONG SKIP` with the test's name and exits 1. A test that hits `--timeout` gets the result `timeout`, which also exits 1 but is not called a wrong skip. Turn skipping on after enough report-only runs without one, and keep a full run on a schedule.

## When does a test run again?

It runs when any file it read has other content, when a file it looked for appears, when a folder it listed has other names, or when the command, `--salt` or a variable named with `--env` changes. It also runs when its last pass is older than `--max-age-hours` (24 by default). A failure is never remembered. The last 8 passes of each test are kept, so going back to an earlier state is a skip too.

Some passes are not recorded, and the output says why. This happens when the test used the network or looked up a name, changed or removed a file that was there before, or when a file it read changed during the run.

## Browser tests

A browser contacts its maker's servers by itself, so its tests count as using the network. Start Chrome with `--host-resolver-rules="MAP * ~NOTFOUND, EXCLUDE localhost"`, which also proves that the page needs nothing from outside. Chrome still opens a socket to 2001:4860:4860::8888 to see whether IPv6 works, without sending anything, so pass `--ignore-address 2001:4860:4860::8888`. Ignore an address only when its answer can't change a test's result.

## Limits

- Files outside `--root` are not tracked. Put tool versions, the operating system and anything else the tests use there into `--salt`.
- Environment variables count only when you name them with `--env`.
- The clock, random numbers and services on the same machine are not tracked. Give such tests to `--always`.
- A test that behaves differently when its own old output is still there can be skipped wrongly. Start each run from a clean checkout.
- Tracing makes a test slower, most of all one that starts a browser. Measure your own suite with `scripts/ab.sh`, since the gain depends on how many tests are skipped.
- Anyone who can write to `--store` can make a test look passed. Never share the store with jobs that run code from forks.

The tests are in `test_remember_passes.py`: `python3 -I scripts/remember-passes/test_remember_passes.py`.
