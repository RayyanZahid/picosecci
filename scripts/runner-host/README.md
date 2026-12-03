# runner-host

This installs several GitHub Actions runners on one Linux machine that also does other work. Each runner is a systemd service that restarts itself, and all of them share one CPU and memory cap. The user they run as can reach the internet and nothing else on the machine or its private network. Each job can start its own empty Postgres in about a second, and the database is deleted when the job ends.

We use it to run a Rust project's gate, which tests against Postgres, on a shared server. The gate went from about 6 minutes on GitHub-hosted runners to 54 to 62 seconds once each runner was warm, mostly because the build output stays on the runner between jobs.

## Install

You need root on a systemd machine with nftables, and the Postgres server package if your jobs use `pg-throwaway`. Get a registration token from your org's or repository's runner settings, then run:

```bash
sudo RUNNER_URL=https://github.com/my-org RUNNER_LABELS=my-ci RUNNERS=4 \
  HIDE_PATHS="/var/lib/postgresql /srv/other-app" \
  bash scripts/runner-host/install.sh <<< "$REGISTRATION_TOKEN"
```

The header of `install.sh` lists every setting. Put the data of other services on the machine in `HIDE_PATHS`, so a job can't read it even when the files would allow it. Check the runners afterwards with `systemctl status 'ci-runner@*'` and on the runners page in GitHub.

## Each runner has its own user

Runner N runs as its own user, `ci-runner-N` (with the default `CI_USER`), whose primary group is `ci-runner`. Its folder and HOME are mode 0700, its service can write only those two, and `ProtectProc=invisible` hides every other user's processes from it. With one shared user, a job on one runner could read the environment of a job on another (`/proc/<pid>/environ`, which holds the step's secrets), its checkout and the job token in `.git/config`, and the runner's private registration key. The egress fence matches the group, so every runner user stays fenced.

`install.sh` writes this as a drop-in, `ci-runner@N.service.d/isolate.conf`, and refuses to start a runner that would run as the shared user. Running it again over an older install moves each runner to its own user while that runner is stopped. `install.sh --check` changes nothing and says whether every runner is isolated.

Each runner keeps its own caches in its own HOME, so the first jobs on a new runner are slower until they fill.

## Use it in a workflow

Pick the runners by label, start a database if the job needs one, and keep build output in the runner's tool cache:

```yaml
jobs:
  gate:
    runs-on: [self-hosted, my-ci]
    steps:
      - uses: actions/checkout@v5
      - name: Keep target/ between jobs on this runner
        run: |
          mkdir -p "$RUNNER_TOOL_CACHE/cargo-target/my-project"
          rm -rf target
          ln -s "$RUNNER_TOOL_CACHE/cargo-target/my-project" target
      - name: Empty Postgres for this job
        run: |
          url=$(pg-throwaway start postgres test)
          echo "DATABASE_URL=$url" >> "$GITHUB_ENV"
      - run: cargo test --locked
      - name: Stop Postgres
        if: always()
        run: pg-throwaway stop
```

For Python, make a fresh venv in `$RUNNER_TEMP` in every job and keep only pip's wheel cache on the runner (`PIP_CACHE_DIR=$RUNNER_TOOL_CACHE/pip`). Packages installed into a shared interpreter carry over from one job to the next.

Postgres runs from the runner's own `/dev/shm` with fsync off on port `CI_PG_PORT`, which is different for each runner. Assigning the URL to a variable first makes the step fail when Postgres doesn't start, instead of passing an empty URL on.

The machine has no Docker, so a workflow that moves here from GitHub-hosted runners can't keep a Postgres `services:` container. Replace the container with the `pg-throwaway start` step above, and keep the `pg-throwaway stop` step under `if: always()` so it runs when a test fails. The job hook stops the database before and after every job as well.

Set `TMPDIR=$RUNNER_TEMP` in a step with `$GITHUB_ENV`, so the folders tests make with `mktemp` stay inside the job and the runner deletes them when it ends.

### A Postgres script that works on both kinds of runner

`pg-throwaway` exists only on these runners, so a job that calls it can't run on GitHub-hosted ones. [`examples/ci-pg.sh`](../../examples/ci-pg.sh) does the same job on both. GitHub-hosted ubuntu-24.04 ships the PostgreSQL 16 server binaries without running them, and the script uses the newest `/usr/lib/postgresql/*/bin` it finds. It keeps the data, log and socket in `$RUNNER_TEMP`, listens on `CI_PG_PORT` when the runner sets it and on 5432 otherwise, and prints the URL. `ci-pg.sh stop` removes it. Copy it into your repository and call it the same way:

```yaml
      - name: Empty Postgres for this job
        run: |
          url=$(./ci/ci-pg.sh start postgres test)
          echo "DATABASE_URL=$url" >> "$GITHUB_ENV"
      - run: cargo test --locked
      - name: Stop Postgres
        if: always()
        run: ./ci/ci-pg.sh stop
```

It sets `dynamic_shared_memory_type=mmap`, so Postgres keeps its shared memory segments in files inside its data folder. Nothing in `/dev/shm` belongs to it, so no other job's cleanup can delete them while tests run. That setting is what made it hold up on a busy machine.

### Send jobs back to GitHub with one variable

When the machine is down or busy, you want jobs to run on GitHub-hosted runners without editing every workflow. Read the runner list from a repository variable, with your own runners as the default:

```yaml
    runs-on: ${{ fromJSON(vars.CI_RUNNER || '["self-hosted","my-ci"]') }}
```

To move a repository's jobs to GitHub, set the repository variable `CI_RUNNER` to `"ubuntu-24.04"`, with the quotes, because the value is parsed as JSON. Delete the variable to come back. On GitHub's Free plan, organization variables don't reach the jobs of private repositories, so set it on each repository. On a Team plan one organization variable works for all of them.

The switch only helps if every step runs on both kinds of runner. Use `ci-pg.sh` in place of `pg-throwaway`, and guard the steps that only make sense on your own runners, such as linking `target/` into the tool cache:

```yaml
      - name: Keep target/ between jobs on this runner
        if: runner.environment == 'self-hosted'
        run: |
          mkdir -p "$RUNNER_TOOL_CACHE/cargo-target/my-project"
          rm -rf target
          ln -s "$RUNNER_TOOL_CACHE/cargo-target/my-project" target
```

### The runners keep their files between jobs

These runners are persistent. The work folder survives from one job to the next, which is why build output stays warm. `actions/checkout` cleans the checkout itself, but it leaves alone anything a workflow wrote outside it, such as a folder copied into the workspace root. On the next run `cp -r site out` finds `out` already there and copies into it, so you get `out/site`, and the folders nest a level deeper on every run. Remove such a folder before you copy into it:

```yaml
      - run: |
          rm -rf "$RUNNER_WORKSPACE/out"
          cp -r site "$RUNNER_WORKSPACE/out"
```

Anything a job leaves in the runner's home or tool cache is also there for the next job, from any repository the runner group allows. That's one more reason to keep these runners to private repositories you trust.

### Bun

Bun works well here. Install it with `oven-sh/setup-bun@v2` and pin its version with `bun-version`, so every runner uses the same one. Two things catch you out on a machine without Node:

- Run wrangler as `bun x --bun wrangler@<version>`. Without `--bun`, wrangler starts through its Node shebang and fails.
- `bun test` treats a bare argument as a name filter. Pass test files as paths that start with `./`, such as `bun test ./test/api.test.ts`.

### Chrome for browser tests

Install `google-chrome-stable` system-wide, since jobs can't install packages. The runner units set `NoNewPrivileges` and `RestrictNamespaces`, so Chrome can't build its own sandbox. Start it with `--no-sandbox` in CI. The runner unit is the sandbox there.

If the machine's usual package mirror doesn't answer, you can install from a throwaway apt source without touching the machine's apt settings. The three `-o` options make apt read its sources and package lists from a scratch folder only:

```bash
d=$(mktemp -d); mkdir -p "$d/lists/partial"
codename=$(. /etc/os-release && echo "$VERSION_CODENAME")
mirror=https://mirror.example.org/ubuntu   # any Ubuntu mirror that answers
for suite in "$codename" "$codename-updates" "$codename-security"; do
  echo "deb $mirror $suite main universe"
done > "$d/mirror.list"
opts=(-o Dir::Etc::sourcelist=/dev/null -o Dir::Etc::sourceparts="$d" -o Dir::State::Lists="$d/lists")
apt-get "${opts[@]}" update
curl -fsSLo "$d/chrome.deb" https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb
apt-get "${opts[@]}" install -y "$d/chrome.deb"
rm -rf "$d"
```

The Chrome package adds its own apt source for updates. Remove it if the machine shouldn't reach Google's repository.

### Testing by hand as the CI user

A shell from `sudo -u ci-runner-1` runs outside the runner slice. The fence lets the CI user's loopback traffic reach only sockets inside the slice, so a test that starts its own server fails in that shell and passes in a real job. Run hand tests inside the slice:

```bash
sudo systemd-run --wait --pipe --uid=ci-runner-1 --gid=ci-runner --slice=ci-runners.slice \
  --setenv=HOME=/srv/ci-runners/home/runner-1 --working-directory=/srv/ci-runners/home/runner-1 \
  bash -c 'cd my-project && cargo test'
```

This shell still lacks the runner's `.env`, so set `CI_PG_PORT` yourself if the test uses `pg-throwaway`. It uses runner 1's HOME, so stop that runner first if a job might be running there.

## Traps we hit

The runner takes each job's PATH from the `.path` file that `config.sh` writes, which holds the PATH of the shell that ran it. Under `sudo` that is sudo's short default, so tools in the CI user's home were missing from jobs. `install.sh` writes `.path` itself after `config.sh`.

Job hooks must end in `.sh`, `.ps1` or `.js`. A hook named `job-hook` fails every job at "Set up runner" with "is not a valid path to a script".

The `runner` context, such as `${{ runner.tool_cache }}`, isn't available in a job's `env:` block, and the workflow fails to start with no jobs and no log. Set those values in a step with `$GITHUB_ENV`.

A firewall rule that rejects the CI user's loopback traffic also rejects the replies Postgres sends to its own client, because those go to the client's random port. The job then hangs until it times out. The `ct state established,related accept` line in the fence fixes that.

Tests that start their own server on a random loopback port were refused by a fence that allowed only the Postgres ports. The fence now marks the CI user's other loopback packets and lets them through only when the receiving socket belongs to the runner slice, so a test can reach its own server and nothing else on the machine. This needs a kernel with the nftables `socket cgroupv2` match, which Linux 5.13 and later have.

The first version of this installer could not load its fence on a fresh machine. It failed with "cgroupv2 path fails" for two reasons. A dash in a slice name means nesting, so systemd puts `ci-runners.slice` inside `ci.slice`, and the rule has to name `level 2 "ci.slice/ci-runners.slice"`. And systemd creates a slice's cgroup only while a process runs in it, so before any runner starts there is nothing to name. The runners require the fence, so they failed closed and never started.

The installer now runs `ci-runners-anchor.service`, which is one sleeping process in the slice. It makes the cgroup exist before the fence loads. nft resolves the cgroup to its id when the rules load, and the anchor keeps that id valid while runners restart. The fence reloads whenever the anchor restarts. Without an anchor, a fence that loaded fine can fail after a reboot.

Two fences on one machine must use different packet marks. Every nftables table sees every packet, and an accept in one table doesn't stop another table's reject. When a second install reused the first one's mark, each fence rejected the other's marked loopback packets, so both runner groups lost access to their own test servers. The mark is now `FENCE_MARK`, by default derived from the CI user's uid, and the installer refuses a mark another table already uses. Run one install of this script per machine, because its table, slice and unit names are fixed. The mark keeps it apart from other tools' fences. When you add any other tool that marks packets on the machine, give it its own mark too. On ours a clash made one group's fence reject the other group's loopback traffic for several minutes.

Ubuntu's `nftables.service` starts with `flush ruleset`, which deletes every table, this fence included. The fence loads after that service and reloads whenever it restarts, and the runners stop while the fence is down.

All runners once shared the machine's `/dev/shm`, because `PrivateDevices` keeps it shared. The job hook deleted every file the CI user owned there, so a job starting on one runner deleted the Postgres of a job still running on another. That job failed mid-test with "could not open file", "could not open shared memory segment" or "Connection refused". Each runner now gets its own `/dev/shm` of `SHM_SIZE`, and the hook removes only files named with its own `CI_PG_PORT`.

All runners once shared one HOME, `$ROOT/home`. Actions that install into HOME clear their folder at the start of each job, so two jobs that started together on two runners broke each other. `pnpm/action-setup` clears `~/setup-pnpm` on every run. On a TypeScript repository with two runners, the job that started second deleted the first job's folder: one job failed with "process.cwd failed ... uv_cwd" and another with "ENOTEMPTY: directory not empty, rmdir '.../home/setup-pnpm'". The old workflow failed this way whenever two of its jobs started within a few seconds. Each runner now gets its own HOME, `$ROOT/home/runner-N`, and its own `.path` entry for `~/.cargo/bin`. It still pays to point such actions at the tool cache (`dest: ${{ runner.tool_cache }}/setup-pnpm`), which keeps them per runner on any host.

Running `install.sh` again on a machine with the old shared HOME moves each runner to its own HOME and leaves `$ROOT/home` in place. Anything jobs kept there, such as pnpm, npm or pip caches, a Playwright browser or a toolchain in `~/.cargo`, is not copied, so each runner fills its own again on its first job. Delete the old files in `$ROOT/home` once the runners are warm. Tool caches under each runner's `_work/_tool` are unchanged.

A self-hosted runner keeps its workspace between jobs, including the repository's `.git` folder. A job that runs `git worktree add` must run `git worktree prune` first, or the second run on that runner fails because the worktree from the first run is still registered.

Tools that start one worker per CPU count every CPU on the machine, because Node's `os.availableParallelism()` and `nproc` ignore the slice's `CPU_QUOTA`. On an 88-core machine with a 24-CPU slice, vitest started 87 workers and six tests hit their 5-second timeout. A Next.js build there collected page data with 87 workers and took about 10 minutes on that step. Set the worker count from the quota with [`scripts/cpu-quota.sh`](../cpu-quota.sh). With vitest at `--maxWorkers=20` the timeouts stopped. For Next.js, set `experimental.cpus` in `next.config` from the same number.

Each runner keeps its own build caches, so the first run on each of N runners is cold. Expect N slow runs before the warm time shows. Our Rust gate took 115 to 120 seconds cold and 54 seconds warm, against about 6 minutes on GitHub-hosted runners.

Our first timing run reused one Postgres across runs. A test that checks a requeued task runs again failed on the second run, because the first run's rows were still there. Give every job its own database.

## Measure on the target machine first

Time the real steps on the machine before moving a workflow. The server we use has more cores than a GitHub-hosted runner, and older ones. Our Rust and Python jobs got 1.2 to 6 times faster. A TypeScript build got slower there, 40 to 47 seconds against 25 to 27 on GitHub-hosted runners, because the build runs mostly on one thread and each of the server's cores is slower. `scripts/ab.sh` does the comparison.

## Keep it to private repositories

Runners registered at the org level can take jobs from any repository the runner group allows. Allow private repositories only, keep public ones on GitHub-hosted runners, and never let a pull request from a fork run here (checklist item 11). The fence and sandbox limit what a job can reach, and a job can still use the CPU, memory and network the slice gives it.
