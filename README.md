# PicosecCI

PicosecCI makes CI fast. It has two parts: a set of open GitHub Actions recipes with a checklist for applying them, and the PicosecCI runtime, a proprietary drop-in runtime for Cloudflare Workers tests. Together they took one TypeScript and Workers monorepo's pull request checks from 15 minutes to 2.2 minutes with the same tests passing.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="charts/ci-time-dark.svg">
  <img alt="Bar chart of pull request CI time: 15.0 minutes with tests in workerd, 5.4 minutes on the PicosecCI runtime, 2.2 minutes with the PicosecCI recipes as well." src="charts/ci-time-light.svg" width="760">
</picture>

| Setup | Pull request CI time |
|---|---|
| Tests in workerd (median, Nov 19) | 15.0 min |
| Tests on the PicosecCI runtime (Nov 20) | 5.4 min |
| With the PicosecCI recipes as well (longest of two parallel jobs, Nov 30) | 2.2 min |

## Which documents to read

Start with the one that matches what you're doing.

| Document | Read it when |
|---|---|
| [CHECKLIST.md](CHECKLIST.md) | You want to speed up any pipeline. It lists each change in the order to make it, why it helps and what it saved. |
| [RUNTIME.md](RUNTIME.md) | Your tests run Cloudflare Workers code and you want them on the PicosecCI runtime. |
| [TECH.md](TECH.md) | You want the full list of what PicosecCI contains and supports, as a checklist to tick off. |
| [AGENTS.md](AGENTS.md) | You're a coding agent, or briefing one, to apply PicosecCI to a codebase. |

## The recipes

The recipes are composite GitHub Actions and plain scripts, with their source in this repo. You can use any one of them on its own.

| Recipe | What it does |
|---|---|
| [`actions/rust-toolchain-cached`](actions/rust-toolchain-cached) | Installs a Rust toolchain once per self-hosted runner from a checksummed installer and reuses it on every later run. |
| [`actions/verified-build-cache`](actions/verified-build-cache) | Builds an artifact once per cache key, records its sha256, and fails the job if the cached file ever changes. |
| [`actions/memguard`](actions/memguard) | Runs one command, records its peak memory in the job summary, and stops only that command when it passes a limit. |
| [`actions/tsc-incremental`](actions/tsc-incremental) | Runs `tsc --noEmit --incremental` with its build-info files kept on the runner between runs. |
| [`actions/runtime`](actions/runtime) | Installs the PicosecCI runtime for a job. Needs an access token. |
| [`scripts/remember-passes`](scripts/remember-passes) | Skips a test that already passed on exactly the files it reads, with a report-only mode to prove it first. |
| [`scripts/new_failures.py`](scripts/new_failures.py) | Compares a candidate's test results with the last release and blocks only on what got worse. |
| [`scripts/stall-check`](scripts/stall-check) | Reads the GitHub API every minute and logs when a job waits on a self-hosted runner that sits idle. |
| [`scripts/runner-host`](scripts/runner-host) | Installs several runners on one Linux machine as capped, sandboxed systemd services, with a throwaway Postgres for each job. |
| [`scripts/ab.sh`](scripts/ab.sh) | Runs two versions back to back on one machine and reports the median change, or says the noise is too large to tell. |
| [`examples/`](examples) | Complete workflows: a cached native build, parallel jobs behind one gate check, and vitest running every file in one process. |

Pin every action to a full commit sha, as you would any third-party action. Each action's folder lists its inputs, outputs and limits.

This job installs Rust once per runner, builds a native library once per source version and compiler, and runs the tests under a memory limit:

```yaml
jobs:
  test:
    runs-on: [self-hosted, linux, x64]
    steps:
      - uses: actions/checkout@08c6903cd8c0fde910a37f88322edcfb5dd907a8 # v5.0.0
      - uses: RayyanZahid/picosecci/actions/rust-toolchain-cached@<commit-sha>
        id: rust
        with:
          toolchain: "1.99.0"
      - uses: RayyanZahid/picosecci/actions/verified-build-cache@<commit-sha>
        with:
          name: my-addon
          key: ${{ hashFiles('native/Cargo.lock', 'native/src/**') }} ${{ steps.rust.outputs.rustc-version }}
          working-directory: native
          build: cargo build --release --locked
          outputs: target/release/libmy_addon.so
      - uses: RayyanZahid/picosecci/actions/memguard@<commit-sha>
        with:
          label: tests
          limit-mb: 1500
          run: npm test
```

## How we sped up our own pipeline

We built PicosecCI while speeding up our own monorepo: TypeScript services that run as Cloudflare Workers, with several hundred server tests, a browser app and a few smaller test suites. In November 2026 a pull request waited 15 minutes for CI. Eleven days later it waited 2.2 minutes, and every test that passed before still passed.

We followed the same rules for every change. We timed old and new versions back to back on the same runner. We kept a change only when it was at least 10% faster with identical test counts, and we made one change per commit so any of them could be undone alone. We also kept the original workerd run on every push to the main branch and every night, so a difference between the two runtimes would show within a day. None appeared.

These are the changes in the order we made them, with what each one saved.

| # | Change | Before | After |
|---|---|---|---|
| 1 | Timed every step of recent runs and ranked them. The server test suite took most of the run. | | |
| 2 | Stopped the server tests from loading an authentication library they never used | 635 s | 394 s |
| 3 | Ran the server tests on the PicosecCI runtime for pull requests | 635 s | 102 s |
| 4 | Ran the typecheck at the same time as the tests in a sibling repo | 228 s | 189 s |
| 5 | Ran every server test file in one process, with fresh state for each file | 135 s | 46 s |
| 6 | Installed the compiler once per runner and built native code once per version, checked by sha256 | about 60 s a run | 0 s after the first run |
| 7 | Split one long job into two parallel jobs behind one gate check | 5.4 min | 2.2 min |
| 8 | Gave a smaller test suite four workers instead of two, under a memory limit | 30 s | 15 s |
| 9 | Kept the typecheck incremental on each runner | 37 s | 11 s |

Two more changes made the pipeline safer without making it faster. Every heavy step runs under a memory guard that writes its peak to the job summary, so we know how much room each step has. A small timer watches for self-hosted runners that stop taking jobs.

We also tuned the PicosecCI runtime itself with the same measure-first method, in three passes over two days. On our load test it now answers up to 2.7 times as many requests a second as when we started, with every answer checked against a reference.

Some ideas didn't pay off, and [CHECKLIST.md](CHECKLIST.md) lists them with the reasons.

### The step that mattered most

The server test suite started a fresh copy of workerd, Cloudflare's runtime, for every test file, and spent 502 of 588 seconds loading code. Moving the suite to the PicosecCI runtime, then running every file in one process, took it from 635 to 46 seconds.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="charts/server-suite-dark.svg">
  <img alt="Bar chart of the server test suite: 635 seconds in workerd with a fresh runtime per file, 102 seconds on the PicosecCI runtime with a process per file, 46 seconds on the PicosecCI runtime in one process." src="charts/server-suite-light.svg" width="760">
</picture>

| Setup | Server test suite |
|---|---|
| workerd, a fresh runtime per file | 635 s |
| PicosecCI runtime, a process per file | 102 s |
| PicosecCI runtime, one process | 46 s |

## Get access to the runtime

The PicosecCI runtime is proprietary and available by request. Open an issue in this repository titled "Runtime access" with your organisation's name and what your Workers tests use. Once approved, you receive a read-only access token, a version and its sha256 to pin. [RUNTIME.md](RUNTIME.md) walks through the setup.

## Run the recipes yourself

The recipes need nothing beyond Node 20 or later, Python 3 and, for the Rust example, a Rust toolchain.

```sh
git clone https://github.com/RayyanZahid/picosecci
cd picosecci
python3 -I scripts/stall-check/test_stall_check.py      # the stall check's tests
bash scripts/ab.sh --help                                 # the A/B method
node charts/build.mjs                                     # rebuild the charts from charts/data.json
```

The workflow in `.github/workflows/selftest.yml` runs every open recipe against small fixtures in `examples/fixtures/` on GitHub-hosted runners, so you can read a working use of each one.

## Use it safely

Most of these recipes pay off on self-hosted runners, because that is where a tool cache survives between runs. Don't run a public repo's workflows on self-hosted runners, because a pull request from a fork can run its own code there. This repo's own CI uses GitHub-hosted runners for that reason. Keep the runtime access token in a repository secret, and never expose it to workflows that run for pull requests from forks.

## License

The recipes, scripts, examples and documents in this repository are licensed under the Apache License, Version 2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE). The PicosecCI runtime isn't in this repository and isn't covered by that licence; its use is governed by the terms you accept when you receive access.
