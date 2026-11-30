# tsc-incremental

Runs `tsc --noEmit --incremental` with its `.tsbuildinfo` file kept in the runner's tool cache instead of the checkout. The next run on the same runner reads it, rechecks only the files that changed and the files that depend on them, and reports the stored errors for the rest. The result is the same as a cold `tsc --noEmit`, in less time once the cache is warm.

The `.tsbuildinfo` records each source file's path relative to the `.tsbuildinfo` itself, and a hash of its contents. On a runner the checkout sits at the same path in every job, so those relative paths match from one run to the next. The cache file is named from `key`, which defaults to the repository, the working directory and the tsconfig path, so two projects never share one file.

## Inputs

| input | default | meaning |
|---|---|---|
| `project` | `tsconfig.json` | the tsconfig, relative to `working-directory` |
| `working-directory` | `.` | where tsc runs |
| `key` | repository, directory and project | names the cache file |
| `tsc` | `npx --no-install tsc` | the command that starts tsc |
| `args` | empty | extra tsc arguments |

## Outputs

`warm` is `true` when an earlier `.tsbuildinfo` was there. `tsbuildinfo` is its path.

## Usage

```yaml
- run: npm ci
- uses: RayyanZahid/picosecci/actions/tsc-incremental@<commit-sha>
  with:
    project: tsconfig.json
```

For a monorepo, run it once per package with a different `working-directory`.

## Limits

- The cache is per runner. Each runner's first run is cold and takes as long as a plain `tsc --noEmit`, and so does every run on a GitHub-hosted runner, whose tool cache starts empty in every job. If you want hosted runners warm too, save and restore `$RUNNER_TOOL_CACHE/picosecci-tsc` with `actions/cache`; the checkout path on hosted runners is the same in every job, so the relative paths still match.
- If the checkout moves to a different path, tsc sees every file as new and runs cold once. That is slower, never wrong.
- A different TypeScript version ignores the old `.tsbuildinfo` and starts cold.
- It runs plain `tsc -p`. For project references (`tsc -b`), each referenced project writes its own `.tsbuildinfo` next to its output, and this action does not move those.
