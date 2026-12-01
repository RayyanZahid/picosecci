# stall-check

Tells you when GitHub Actions jobs wait on self-hosted runners that are not picking them up. A runner whose listener has lost its connection to GitHub can still show as online and idle while jobs for its label sit queued for hours. This check notices that within a few minutes and writes one line to a log, with the runner's name and the command that restarts it.

It only reads GitHub. Every request is a GET, the token comes from a file, and the token is sent only in the `Authorization` header and never printed or logged. By default it restarts nothing, and the restart command in each line is for a person or another tool to run. Set `STALL_RESTART=1` and it restarts the stuck runner's systemd unit itself (see [Restarting on its own](#restarting-on-its-own)).

Each line goes to standard output, so under systemd it lands in the journal, and to `STALL_LOG` as well when that is set.

## What it writes

One line per event, each with a UTC timestamp:

| line | meaning |
|---|---|
| `STALL` | a job for the label has waited `STALL_WAIT_S` seconds (default 300) while a labelled runner is online and idle |
| `OFFLINE` | a job has waited that long and every labelled runner is offline |
| `LABEL` | no runner carries the label, so no job for it can start |
| `READ_FAILED` | three reads in a row failed, so the check cannot see the queue |
| `CLEARED` | the last of the above has ended |
| `RESTART` | with `STALL_RESTART=1`, the check restarted a runner's unit |
| `RESTART_FAILED` | the restart command failed |

A runner that is busy is never a stall; the job is just waiting its turn. Any number of runners may carry the label. A job only counts a runner that carries every label in its `runs-on`, so a job pinned to one runner is not called a stall because a different runner sits idle. A STALL line names an idle runner that could take the job.

Example:

```
2027-01-15T08:05:00Z STALL label=fast-ci job=test run=7 repo=example-repo queued_s=300 runner=runner-b idle_s=300 jobs_queued=1 restart=sudo systemctl restart actions.runner.example-org.runner-b.service undo=sudo systemctl start actions.runner.example-org.runner-b.service (if it stays down)
```

## Settings

All come from the environment.

| variable | default | meaning |
|---|---|---|
| `STALL_ORG` | required | the owner of the repository |
| `STALL_REPO` | empty | the repository name, without the owner. Empty with the `org` scope watches every repository in the organization |
| `STALL_LABEL` | required | the runner label to watch |
| `STALL_RUNNER_SCOPE` | `org` | `org` for runners registered to the organization, `repo` for runners registered to the repository |
| `STALL_WAIT_S` | `300` | how long a job may wait before a line |
| `STALL_UNIT` | `actions.runner.{org}.{runner}.service` | the runner's systemd unit; a repository runner's is `actions.runner.{org}-{repo}.{runner}.service`. `{n}` is the number at the end of the runner's name, so runners `host-1` to `host-4` run as `ci-runner@{n}.service` |
| `STALL_RESTART` | `0` | `1` restarts the unit of a stalled or offline runner |
| `STALL_RESTART_RUNNERS` | required with restart | a regular expression the whole runner name must match before the check restarts it |
| `STALL_RESTART_COOLDOWN_S` | `600` | the least time between two restarts of one runner |
| `STALL_TOKEN_FILE` | `$CREDENTIALS_DIRECTORY/gh-token` | the token file |
| `STALL_STATE` | required | a small JSON state file |
| `STALL_LOG` | optional | a log file to append to as well as standard output |
| `STALL_API` | `https://api.github.com` | the API base, for GitHub Enterprise Server |

## The token

Use a fine-grained personal access token or a GitHub App token with read access only. It needs "Actions: read" on the repository (on every repository when `STALL_REPO` is empty, which also needs "Metadata: read" to list them), and to list runners either "Self-hosted runners: read" on the organization (`org` scope) or "Administration: read" on the repository (`repo` scope). Give it nothing else.

## Install with systemd

1. Copy `stall_check.py` to `/usr/local/lib/picosecci-stall-check/`.
2. Copy the three files in `systemd/` to `/etc/systemd/system/` and set `STALL_ORG`, `STALL_REPO` and `STALL_LABEL` in the service.
3. Put the token at `/etc/picosecci-stall-check/gh-token`, owned by root, mode 600. The service reads it through `LoadCredential`, as a dynamic user, so the runner's own user (and every CI job) cannot read it.
4. Run `systemctl daemon-reload && systemctl enable --now picosecci-stall-check.timer`.
5. Read `/var/log/picosecci-stall-check/stall.log`, or point your alerting at it.

Watching several labels or repositories means one service per label, each with its own state and log file.

## Restarting on its own

With `STALL_RESTART=1` the check runs `systemctl try-restart` on the unit of each runner that is idle while a job it could take has waited `STALL_WAIT_S`, or of each runner that fits the job when all of them are offline. `try-restart` leaves alone a unit someone stopped on purpose. Each runner is restarted at most once per `STALL_RESTART_COOLDOWN_S`, and only when its name matches `STALL_RESTART_RUNNERS`, so the check never touches runners on another machine that carry the same label. Every restart writes a `RESTART` or `RESTART_FAILED` line.

Restarting a unit needs root, so in this mode run the service as root: remove `DynamicUser=yes` and the `LogsDirectory` lines from the service, and keep the token in a root-only file read through `LoadCredential`. The check reads GitHub with GET only either way.

To prove it on a live machine without touching real CI, add a temporary label to one idle runner, stop its listener with `kill -STOP <pid of Runner.Listener>`, and push a job that asks for that label. The check should restart the unit about `STALL_WAIT_S` plus a minute later and the job should then run. Remove the label afterwards.

In one such test, GitHub first showed the frozen runner busy, because it had handed the job to the runner's session, and about a minute later showed it offline. It never showed it idle. That is why, when every repository is watched, a runner that is busy while no running job names it counts as stalled, and why the wait keeps counting when a STALL turns into an OFFLINE. Watching one repository, the check cannot tell such a runner from one busy with another repository's job, so it then waits for GitHub to show it offline.

## Tests

```bash
python3 -I scripts/stall-check/test_stall_check.py
```

They need no network and no token: the logic tests use a fake GitHub, and the whole-script tests run it against a stub server on 127.0.0.1.

## Limits

- It reads the first 100 runners, the first 100 repositories and the first 100 queued and in-progress runs of each. A larger organization needs paging added.
- It watches one label per process, in one repository or every repository of an organization.
- The 5-minute default trades speed for quiet: a runner that takes a job within the wait never shows up.
