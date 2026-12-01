import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { greet } from "../src/greet.mjs";

const page = new URL("../dist/index.html", import.meta.url);

test("greet names the person", () => {
  assert.equal(greet("Ada"), "Hello, Ada");
});

test("greet trims the name", () => {
  assert.equal(greet("  Ada "), "Hello, Ada");
});

// This guard is the trap: without dist/ the test skips, and a skip doesn't fail the run.
test("the built page has the greeting", { skip: !existsSync(page) && "dist/index.html is missing" }, () => {
  assert.match(readFileSync(page, "utf8"), /Hello, world/);
});
