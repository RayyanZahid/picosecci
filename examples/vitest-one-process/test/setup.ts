// Runs before each test file. With isolate: false (vitest.config.ts) the modules are shared between
// files, so this file is what gives each one a clean start: a new store in a new temporary folder, a
// reset of every module-level cache, and the old store closed and deleted after the file's tests.
//
// The store and the caches below stand in for your own. Whatever state a test can change belongs here.
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterAll, vi } from "vitest";
import { resetCaches } from "../src/cache.ts";
import { openStore, type Store } from "../src/store.ts";

// The env each file starts with. vi.stubEnv in a test is undone by unstubEnvs in the config.
vi.stubEnv("APP_MODE", "test");

resetCaches();

const dir = mkdtempSync(join(tmpdir(), "vitest-file-"));
const store: Store = openStore(dir);
(globalThis as { __testStore?: Store }).__testStore = store;

afterAll(() => {
  store.close();
  rmSync(dir, { recursive: true, force: true });
  delete (globalThis as { __testStore?: Store }).__testStore;
});
