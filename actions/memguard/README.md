# memguard

Runs one command, records its peak memory, and stops that command if it uses more than a limit you set. The step then fails with exit code 137, so the kernel's out-of-memory killer never has to pick a victim on a shared runner. Every run prints one line with the peak and adds a row to the job summary.

Memory here means anonymous memory plus shared memory (shmem). Those are the pages the command itself is responsible for. Page cache from reading files is left out, since the kernel can drop it at any time.

The action is a thin wrapper around [`scripts/memguard.sh`](../../scripts/memguard.sh), which you can also call directly from any `run:` step.

## Inputs

| input | default | meaning |
|---|---|---|
| `run` | required | the command, run as a bash script with `-eo pipefail` |
| `label` | `step` | the name in the log line and the summary row |
| `limit-mb` | `2048` | the limit in MiB |
| `method` | `auto` | `cgroup`, `session`, or `auto` to use `cgroup` when it works |
| `working-directory` | `.` | where the command runs |

## Usage

```yaml
- uses: RayyanZahid/picosecci/actions/memguard@<commit-sha>
  with:
    label: unit tests
    limit-mb: 1500
    run: npm test
```

Or from a script, with the same settings as environment variables:

```bash
MEMGUARD_LIMIT_MB=1500 scripts/memguard.sh "unit tests" npm test
```

## How it measures

With `cgroup`, the command runs in its own transient systemd scope (`systemd-run --user --scope`), and the guard reads `anon` plus `shmem` from that scope's `memory.stat`. This counts every process the command starts, including ones that leave its session, and files it writes to tmpfs such as `/dev/shm`. It needs a running systemd user manager. GitHub-hosted Ubuntu runners have one. A self-hosted runner installed as a system service may not, and then `auto` falls back to `session`.

With `session`, the command runs in its own session (`setsid`), and every half second the guard adds up `RssAnon` plus `RssShmem` from `/proc` for each process in that session. A page shared by two processes is counted twice, so this can read a little high, and a file written to tmpfs counts only while some process has it mapped. It works on any Linux machine.

When the limit is passed, the guard sends TERM to the command's process group and, in cgroup mode, to every process in its scope. Anything still running five seconds later (`MEMGUARD_GRACE`) gets KILL. It never signals anything it did not start.

A command that ends too fast for the guard to find its scope is measured by session, and the summary says so.

## Limits

- Linux only. It reads `/proc` and `/sys/fs/cgroup`.
- It samples every 0.5 s (`MEMGUARD_INTERVAL`), so a spike shorter than that can be missed, and a command can briefly go over the limit before it is stopped.
- In `session` mode a process that calls `setsid` itself (a daemon) leaves the session and is neither counted nor stopped.
- The limit protects the runner from one step. It does not reserve memory, so two jobs on one machine can still add up to more than the machine has.
