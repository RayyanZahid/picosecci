# What PicosecCI contains

This is the complete list of what PicosecCI ships and supports. Use it as a checklist when you adopt PicosecCI: tick each line that applies to your pipeline, and the unticked lines are what's left to do.

## Open recipes in this repository

Each recipe has its source here and runs on any Linux runner.

- [ ] Toolchain install once per runner, in `actions/rust-toolchain-cached`. A composite action that installs a pinned Rust toolchain into the runner's tool cache from an installer whose sha256 it checks, then exports the paths. Later runs on the same runner skip the install.
- [ ] Verified build cache, in `actions/verified-build-cache`. Builds an artifact once per cache key into the tool cache, writes a sha256 record beside it, and checks that record on every later use. A changed file fails the job.
- [ ] Memory guard per step, in `actions/memguard`. Runs one command, reads its peak memory, stops only that command when it passes a limit you set, and writes the peak to the job summary.
- [ ] Incremental typecheck, in `actions/tsc-incremental`. Runs `tsc --noEmit --incremental` with the build-info files kept in the tool cache. Each runner's first run is cold.
- [ ] Parallel jobs behind one gate, in `examples/parallel-jobs-gate.yml`. Two or more jobs run side by side, and a gate job passes only when all of them pass, so branch protection needs one check name.
- [ ] One test process for many files, in `examples/vitest-one-process/`. A vitest config with `isolate: false` and a setup file that resets state for each file, with the cases where this is unsafe.
- [ ] Stall check for self-hosted runners, in `scripts/stall-check/`. A read-only script for a one-minute timer. It logs when a job has waited five minutes while a matching runner is online and idle, when every matching runner is offline, and when no runner carries the label.
- [ ] A/B measurement, in `scripts/ab.sh`. Runs two versions back to back on one machine for several rounds, reports medians and the change, and refuses to claim a result when the spread between rounds is larger than the difference.
- [ ] Self-test, in `.github/workflows/selftest.yml`. Runs every open recipe against small fixtures on GitHub-hosted runners.
- [ ] Charts from data, in `charts/build.mjs`. Rebuilds the README charts, light and dark, from `charts/data.json`.

## The PicosecCI runtime

The runtime is proprietary and installed with `actions/runtime` and an access token. It ships as a compiled package checked against a pinned sha256. [RUNTIME.md](RUNTIME.md) explains the setup.

### How it runs your tests

- [ ] Each test file gets a fresh runtime over fresh storage, built from your wrangler config.
- [ ] All test files run in one process, so your Worker's modules load once per run.
- [ ] `cloudflare:workers` and `cloudflare:test` are provided, including `env`, `runInDurableObject` and `runDurableObjectAlarm`.
- [ ] It installs once per self-hosted runner and once per version, and checks its own files on every use.

### Workers features it supports

- [ ] Durable Objects with the storage KV API and the SQL API
- [ ] Durable Object alarms, kept across a restart
- [ ] `blockConcurrencyWhile`, storage transactions and Durable Object RPC
- [ ] WebSockets: `WebSocketPair`, the 101 response, `accept()`, and hibernation with tags, attachments and the auto-response
- [ ] D1 databases, including `batch()` and `exec()`
- [ ] Service bindings, named entrypoints and `WorkerEntrypoint` RPC
- [ ] The rate limit binding (`ratelimits`), counting exactly per key
- [ ] Static assets with Cloudflare's asset rules, including `run_worker_first`
- [ ] Cron triggers calling `scheduled()`
- [ ] `cf-connecting-ip` set by the runtime, so a test client can't choose it

### Workers features it doesn't support yet

- [ ] R2 buckets
- [ ] Queues
- [ ] KV namespaces
- [ ] The Cache API

For these, supply your own stand-in through the preset's `bindings` option (see [RUNTIME.md](RUNTIME.md)), or keep those tests on workerd.

### Where it behaves differently from workerd

- [ ] Reads on one D1 database can run side by side. A read and a later write can settle in either order, and a TEMP table made by a write isn't visible to reads.
- [ ] D1's `rows_read` and `rows_written` are estimates.
- [ ] There's no wall-time limit and no subrequest limit.

## Requirements

- [ ] A Linux x64 runner, self-hosted for the full gain
- [ ] Node 20 or later and Python 3 for the open recipes
- [ ] vitest 3 or later for the runtime preset and the one-process example
- [ ] A Rust toolchain only if you use the Rust example
- [ ] A repository secret for the runtime access token, kept away from fork pull requests
