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
| `method` | `auto` | `cgroup`, `session`, or `auto` to use `cgroup` when it works; a forced `cgroup` fails the step when it can't run |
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

## Outputs

| output | meaning |
|---|---|
| `method` | the method that actually ran, `cgroup` or `session` |
| `peak-mb` | the peak in MiB |
| `sample-ms` | how long one memory sample took on average, in milliseconds |

## How it measures

With `cgroup`, the command runs in its own transient systemd scope (`systemd-run --user --scope`), and the guard reads `anon` plus `shmem` from that scope's `memory.stat`. This counts every process the command starts, including ones that leave its session, and files it writes to tmpfs such as `/dev/shm`. It needs a running systemd user manager. GitHub-hosted Ubuntu runners have one. A self-hosted runner installed as a system service may not, and then `auto` falls back to `session`.

With `session`, the command runs under a small Python wrapper that is a child subreaper. Every process the command starts stays below the wrapper in the process tree, even one that calls `setsid` or whose parent exits. Every half second the guard reads each `/proc/<pid>/stat` in one `awk` call, walks the tree down from the wrapper, and adds up `RssAnon` plus `RssShmem` for each process in it. A page shared by two processes is counted twice, so this can read a little high, and a file written to tmpfs counts only while some process has it mapped. It works on any Linux machine with Python 3.

When the limit is passed, the guard sends TERM to every process it is measuring and to the command's process group. Anything still running five seconds later (`MEMGUARD_GRACE`) gets KILL. It never signals anything it did not start.

## Traps

A forced method never falls back. With `method: cgroup`, the guard first starts a throwaway scope and checks that it gets its own cgroup with memory accounting. If that fails, the step fails with exit code 2 and the command doesn't run. Only `auto` falls back to `session`, and then the log line, the summary row and the `method` output say so and why.

A command that exits while its children keep running isn't finished. The guard keeps measuring, and the step keeps waiting, until every process the command started has ended. This includes a child that called `setsid` or lost its parent, which older versions missed in session mode and reported as 0 MiB. Start a server you want to outlive the step in an earlier step, outside the guard.

A busy host used to slow session sampling down. Older versions forked twice for every process on the machine, so one sample took about 1 s with 440 processes and about 5 s on a loaded 4-core runner with 780. One sample now costs one `awk` call. On that same loaded runner it takes about 50 ms, and the selftest fails if it reaches 100 ms.

Without Python 3, session mode runs the command directly. The guard still follows every process it has seen once, but a process that leaves the session and loses its parent between two samples is missed, and the summary says so.

## Limits

- Linux only. It reads `/proc` and `/sys/fs/cgroup`.
- It samples every 0.5 s (`MEMGUARD_INTERVAL`), so a spike shorter than that can be missed, and a command can briefly go over the limit before it is stopped.
- The limit protects the runner from one step. It does not reserve memory, so two jobs on one machine can still add up to more than the machine has.
