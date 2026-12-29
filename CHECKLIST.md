# The fast CI checklist

Work through this list in order. Each item says why it matters, how to do it, what it saved in the pipeline we measured, and which recipe in this repo does it. The numbers come from one TypeScript monorepo whose server code runs as Cloudflare Workers, measured on self-hosted Linux runners in November 2026. Your numbers will differ, so measure your own with item 1 before and after every change.

## 1. Measure before you change anything

A CI change can look faster on one run and be slower on the next, because runners share machines and caches warm up. Run the old and new versions back to back on the same machine, several times, and compare the medians. Keep a change only when it is at least 10% faster, the same tests pass, and the spread between runs is smaller than the gain.

`scripts/ab.sh` runs two commands this way and refuses to claim a result when the noise is bigger than the difference.

Before you move a workflow to a different machine, time its real steps on that machine. A server with more cores can still be slower per core: on ours, Rust and Python jobs got 1.2 to 6 times faster while a TypeScript build got slower.

## 2. Find the step that dominates

Most of a pipeline's time usually sits in one or two steps. `gh run view <run-id> --json jobs` lists every step's start and end, so you can rank them. In our pipeline the server test suite took 135 of 322 seconds, so that is where the first changes went.

## 3. Stop starting a fresh runtime for every test file

Test runners that give each file its own runtime pay the start-up cost once per file. Our server tests spent 502 of 588 seconds loading code into a fresh copy of workerd, Cloudflare's runtime, and 67 seconds running tests. Moving them to the PicosecCI runtime, which loads code once, took the suite from 635 to 102 seconds. Running every file in one process, with fresh state per file from a setup file, took it to 46 seconds.

Only share a process between files when the tests don't leak state through globals, environment variables or a shared DOM. `examples/vitest-one-process/` shows the setup and the cases where it is unsafe. When many files mock the same modules in different ways, `examples/vitest-fresh-modules/` keeps the shared workers and reloads your modules and mocks for each file, with no test changes. On one 445-file suite it passed every test but wasn't faster, and its README says why.

## 4. Install toolchains once per runner

Downloading a compiler on every run costs a minute or more. On a self-hosted runner, install it into the runner's tool cache once, from an installer whose checksum you check, and reuse it. After the first run this step takes under a second.

Recipe: `actions/rust-toolchain-cached/`.

The same goes for a JavaScript project's dependencies. Even with the package store on the runner, `pnpm install` spent 9 to 11 seconds per job linking a fresh `node_modules`. Keeping the folder itself, keyed to the lockfile and toolchain, took that to under a second. Recipe: `actions/node-modules-cached/`.

## 5. Build native code once per version, and check it every time

A native add-on or binary that only changes when its source version changes should be built once and cached. Key the cache by everything that changes the output, at least the source commit and the compiler version. Record a sha256 when you build it and check it on every use, so the job fails when the cached file has changed. Our native build took 57 to 87 seconds to build the first time on each runner and nothing after that.

Recipe: `actions/verified-build-cache/`.

## 6. Split into parallel jobs behind one gate check

Steps that don't depend on each other can run at the same time on separate runners. We split one job into two, one for checks and browser tests and one for typecheck and server tests, and added a small gate job that passes only when both pass. Branch protection then needs only the gate's name. A pull request run went from 5.4 minutes to 2.2 minutes, set by the longer job.

Check the tests that need build output before you split. A test that skips when `dist/` or a compiled add-on is missing passes in a job that never built it, so the gate stays green with fewer tests run. Search the tests for guards like `existsSync` and `skipIf`, and compare the passed and skipped counts before and after the split. In the test job, download the build output as an artifact and fail the job when an expected file is missing. Then run `scripts/test-counts.py`, which fails the job when more tests skip or fewer pass than before.

Recipe: `examples/parallel-jobs-gate.yml`.

## 7. Use more test workers where memory allows

Test runners often default to a cautious number of workers. Raising one of our suites from two workers to four took it from 30 to 15 seconds. Check the memory peak after each change; three workers took our browser tests over their memory limit, so they stayed at two.

## 8. Guard each step's memory

When a step runs out of memory on a shared runner, the kernel can kill something else on the machine. Run each heavy step under a guard that records its peak memory, stops only that step when it passes a limit, and writes the peak into the job summary. The summary then tells you how much room each step has before you raise its workers.

Recipe: `actions/memguard/`.

## 9. Keep the typecheck incremental

`tsc --incremental` with its build-info files kept between runs skips work for files that didn't change. On one machine it took our typecheck from 37 to 11 seconds. The cache lives on each runner, so every runner's first run is cold; with two runners, expect two slow runs before the gain shows.

Recipe: `actions/tsc-incremental/`.

TypeScript 7's native compiler goes further. On one app it took the typecheck step from 14 to 19 seconds of incremental `tsc` to 5 to 8 seconds. It can disagree with `tsc`, so `actions/typecheck-native/` keeps `tsc` as the reference and compares the two before you rely on it.

## 10. Watch for runners that stop taking jobs

A self-hosted runner can show as online and idle while its listener has stopped polling, and every job then waits. A small timer that reads the GitHub API every minute can spot a job that has waited five minutes while a matching runner sits idle, and log the restart command. It only reads, so it needs a read-only token.

Recipe: `scripts/stall-check/`.

## 11. Keep fork pull requests off self-hosted runners

On a public repo, a pull request from a fork can run its own code in your workflow. On a self-hosted runner that code runs on your machine. Use GitHub-hosted runners for public repos, or require approval for every outside contributor's run and never give those runs secrets.

## 12. Run several runners on one machine as services

One self-hosted runner takes one job at a time, so a single runner makes pull requests wait in line. Register several runners on the machine, each as a systemd service that restarts itself, and put them all in one slice with a shared CPU and memory cap. Run them as a user with no sudo, behind a firewall rule that lets that user reach the internet and nothing on the machine or its private network. We moved three kinds of jobs onto one older server with many cores. A Rust gate with Postgres tests went from about 6 minutes on GitHub-hosted runners to 54 to 62 seconds once each runner was warm, because its build output stays on the runner. A Python suite with a native Rust extension went from 121 seconds to 70 to 104 seconds. Bun and Python test jobs went from 24 to 40 seconds to 13 to 28 seconds. A TypeScript build got slower, from 25 to 27 seconds to 40 to 47, because it runs mostly on one thread and each of the server's cores is slower.

Each runner keeps its own caches, so with N runners expect N cold runs before the warm time shows.

Recipe: `scripts/runner-host/`.

## 13. Give every job its own empty database

A database shared between jobs keeps the last job's rows, and tests that count or requeue rows then fail on the second run. On GitHub-hosted runners a `services:` container gives each job a fresh one. On a self-hosted machine without Docker, start a throwaway Postgres in shared memory on a port that belongs to the runner, and delete it in a job hook before and after every job. It starts in about a second.

Recipe: `scripts/runner-host/pg-throwaway`, or `examples/ci-pg.sh` for a job that must also run on GitHub-hosted runners.

## 14. Keep one switch that sends jobs back to GitHub

Your own runners will be down or busy some day, and editing every workflow then is slow. Read each job's runner list from a repository variable, with your own runners as the default: `runs-on: ${{ fromJSON(vars.CI_RUNNER || '["self-hosted","my-ci"]') }}`. Setting `CI_RUNNER` to `"ubuntu-24.04"`, quotes included, moves the jobs to GitHub, and deleting it brings them back. On GitHub's Free plan, organization variables don't reach private repositories' jobs, so set it on each repository; on a Team plan one organization variable works.

The switch only works when every step runs on both kinds of runner. Start Postgres with `examples/ci-pg.sh`, and put `if: runner.environment == 'self-hosted'` on steps that only make sense on your own runners, such as keeping build output in the tool cache. Flip the switch once to check before you need it.

Recipe: the workflow section of `scripts/runner-host/README.md`.

## 15. Don't repeat a test whose files haven't changed

Most changes touch a few files, and most tests never read them. Record the files each test reads, and skip the test while they are the same as at its last pass. Run it in report-only mode first, where every test still runs and a wrong skip is named, and keep a full run on a schedule. We haven't measured the saving on a real suite yet.

Recipe: `scripts/remember-passes/`.

## 16. Block a release on new failures only

When a suite has old failures, people sort them by hand before every release, and a new one is easy to miss. Compare each candidate with the last release. Give every old failure an owner and an end date, so the list shrinks, and name the tests that must always pass, such as those about privacy or payments.

Recipe: `scripts/new_failures.py`.

## What didn't pay off

We tried these and dropped them, so you can skip them or measure them on your own pipeline first.

Vitest's module cache saved 2 to 4 seconds a suite, too little to keep. The test runner's transpile cache already survived between runs in the runner's home directory, so there was nothing to add. Swapping jsdom for happy-dom broke a test that checks network calls are refused. Sharing one process across the browser tests failed two tests because a mock and some auth state leaked between files, and saved under 3 seconds.
