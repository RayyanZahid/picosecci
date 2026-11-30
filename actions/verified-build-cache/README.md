# verified-build-cache

Builds something once per cache key, keeps the result in the runner's tool cache, and checks it against a sha256 record every time a later job uses it. If any cached file was changed, added or removed after the build, the job fails instead of using it.

Use it for an expensive artifact that depends on a few known inputs: a native add-on built from a pinned commit with a pinned compiler, a generated file, a downloaded tool you unpack yourself. Put every one of those inputs into `key`. The cache never notices a change you leave out of the key.

The cache folder is `$RUNNER_TOOL_CACHE/picosecci-build/<name>/<first 32 hex of sha256(key)>`. It holds `files/` (the outputs at their relative paths), `SHA256SUMS` and `key` (the key text, for a person reading the folder). A build fills a temporary folder and renames it at the end, so a job stopped mid-build leaves no half-written cache entry.

## Inputs

| input | default | meaning |
|---|---|---|
| `name` | required | names the cache folder; letters, digits, dot, dash, underscore |
| `key` | required | text that changes whenever the build's inputs change |
| `build` | required | the bash script that builds the outputs |
| `outputs` | required | the files or directories the build leaves, one per line, relative to `working-directory` |
| `working-directory` | `.` | where `build` runs and where outputs are copied back |
| `restore` | `true` | on a hit, copy the outputs back to their paths |

## Outputs

`hit` is `true` when the outputs came from the cache. `path` is the cache's `files/` folder, if you would rather read the outputs from there.

## Usage

A Rust add-on built once per pinned commit and compiler version:

```yaml
- uses: RayyanZahid/picosecci/actions/rust-toolchain-cached@<commit-sha>
  id: rust
  with:
    toolchain: "1.99.0"
- uses: RayyanZahid/picosecci/actions/verified-build-cache@<commit-sha>
  with:
    name: my-addon
    key: ${{ hashFiles('native/Cargo.lock', 'native/src/**') }} ${{ steps.rust.outputs.rustc-version }} ${{ runner.os }}-${{ runner.arch }}
    working-directory: native
    build: cargo build --release --locked
    outputs: target/release/libmy_addon.so
```

## Limits

- On GitHub-hosted runners the tool cache starts empty in every job, so every job builds. The checks still run. The time saving is on self-hosted runners.
- The sha256 record lives next to the files it describes. It catches accidental changes, such as a disk error, another job writing into the cache, or a person editing a file. Someone who can write to the runner's disk can rewrite the files and the record together, and this check will not notice.
- Entries are never removed. Old keys pile up under `$RUNNER_TOOL_CACHE/picosecci-build/<name>/`; clear them by hand or with a scheduled job.
- File names in the outputs must not contain a newline or a backslash.
