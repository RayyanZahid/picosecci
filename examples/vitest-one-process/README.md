# vitest in one process

A vitest config that runs every test file in one process (`isolate: false`) and a setup file that gives each file fresh state. Your source modules then load once per run instead of once per test file. In the server suite this came from, loading the modules again for each file took 64 s of a 139 s run, and that is the time this saves.

`vitest.config.ts` sets `isolate: false`, one worker, and the options that undo mocks, stubbed globals and stubbed env vars between tests. `test/setup.ts` runs before each file. It opens a new store in a new temporary folder, resets module-level caches, and closes and deletes the store when the file's tests end. `src/cache.ts` and `src/store.ts` there stand in for your own code.

## When it is unsafe

Sharing one process is safe only when every piece of state a test can change is reset between files. Keep `isolate: true` when:

- tests use a DOM (jsdom or happy-dom), whose document, listeners and timers carry over from file to file;
- your modules keep state at module level (caches, singleton clients, counters) that you cannot reset from the setup file;
- tests change globals or install `vi.mock` module mocks without undoing them;
- tests start servers, workers or timers and do not stop them.

To check, run the suite with `isolate: true` and with `isolate: false`. The same tests must pass both ways. A test that passes on its own and fails in the shared run is reading something an earlier file left behind.
