# rust-toolchain-cached

Installs one Rust toolchain into the runner's tool cache (`$RUNNER_TOOL_CACHE/picosecci-rust`) and points the rest of the job at it. On a self-hosted runner the tool cache stays between jobs, so the download happens on the first job that asks for a given version and every later job starts with it already there.

rustup itself comes from a pinned `rustup-init` release on static.rust-lang.org, and the step checks its sha256 before running it. A changed or corrupted download fails the step.

The action sets `RUSTUP_HOME`, `CARGO_HOME` and `RUSTUP_TOOLCHAIN` for the later steps and adds `$CARGO_HOME/bin` to `PATH`. It sets `RUSTUP_TOOLCHAIN` and leaves `rustup default` alone, so two jobs that want different versions on one runner never change each other's toolchain.

## Inputs

| input | default | meaning |
|---|---|---|
| `toolchain` | `1.99.0` | the toolchain to install and use |
| `components` | empty | extra components, such as `clippy rustfmt` |
| `targets` | empty | extra targets, such as `wasm32-unknown-unknown` |
| `rustup-init-version` | `1.28.2` | the rustup-init release |
| `rustup-init-target` | `x86_64-unknown-linux-gnu` | the rustup-init host triple |
| `rustup-init-sha256` | the sha256 of 1.28.2 for x86_64 Linux | checked before rustup-init runs |

## Outputs

`rustup-home`, `cargo-home`, `rustc-version`, and `installed` (`true` when this run downloaded anything).

## Usage

```yaml
- uses: RayyanZahid/picosecci/actions/rust-toolchain-cached@<commit-sha>
  with:
    toolchain: "1.99.0"
    components: clippy
- run: cargo build --release --locked
```

To change rustup-init's version or host, download the new binary yourself, check it against the `.sha256` file next to it on static.rust-lang.org, and pass both the version and the hash.

## Limits

- Linux only, and the default hash is for x86_64. An arm64 runner needs `rustup-init-target: aarch64-unknown-linux-gnu` and that binary's hash.
- On GitHub-hosted runners the tool cache starts empty in every job, so each job downloads the toolchain (about 20 to 40 seconds). The saving is on self-hosted runners.
- This action checks only rustup-init's hash. rustup then checks each toolchain archive it downloads against the hashes in Rust's release manifest.
- Old toolchains are never removed. Clear `$RUNNER_TOOL_CACHE/picosecci-rust/rustup/toolchains` by hand when the disk fills.
