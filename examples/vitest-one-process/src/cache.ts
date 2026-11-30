// A module-level cache, the kind of state that leaks from one test file to the next when files share
// a process. setup.ts calls resetCaches() before each file.
const cache = new Map<string, unknown>();

export function cached<T>(key: string, make: () => T): T {
  if (!cache.has(key)) cache.set(key, make());
  return cache.get(key) as T;
}

export function resetCaches(): void {
  cache.clear();
}
