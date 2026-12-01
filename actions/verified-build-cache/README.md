# verified-build-cache

Builds something once per cache key, keeps the result in the runner's tool cache, and checks it against a manifest every time a later job uses it. The manifest lists every file and folder with its type and mode, and every file's sha256. If anything in the cache was changed, added or removed after the build, the job fails and nothing is restored.

Use it for an expensive artifact that depends on a few known inputs: a native add-on built from a pinned commit with a pinned compiler, a generated file, a downloaded tool you unpack yourself. Put every one of those inputs into `key`. The cache never notices a change you leave out of the key.

The cache folder is `$RUNNER_TOOL_CACHE/picosecci-build/<name>/<first 32 hex of sha256(key)>`. It holds `files/` (the outputs at their relative paths), `MANIFEST`, `MANIFEST.sha256` and `key` (the key text, for a person reading the folder). A build fills a temporary folder and renames it at the end, so a job stopped mid-build leaves no half-written cache entry.

## Inputs

| input | default | meaning |
|---|---|---|
| `name` | required | names the cache folder; letters, digits, dot, dash, underscore |
| `key` | required | text that changes whenever the build's inputs change |
| `build` | required | the bash script that builds the outputs |
| `outputs` | required | the files or directories the build leaves, one per line, relative to `working-directory` |
| `working-directory` | `.` | where `build` runs and where outputs are copied back |
| `restore` | `true` | on a hit, copy the outputs back to their paths |
| `manifest-sha256` | empty | when set, an entry whose manifest has another sha256 fails the job |

## Outputs

`hit` is `true` when the outputs came from the cache. `path` is the cache's `files/` folder, if you would rather read the outputs from there; it is checked when the step runs, not when you read it later. `manifest-sha256` is the sha256 of the entry's manifest.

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

## Symlinks, hard links and special files

The cache holds only regular files and folders. An earlier version hashed only regular files, so a symlink planted in a cache entry passed the check and was restored into the workspace, where it could point a build at any file on the machine ([issue #5](https://github.com/RayyanZahid/picosecci/issues/5), reported by vmihalis). Now a symlink, a file with more than one hard link, a fifo, a socket or a device anywhere in an entry fails the job, and so does a build whose outputs hold a symlink; list the file the link points to instead. A restore copies the entry into a staging folder without following links, checks that copy against the manifest, and only then moves it into place.

## Limits

- On GitHub-hosted runners the tool cache starts empty in every job, so every job builds. The checks still run. The time saving is on self-hosted runners.
- The manifest lives next to the files it describes. It catches accidental changes, such as a disk error, another job writing into the cache, or a person editing a file. Someone who can write to the runner's disk can rewrite the files and the manifest together, and this check will not notice unless you pin `manifest-sha256` in the workflow, which only works when the build gives the same bytes every time.
- An entry made by an earlier version, which holds `SHA256SUMS` instead of `MANIFEST`, is built again.
- Entries are never removed. Old keys pile up under `$RUNNER_TOOL_CACHE/picosecci-build/<name>/`; clear them by hand or with a scheduled job.
- File names in the outputs must not contain a newline or a backslash.
