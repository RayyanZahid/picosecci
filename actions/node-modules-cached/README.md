# node-modules-cached

Keeps a project's `node_modules` on a self-hosted runner between jobs. A job whose dependencies didn't change moves the folder back into the checkout and skips the install. A job whose dependencies changed installs as usual and leaves the new folder for the next job.

Run it twice in a job: with `mode: restore` before anything that needs `node_modules`, and with `mode: save` as the job's last step, under `if: always()`.

```yaml
steps:
  - uses: actions/checkout@v5
  - uses: pnpm/action-setup@v4
    with:
      dest: ${{ runner.tool_cache }}/setup-pnpm
  - uses: actions/setup-node@v5
    with:
      node-version: "22"
  - uses: RayyanZahid/picosecci/actions/node-modules-cached@<commit-sha>
    with:
      mode: restore
      install: pnpm install --frozen-lockfile --store-dir "$RUNNER_TOOL_CACHE/pnpm-store"
  - run: pnpm test
  - if: always()
    uses: RayyanZahid/picosecci/actions/node-modules-cached@<commit-sha>
    with:
      mode: save
      install: pnpm install --frozen-lockfile --store-dir "$RUNNER_TOOL_CACHE/pnpm-store"
```

Give both steps the same `install`, `key-files`, `extra` and `working-directory`, because they all go into the key.

## How it decides a folder is safe to reuse

The key is a hash of these things:

- the contents of every file in `key-files` (by default `pnpm-lock.yaml`, `package.json`, `pnpm-workspace.yaml` and `.npmrc`, with a missing file counted as missing)
- `node --version` and the version of the install command's tool (`pnpm --version`, `npm --version`)
- the operating system and architecture
- the install command itself and `extra`
- the project's absolute path

The path is in the key because `node_modules` holds absolute paths. pnpm's `.bin` shims set `NODE_PATH` to the folder they were installed in. On a runner the checkout sits at the same path in every job, so the key stays the same.

The restore step writes a marker file, `node_modules/.picosecci-node-modules`, holding the key, and it writes it only after the install command succeeds. Both steps refuse a folder whose marker is missing or holds a different key:

- An install that failed or was killed halfway leaves no marker, so its folder is deleted and never saved.
- A damaged cache entry is deleted and the job installs fresh.
- When a job changes a key file, for example by running `pnpm add`, the save step sees the new key and leaves the folder in the checkout. `actions/checkout` deletes it at the start of the next job.

## Why it moves the folder

`actions/checkout` runs `git clean -ffdx` by default, which deletes every ignored folder, `node_modules` included. So the folder can't stay in the checkout. The save step renames it into `$RUNNER_TOOL_CACHE/picosecci-node-modules/`, and the restore step renames it back.

A rename takes no time and keeps pnpm's hard links into its store. It works only when the tool cache and the checkout are on the same filesystem. On a runner they both sit under the runner's folder. When they aren't, the action says so and installs every time.

Moving the folder back to the same path also means nothing in it points at a path that no longer exists. A symlink from the checkout into the cache would leave packages resolving to their real path in the cache, which some tools then refuse to load or watch.

## What we measured

We trialled it on a Next.js app with pnpm and about 1,100 packages in its lockfile, on two self-hosted runners that already kept the pnpm store in their tool cache. A warm `pnpm install --frozen-lockfile` there still took 9 to 11 seconds per job, linking the packages into a fresh `node_modules`. With this action, the restore step took 0 to 1 seconds and the save step 0 to 1 seconds. The first job on each runner after a dependency change installed as before.

Warm job times, two runs before and two after, with the same test counts:

| Job | Before | After |
|---|---|---|
| lint | 29 to 33 s | 18 to 19 s |
| typecheck | 40 to 44 s | 27 to 32 s |
| unit tests | 74 s | 59 to 65 s |
| deploy checks | 40 to 41 s | 25 to 28 s |

## Limits

- Put the save step last. Anything after it runs without `node_modules`.
- If a job is cancelled before the save step, the folder is lost and the next job on that runner installs again. That is slower, never wrong.
- Each runner keeps its own entries, so the first job on each runner after a dependency change installs. `keep` (default 2) limits how many entries one project keeps.
- An install that writes outside `node_modules`, such as a `postinstall` that generates code into the project, doesn't happen on a cache hit. Run that step in the workflow instead.
- Tools that write caches into `node_modules`, such as `node_modules/.cache` or `node_modules/.vite`, keep them from one job to the next. Remove those folders in the workflow if a job must start without them.
- Use it only on self-hosted runners for private repositories you trust. Any job the runner takes can write to its tool cache, and the next job of this project runs the code it finds there. The marker proves the folder is complete for the key, and it doesn't prove nobody changed it.
