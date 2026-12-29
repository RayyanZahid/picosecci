# Applying PicosecCI to a codebase: a guide for coding agents

This file is for an AI coding agent asked to make a repository's CI faster with PicosecCI, and for the person briefing one. It tells you what to read, how to decide which changes apply, the order to make them in, how to prove each one, and what to report. Read [CHECKLIST.md](CHECKLIST.md) for why each change works and [TECH.md](TECH.md) for what each recipe and the runtime support.

## Before you run or change anything

Work through this list before your first command that builds, tests or edits a workflow. Write down each answer, because your report needs them. If any line fails, stop and ask the person.

- [ ] You have the person's OK to change CI in this repository, and you know which branch to work on. Never push to the default branch directly.
- [ ] You know whether the repository is public or private. A public repository's workflows run only on GitHub-hosted runners.
- [ ] You know which runners the jobs use: GitHub-hosted or self-hosted, operating system and architecture. The open recipes need Linux, and the runtime needs Linux x64.
- [ ] On a self-hosted runner, the tool cache directory is writable and has at least 5 GB free, and the machine has the memory the heavy steps need. Other jobs may share the machine, so check its load before you measure.
- [ ] On GitHub-hosted runners, you know how many Actions minutes the account has left this month. Measuring runs costs minutes.
- [ ] You have a baseline: the step times and test counts of at least three recent successful runs of the workflow you'll change, from `gh run view <run-id> --json jobs`.
- [ ] You know the check names branch protection requires, so a renamed or split job doesn't block every pull request.
- [ ] You know the memory limits the repository already sets on its steps, and you'll keep them.
- [ ] Every action you'll add is pinned to a full commit sha, and every tool version (Rust, Node, the runtime) is pinned.
- [ ] For the runtime, the access token exists as the repository secret `PICOSEC_RELEASE_TOKEN`, and a version and its sha256 are pinned in `picosec-runtime.pin`. Check that the secret exists by its name only; never print or read its value.
- [ ] For the runtime, every Workers feature your tests use is on the supported list in [TECH.md](TECH.md), and the workerd path stays for pushes to the default branch and a nightly run.
- [ ] You'll make one change per commit on a branch, so any change can be reverted alone.
- [ ] Heavy builds and test suites will run in CI or on a build machine, never on a developer's laptop unless the person asks.

## Rules that apply to every change

Follow these on every change, whatever the repository.

1. Measure before and after. Use `scripts/ab.sh`, or two CI runs on the same runner, and keep a change only when it is at least 10% faster and the same tests pass with the same counts.
2. Make one change per commit, so each can be measured and reverted on its own.
3. Never lower a test's coverage to gain speed. Skipping, deleting or loosening tests is out of scope. The one exception is `scripts/remember-passes`, after its report-only runs named no wrong skip and the person agreed.
4. Pin every action to a full commit sha with the version in a comment.
5. Keep secrets in repository secrets. Never write a key, token or deploy key into a file, a log or a commit message.
6. Don't run a public repository's workflows on self-hosted runners, and don't expose secrets to workflows that run for fork pull requests.
7. Keep any memory limits the repository already sets on its steps. If a change needs more memory, report it and let a person raise the limit.
8. Run heavy builds and test suites in CI or on a build machine, never on a developer's laptop unless the person asks.

## Step 1: map the pipeline

Read every file under `.github/workflows/` and list each job and step. Then read the timings of the last few successful runs:

```sh
gh run list --limit 10 --json databaseId,conclusion,createdAt,updatedAt
gh run view <run-id> --json jobs
```

Rank the steps by time. Note which runners the jobs use, whether they are self-hosted, which steps depend on each other, and how many test files each suite has.

## Step 2: decide which changes apply

Match what you found against these signals. Each row points to the checklist item that covers it.

| Signal in the repository | What to apply | Checklist item |
|---|---|---|
| `@cloudflare/vitest-pool-workers` in a package.json, or Workers tests that start workerd per file | The PicosecCI runtime, if the team has an access token | 3, and RUNTIME.md |
| A test suite whose runner starts a fresh process or environment per file | Run files in one process with per-file setup, where state can't leak | 3 |
| A compiler or toolchain downloaded on every run | `actions/rust-toolchain-cached`, or the same pattern for another toolchain | 4 |
| Native code, a binary or a generated artifact rebuilt on every run | `actions/verified-build-cache` | 5 |
| One long job whose steps don't depend on each other | Parallel jobs behind one gate | 6 |
| Test runners at their default worker count with memory to spare | More workers, under `actions/memguard` | 7, 8 |
| No memory limits on heavy steps of a shared self-hosted runner | `actions/memguard` | 8 |
| A full `tsc` typecheck on every run | `actions/tsc-incremental` | 9 |
| Self-hosted runners with no alarm when they stop taking jobs | `scripts/stall-check` | 10 |
| One self-hosted runner, so jobs wait in line | `scripts/runner-host` | 12 |
| Jobs that share one database, or a `services:` container on a machine without Docker | `scripts/runner-host/pg-throwaway`, or `examples/ci-pg.sh` for jobs that also run on GitHub-hosted runners | 13 |
| Many tests whose files a typical change doesn't touch | `scripts/remember-passes`, in report-only mode first | 15 |
| A suite with old failures that someone sorts by hand before a release | `scripts/new_failures.py` | 16 |
| Self-hosted jobs with no quick way back to GitHub-hosted runners | A `CI_RUNNER` repository variable in `runs-on` | 14 |

Start with the step that takes the most time. A change to a step that takes 5% of the run can't save more than 5%.

## Step 3: apply the PicosecCI runtime, when it fits

Check first that the team has runtime access: the repository secret `PICOSEC_RELEASE_TOKEN` and a `picosec-runtime.pin` file. If they don't, stop and tell the person to request access as the README describes. Don't look for a way around the token.

With access, follow [RUNTIME.md](RUNTIME.md) exactly. Add the runtime action, switch the vitest config to the preset when `PICOSEC_RUNTIME` is set, and run the tests behind `$PICOSEC_RUN`. Keep the workerd path for pushes to main and a nightly run. Compare the test counts between the runtime run and the workerd run; they must match. If a test fails only on the runtime, check TECH.md for a feature the runtime doesn't support, keep that suite on workerd, and report the failing test and its error.

## Step 4: apply the recipes

Work down your list from step 2, one change per commit. For each change, read the recipe's README for its inputs and limits, copy the matching example from `examples/` where there is one, and fit it to the repository's paths and names. For parallel jobs, keep a single gate job named like the check the repository already requires, so branch protection keeps working.

## Step 5: prove each change

After each change, compare a CI run of the new commit against a recent run of the old one on the same kind of runner. The first run after adding a cache is cold, so judge a caching change on its second run on the same runner. Record the step times, the test counts and any memory peaks from the memory guard's summary.

## What to report

Report to the person in plain sentences:

- each change, with the step it changed and its time before and after
- the total CI time before and after, from real runs
- the test counts before and after, which must match
- memory peaks near their limits
- anything you tried and dropped, and why
- anything that needs the person: runtime access, a new secret, a branch protection change or a raised memory limit
