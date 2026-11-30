// Each file sees an empty store, whatever the files before it wrote.
import { expect, test } from "vitest";
import type { Store } from "../src/store.ts";

const store = () => (globalThis as { __testStore?: Store }).__testStore!;

test("the store starts empty in every file", () => {
  expect(store().get("written-by-an-earlier-file")).toBeUndefined();
  store().set("written-by-an-earlier-file", "yes");
});
