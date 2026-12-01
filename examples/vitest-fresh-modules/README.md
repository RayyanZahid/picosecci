# vitest: shared workers with fresh modules per file

This is a setup file that lets a vitest suite run with `isolate: false` without changing any test. Before each test file it does the two resets vitest skips when isolation is off: it clears the mock registry and invalidates the module cache. After each file it restores `process.env`, real timers, stubbed globals and stubbed env. The worker, the test environment and the dependencies Node loads natively stay loaded from file to file.

It differs from [vitest-one-process](../vitest-one-process/). That example keeps modules loaded and resets your own state by hand, which is faster and needs you to know every piece of state. This one reloads your source modules for every file, the same as isolation does, so it suits a large suite whose files `vi.mock` the same modules in different ways.

## Use it

Copy `setup.ts` into your repository and list it first in `setupFiles`. Set `sequence.setupFiles` to `"list"`, so your own setup files register their mocks after the reset. `vitest.config.ts` here shows the three settings.

## What we measured

We measured it on a Next.js app's suite: 445 test files, 6,736 tests, most of them mocking a shared key-value client in their own way, on a 24-CPU runner with 20 workers.

With `isolate: false` alone, 301 tests in 60 files failed. Mock factories from one file answered in another, which gave errors like "kv.hgetall is not a function" and "expected 500 to be 201". With this setup file, every test passed with the same counts as the isolated run. That held under the forks pool and the threads pool, and no test file changed.

It wasn't faster on this suite. The isolated run took 51 to 53 seconds. With this setup file the files themselves finished sooner. The last ordinary file was done 26 to 28 seconds in, against 34 seconds isolated. Worker start-up fell from 63 seconds to 3 seconds, summed over the workers. But every non-isolated run then waited 35 to 55 seconds after its last file, with every process idle, and ended 80 to 86 seconds after it started.

The same wait happens with `isolate: false` and no setup file, so the setup file doesn't cause it. We ruled out these causes:

- the pool's terminate timeout (`teardownTimeout: 2000` changed nothing)
- the pool type (threads waits the same)
- a slow call from a worker to the main process (none took over 3 seconds)
- the test that spawns child processes, and the two files that leave an extra pipe open

Two of eight shards showed the wait and six didn't, so it comes from some files. We haven't found which ones yet.

A suite whose time goes into worker start-up rather than one long file should gain more. Measure both ways with `scripts/ab.sh` or two CI runs, and keep it only when it is at least 10% faster with the same counts.

## When it is unsafe

Some state still crosses files, because the worker lives on:

- Dependencies loaded natively from `node_modules` keep their module-level state. That covers a global HTTP agent, a singleton client created inside a package, and anything set on `globalThis` by a package.
- Timers, servers, sockets and child processes a test starts and doesn't stop keep running in the worker. In the suite above, 88 files left a timer running, and one left a TCP server and a child process.
- `process.on` listeners added at import time pile up, one per file that imports the module.

Run the suite isolated and with this setup file. The same tests must pass both ways.
