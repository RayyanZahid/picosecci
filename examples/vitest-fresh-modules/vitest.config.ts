// Files share their workers, and setup.ts gives each file fresh modules and mocks.
// Keep your own setup files after setup.ts, in a list run in order, so they register their mocks
// after the reset.
import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    isolate: false,
    setupFiles: ["./setup.ts", "./test/your-own-setup.ts"],
    sequence: { setupFiles: "list" },
  },
});
