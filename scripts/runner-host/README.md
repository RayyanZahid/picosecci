# runner-host

This installs several GitHub Actions runners on one Linux machine that also does other work. Each runner is a systemd service that restarts itself, and all of them share one CPU and memory cap. The user they run as can reach the internet and nothing else on the machine or its private network. Each job can start its own empty Postgres in about a second, and the database is deleted when the job ends.

We use it to run a Rust project's gate, which tests against Postgres, on a shared server. The gate went from about 380 seconds on GitHub-hosted runners to about 60 seconds, mostly because the build output stays on the runner between jobs.

## Install

You need root on a systemd machine with nftables, and the Postgres server package if your jobs use `pg-throwaway`. Get a registration token from your org's or repository's runner settings, then run:

```bash
sudo RUNNER_URL=https://github.com/my-org RUNNER_LABELS=my-ci RUNNERS=4 \
  HIDE_PATHS="/var/lib/postgresql /srv/other-app" \
  bash scripts/runner-host/install.sh <<< "$REGISTRATION_TOKEN"
```

The header of `install.sh` lists every setting. Put the data of other services on the machine in `HIDE_PATHS`, so a job can't read it even when the files would allow it. Check the runners afterwards with `systemctl status 'ci-runner@*'` and on the runners page in GitHub.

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

Postgres runs from `/dev/shm` with fsync off on port `CI_PG_PORT`, which is different for each runner. Assigning the URL to a variable first makes the step fail when Postgres doesn't start, instead of passing an empty URL on.

## Traps we hit

The runner takes each job's PATH from the `.path` file that `config.sh` writes, which holds the PATH of the shell that ran it. Under `sudo` that is sudo's short default, so tools in the CI user's home were missing from jobs. `install.sh` writes `.path` itself after `config.sh`.

Job hooks must end in `.sh`, `.ps1` or `.js`. A hook named `job-hook` fails every job at "Set up runner" with "is not a valid path to a script".

The `runner` context, such as `${{ runner.tool_cache }}`, isn't available in a job's `env:` block, and the workflow fails to start with no jobs and no log. Set those values in a step with `$GITHUB_ENV`.

A firewall rule that rejects the CI user's loopback traffic also rejects the replies Postgres sends to its own client, because those go to the client's random port. The job then hangs until it times out. The `ct state established,related accept` line in the fence fixes that.

Tests that start their own server on a random loopback port were refused by a fence that allowed only the Postgres ports. The fence now marks the CI user's other loopback packets and lets them through only when the receiving socket belongs to the runner slice, so a test can reach its own server and nothing else on the machine. This needs a kernel with the nftables `socket cgroupv2` match, which Linux 5.13 and later have.

The first version of this installer could not load its fence on a fresh machine. It failed with "cgroupv2 path fails" for two reasons. A dash in a slice name means nesting, so systemd puts `ci-runners.slice` inside `ci.slice`, and the rule has to name `level 2 "ci.slice/ci-runners.slice"`. And systemd creates a slice's cgroup only while a process runs in it, so before any runner starts there is nothing to name. The runners require the fence, so they failed closed and never started.

The installer now runs `ci-runners-anchor.service`, which is one sleeping process in the slice. It makes the cgroup exist before the fence loads. nft resolves the cgroup to its id when the rules load, and the anchor keeps that id valid while runners restart. The fence reloads whenever the anchor restarts. Without an anchor, a fence that loaded fine can fail after a reboot.

Two fences on one machine must use different packet marks. Every nftables table sees every packet, and an accept in one table doesn't stop another table's reject. When a second install reused the first one's mark, each fence rejected the other's marked loopback packets, so both runner groups lost access to their own test servers. The mark is now `FENCE_MARK`, by default derived from the CI user's uid, and the installer refuses a mark another table already uses. Run one install of this script per machine, because its table, slice and unit names are fixed. The mark keeps it apart from other tools' fences.

Ubuntu's `nftables.service` starts with `flush ruleset`, which deletes every table, this fence included. The fence loads after that service and reloads whenever it restarts, and the runners stop while the fence is down.

Our first timing run reused one Postgres across runs. A test that checks a requeued task runs again failed on the second run, because the first run's rows were still there. Give every job its own database.

## Measure on the target machine first

Time the real steps on the machine before moving a workflow. The server we use has more cores than a GitHub-hosted runner, and older ones. Our Rust and Python jobs got 1.2 to 6 times faster. A TypeScript build got slower there, so that job saved only 20 to 40 seconds. `scripts/ab.sh` does the comparison.

## Keep it to private repositories

Runners registered at the org level can take jobs from any repository the runner group allows. Allow private repositories only, keep public ones on GitHub-hosted runners, and never let a pull request from a fork run here (checklist item 11). The fence and sandbox limit what a job can reach, and a job can still use the CPU, memory and network the slice gives it.
