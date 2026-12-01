// Fresh modules and mocks for every test file while all files share their workers (isolate: false).
//
// With isolate: true, vitest gives each test file a new worker, and before each file it clears its mock
// registry and its module cache. With isolate: false it does neither, so one file's vi.mock factories and
// module-level state reach the next file. List this file first in setupFiles, with
// sequence.setupFiles: "list". vitest runs setup files again before every test file, so this file does
// both resets itself before the file's own mocks register. The worker, the test environment and every
// dependency Node loads natively from node_modules stay loaded between files.
//
// It also gives each file the process.env it started with, real timers, and no stubbed globals or env.
//
// It reads two vitest internals, the worker's module cache and its mocker, checked against vitest 3.2.4.
// If a vitest upgrade moves them, the file throws instead of letting files run against each other's mocks.
import { fileURLToPath } from "node:url";
import { afterAll, vi } from "vitest";

interface ModuleCache {
  forEach(fn: (mod: unknown, path: string) => void): void;
  invalidateModule(mod: unknown): void;
}
interface WorkerState {
  moduleCache?: ModuleCache;
}
interface Mocker {
  reset(): void;
}

const g = globalThis as { __vitest_worker__?: WorkerState; __vitest_mocker__?: Mocker };
const cache = g.__vitest_worker__?.moduleCache;
const mocker = g.__vitest_mocker__;
if (!cache || typeof cache.invalidateModule !== "function" || typeof mocker?.reset !== "function") {
  throw new Error("fresh-modules setup: vitest's module cache or mocker is not where vitest 3.2 keeps them");
}

// The same two calls vitest's own per-file loop makes when isolate is true:
//   executor.mocker.reset(); resetModules(workerState.moduleCache, true)
const KEEP = [/\/vitest\/dist\//, /\/vite-node\/dist\//, /vitest-virtual-\w+\/dist/, /@vitest\/dist/];
const self = fileURLToPath(import.meta.url);
mocker.reset();
cache.forEach((mod, path) => {
  if (path === self || KEEP.some((re) => re.test(path))) return;
  cache.invalidateModule(mod);
});

const envAtStart = { ...process.env };
afterAll(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  for (const key of Object.keys(process.env)) if (!(key in envAtStart)) delete process.env[key];
  Object.assign(process.env, envAtStart);
});
