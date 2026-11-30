// Every test file in one process, with fresh state for each file.
//
// By default vitest gives each test file its own module graph (isolate: true), so every file loads
// your source modules again. In a large suite that loading can be most of the run. With isolate: false
// the modules load once and every file reuses them, and setup.ts, which runs again before each file,
// resets the state the files would otherwise share.
//
// This is safe only when everything a test can change is reset in setup.ts. It is unsafe when:
//   - tests use a DOM (jsdom or happy-dom): the document, its listeners and timers carry over;
//   - source modules keep state at module level (a cache, a singleton client, a counter) that setup.ts
//     does not reset;
//   - tests change globals (globalThis, process.env, Date, fetch) or install mocks with vi.mock and
//     do not undo them;
//   - tests start servers, workers or timers and do not stop them in afterAll.
// Run the suite both ways once. If the same tests pass with isolate on and off, keep it off; if a test
// passes alone and fails here, something leaked from an earlier file.
import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    include: ["test/**/*.test.ts"],
    isolate: false,
    // One worker runs the files one after another, in one process. More workers each take a share of
    // the files and load the modules once per worker.
    maxWorkers: 1,
    setupFiles: ["./test/setup.ts"],
    // Undo vi.fn, vi.spyOn and vi.stubEnv / vi.stubGlobal between tests, so mocks never leak.
    restoreMocks: true,
    unstubEnvs: true,
    unstubGlobals: true,
  },
});
