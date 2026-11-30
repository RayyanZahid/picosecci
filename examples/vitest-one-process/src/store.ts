// A store kept in a folder, standing in for a database or any resource a test file opens.
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";

export type Store = {
  get(key: string): string | undefined;
  set(key: string, value: string): void;
  close(): void;
};

export function openStore(dir: string): Store {
  const file = join(dir, "store.json");
  let data: Record<string, string> = {};
  try {
    data = JSON.parse(readFileSync(file, "utf8"));
  } catch {
    // a new folder has no file yet
  }
  let open = true;
  return {
    get: (key) => data[key],
    set(key, value) {
      if (!open) throw new Error("store is closed");
      data[key] = value;
      writeFileSync(file, JSON.stringify(data));
    },
    close() {
      open = false;
    },
  };
}
