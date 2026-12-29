# What PicosecCI contains

This is the complete list of what PicosecCI ships and supports. Use it as a checklist when you adopt PicosecCI: tick each line that applies to your pipeline, and the unticked lines are what's left to do.

## Open recipes in this repository

Each recipe has its source here and runs on any Linux runner.

- [ ] Toolchain install once per runner, in `actions/rust-toolchain-cached`. A composite action that installs a pinned Rust toolchain into the runner's tool cache from an installer whose sha256 it checks, then exports the paths. Later runs on the same runner skip the install.
- [ ] Verified build cache, in `actions/verified-build-cache`. Builds an artifact once per cache key into the tool cache, writes a sha256 record beside it, and checks that record on every later use. A changed file fails the job.
- [ ] Memory guard per step, in `actions/memguard`. Runs one command, reads its peak memory, stops only that command when it passes a limit you set, and writes the peak to the job summary.
- [ ] node_modules kept on the runner, in `actions/node-modules-cached`. Moves a complete `node_modules` back into the checkout when the lockfile, package files, Node and package manager match, and installs otherwise. A marker written after a successful install keeps a partial or stale folder from being reused.
- [ ] Incremental typecheck, in `actions/tsc-incremental`. Runs `tsc --noEmit --incremental` with the build-info files kept in the tool cache. Each runner's first run is cold.
- [ ] Native typecheck, in `actions/typecheck-native`. Runs TypeScript 7's native compiler with the project's own `tsc` as the reference: fast mode lets `tsc` decide whenever the native compiler reports errors, and parity mode runs both and compares their diagnostics.
- [ ] Parallel jobs behind one gate, in `examples/parallel-jobs-gate.yml`. Two or more jobs run side by side, and a gate job passes only when all of them pass, so branch protection needs one check name. The test job downloads the build output, fails when it is missing, and checks its passed and skipped counts with `scripts/test-counts.py`.
- [ ] One test process for many files, in `examples/vitest-one-process/`. A vitest config with `isolate: false` and a setup file that resets state for each file, with the cases where this is unsafe.
- [ ] Shared workers with fresh modules and mocks for each file, in `examples/vitest-fresh-modules/`. A setup file that does vitest's per-file resets itself under `isolate: false`, with the measured result and the cases where this is unsafe.
- [ ] Stall check for self-hosted runners, in `scripts/stall-check/`. A read-only script for a one-minute timer. It logs when a job has waited five minutes while a matching runner is online and idle, when every matching runner is offline, and when no runner carries the label.
- [ ] A/B measurement, in `scripts/ab.sh`. Runs two versions back to back on one machine for several rounds, reports medians and the change, and refuses to claim a result when the spread between rounds is larger than the difference.
- [ ] Remembered passes, in `scripts/remember-passes/`. Runs each test under `strace`, records the files it reads, and skips it while none of them has changed. A report-only mode runs everything and names any wrong skip.
- [ ] New failures only, in `scripts/new_failures.py`. Blocks a release on failures the last release did not have. Old failures need an owner and an end date, tests named with `--always` always block, and a test that didn't run blocks too.
- [ ] Self-test, in `.github/workflows/selftest.yml`. Runs every open recipe against small fixtures on GitHub-hosted runners.
- [ ] Charts from data, in `charts/build.mjs`. Rebuilds the README charts, light and dark, from `charts/data.json`.

## The PicosecCI runtime

The runtime is proprietary and installed with `actions/runtime` and an access token. It ships as a compiled package checked against a pinned sha256. [RUNTIME.md](RUNTIME.md) explains the setup.

### How it runs your tests

- [ ] Each test file gets a fresh runtime over fresh storage, built from your wrangler config. Storage is fresh per file, not per test.
- [ ] All test files run in one process, one file at a time, so your Worker's modules load once per run.
- [ ] `cloudflare:workers` and `cloudflare:test` are provided. `cloudflare:test` exports `env`, `SELF` (fetch and scheduled), `runInDurableObject`, `runDurableObjectAlarm`, `createExecutionContext`, `waitOnExecutionContext` and `createScheduledController`.
- [ ] It installs once per self-hosted runner and once per version, and checks its own files on every use.

### Workers features it supports

- [ ] Variables from your wrangler config, with the preset's `vars` on top
- [ ] Durable Objects of your Worker, with the storage KV API and the SQL API
- [ ] Durable Object alarms, `blockConcurrencyWhile`, storage transactions and Durable Object RPC
- [ ] WebSockets: `WebSocketPair`, the 101 response, `accept()`, and hibernation with tags, attachments and the auto-response
- [ ] D1 databases, including `batch()` and `exec()`
- [ ] The rate limit binding (`ratelimits`)
- [ ] The static assets binding
- [ ] Any binding you supply yourself through the preset's `bindings` option

### Workers features that need a stand-in

The runtime doesn't build these. Supply each one through the preset's `bindings` option (see [RUNTIME.md](RUNTIME.md)), or keep those tests on workerd. Setup stops with a message naming any of these that has no stand-in.

- [ ] KV namespaces, R2 buckets and Queues
- [ ] Service bindings, and Durable Objects that belong to another Worker
- [ ] Workflows, Workers AI, Vectorize, Hyperdrive and Analytics Engine
- [ ] Browser Rendering, Email, mTLS certificates, dispatch namespaces, Pipelines, the Secrets Store, Images and version metadata

### What else is missing

- [ ] The Cache API
- [ ] The `fetchMock` helper, `listDurableObjectIds`, `applyD1Migrations`, `readD1Migrations` and the Workflows test helpers
- [ ] wrangler config in TOML. Use JSON or JSONC.
- [ ] Named environments in the wrangler config
- [ ] Compatibility flags, which are ignored
- [ ] Cron triggers firing on their own. Call `SELF.scheduled()` from a test instead.

### Where it behaves differently from workerd

- [ ] Durable Object RPC passes structured clones only, and errors cross with their type and message only.
- [ ] Durable Object ids have a different format from Cloudflare's.
- [ ] A SQL cursor reads all its rows when the query runs.
- [ ] Durable Object point-in-time recovery is refused.
- [ ] Reads on one D1 database can run side by side. A read and a later write can settle in either order, and a TEMP table made by a write isn't visible to reads.
- [ ] D1's `rows_read` and `rows_written` are estimates, D1 queries have no time limit, and `dump()` is refused.
- [ ] Rate limits count exactly, in fixed windows.
- [ ] There's no wall-time limit and no subrequest limit.

## Requirements

- [ ] A Linux x64 runner, self-hosted for the full gain
- [ ] Node 20 or later and Python 3 for the open recipes
- [ ] vitest 3 or later for the runtime preset and the one-process example
- [ ] A Rust toolchain only if you use the Rust example
- [ ] A repository secret for the runtime access token, kept away from fork pull requests
