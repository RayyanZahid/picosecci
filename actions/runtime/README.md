# runtime

Sets up the PicosecCI runtime in your job. Your tests can then run on it. The action fetches the runtime at the version you pin, runs its setup, and exports two variables for every later step in the job.

## What you need

- The read-only SSH deploy key you were given, stored as a repository or organization secret.
- A pinned version, as the full 40-character commit id you were given. Branch names and short ids are refused.
- A Linux x64 runner. That can be `ubuntu-latest` or a self-hosted Linux x64 runner.

## Inputs

| input | default | meaning |
|---|---|---|
| `key` | required | the deploy key, passed from a secret |
| `version` | required | the runtime version, a full commit id |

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
    key: ${{ secrets.PICOSEC_RUNTIME_KEY }}
    version: <the 40-character version you were given>
- run: $PICOSEC_RUN npm test
```

## How long it takes

The first run on a runner takes a minute or two, because the runtime sets itself up from scratch. Later runs on the same runner reuse what the first run cached and start in seconds. A GitHub-hosted runner starts empty in every job, so every job there takes the first-run time.

## Safety

The key is written to a file that only the runner's user can read. That file is deleted as soon as the fetch ends, and git keeps no copy of it. The fetch accepts only GitHub's published host key. The runtime lands in `$RUNNER_TEMP/picosec-runtime`, outside your checkout.

## Limits

- Linux x64 only.
- The self-test in this repository does not run this action, because it needs a deploy key. It is tested where the key exists.
- Do not use it in a workflow that runs for pull requests from forks. Secrets are not passed to those runs, so the step fails there.
