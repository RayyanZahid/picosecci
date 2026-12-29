# scripts

Plain scripts that need nothing beyond bash, coreutils, awk and Python 3. Copy the one you need.

`memguard.sh` runs one command under a memory limit, records its peak, and stops only that command if it goes over. The [memguard action](../actions/memguard/) wraps it, and its README explains how it measures.

`ab.sh` times two commands against each other on one machine. It runs them for a number of rounds and alternates which one goes first. It prints each side's median and the change in percent, and it refuses to name a winner when the difference is inside the spread between rounds.

```bash
scripts/ab.sh -n 7 'npm test' 'npm test -- --pool=threads'
scripts/ab.sh -n 5 --dir-a ../old-checkout --dir-b . 'npm run build' 'npm run build'
```

It exits 0 for a clear result, 3 when there is no clear difference, and 1 when a command fails. The spread is the larger of the two sides' ranges (slowest round minus fastest). That test is strict on purpose, and more rounds or a quieter machine narrow it. Run it on the machine whose speed you care about, with nothing else heavy running.

`cpu-quota.sh` prints how many CPUs the current process may use. It takes the smallest cgroup v2 CPU quota from the process's own cgroup up to the root, or `nproc` when that is smaller. `--minus N` takes N off and never goes below 1. Use it to set a test runner's or build tool's worker count on a runner in a capped slice. Those tools count the CPUs they can see, which there is the whole machine.

```bash
npx vitest run --maxWorkers="$(scripts/cpu-quota.sh --minus 4)"
npx jest --maxWorkers="$(scripts/cpu-quota.sh)"
```

`test-counts.py` reads JUnit XML reports, which vitest, jest, node's test runner and pytest can all write, and prints the passed, skipped and failed counts. It exits 1 when fewer tests passed than `--min-passed`, more skipped than `--max-skipped`, or any failed, so a job that quietly runs fewer tests fails. [`examples/parallel-jobs-gate.yml`](../examples/parallel-jobs-gate.yml) uses it after a split.

```bash
scripts/test-counts.py --min-passed 412 --max-skipped 3 reports/*.xml
```

`new_failures.py` compares a candidate's test results with the last release and exits 1 only for what got worse. An old failure needs an owner and an end date in the known file. A test named with `--always` must pass, and a test that ran before must run again unless `--removed` names it. A result can also be `timeout`, which blocks with its own reason. `rested` is for a test the runner left out because nothing it depends on changed since it passed. It needs a pass or a rest in the baseline, and a test named with `--always` may not rest. For the first runs, `--warn-untaken` only warns about old failures that nobody has taken yet.

```bash
scripts/new_failures.py --baseline released.json --candidate now.json --known known.json --always 'privacy*'
```

`remember-passes/` skips tests that already passed on the files they read. See [its README](remember-passes/README.md).

`stall-check/` watches self-hosted runners for jobs that wait while a runner sits idle. See [its README](stall-check/README.md).
