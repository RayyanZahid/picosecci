# runtime

Sets up the PicosecCI runtime in your job, so your tests can run on it. The action downloads the runtime package for the version you pin, checks it against the sha256 you were given, runs its setup, and exports two variables for every later step in the job.

## What you need

- The read-only access token you were given, stored as a repository or organization secret.
- A pinned version and the package's sha256, both given to you with the token.
- A Linux x64 runner. That can be `ubuntu-latest` or a self-hosted Linux x64 runner.

## Inputs

| input | default | meaning |
|---|---|---|
| `token` | required | the access token, passed from a secret |
| `version` | required | the runtime version, for example `v0.1.0` |
| `sha256` | required | the package's sha256 for that version |

## What it exports

| variable | meaning |
|---|---|
| `PICOSEC_RUNTIME` | the path of the runtime on the runner |
| `PICOSEC_RUN` | a command prefix that runs a command on the runtime |

The same two values are also step outputs, named `runtime` and `run`.

## Usage

```yaml
- uses: RayyanZahid/picosecci/actions/runtime@<commit-sha>
  with:
    token: ${{ secrets.PICOSEC_RELEASE_TOKEN }}
    version: v0.1.0
    sha256: <the 64-character sha256 you were given>
- run: $PICOSEC_RUN vitest run
```

## How long it takes

The first run on a runner takes about a minute, because the runtime installs what it needs. Later runs on the same self-hosted runner reuse that install and start in seconds. A GitHub-hosted runner starts empty in every job, so every job there takes the first-run time.

## Safety

The token is only used for the download and is never written to disk. The package must match the sha256 you pinned, or the step fails before anything in it runs. The runtime checks its own files again during setup. It lands in `$RUNNER_TEMP/picosec-runtime`, outside your checkout.

## Limits

- Linux x64 only.
- The self-test in this repository does not run this action, because it needs an access token. It is tested where the token exists.
- Do not use it in a workflow that runs for pull requests from forks. Secrets are not passed to those runs, so the step fails there.
