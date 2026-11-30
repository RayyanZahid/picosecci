# stall-check

Tells you when GitHub Actions jobs wait on self-hosted runners that are not picking them up. A runner whose listener has lost its connection to GitHub can still show as online and idle while jobs for its label sit queued for hours. This check notices that within a few minutes and writes one line to a log, with the runner's name and the command that restarts it.

It only reads. Every request is a GET, the token comes from a file, and the token is sent only in the `Authorization` header and never printed or logged. It restarts nothing. The restart command in each line is for a person or another tool to run.

## What it writes

One line per event, each with a UTC timestamp:

| line | meaning |
|---|---|
| `STALL` | a job for the label has waited `STALL_WAIT_S` seconds (default 300) while a labelled runner is online and idle |
| `OFFLINE` | a job has waited that long and every labelled runner is offline |
| `LABEL` | no runner carries the label, so no job for it can start |
| `READ_FAILED` | three reads in a row failed, so the check cannot see the queue |
| `CLEARED` | the last of the above has ended |

A runner that is busy is never a stall; the job is just waiting its turn. Any number of runners may carry the label. A STALL line names an idle one.

Example:

```
2027-01-15T08:05:00Z STALL label=fast-ci job=test run=7 queued_s=300 runner=runner-b idle_s=300 jobs_queued=1 restart=sudo systemctl restart actions.runner.example-org.runner-b.service undo=sudo systemctl start actions.runner.example-org.runner-b.service (if it stays down)
```

## Settings

All come from the environment.

| variable | default | meaning |
|---|---|---|
| `STALL_ORG` | required | the owner of the repository |
| `STALL_REPO` | required | the repository name, without the owner |
| `STALL_LABEL` | required | the runner label to watch |
| `STALL_RUNNER_SCOPE` | `org` | `org` for runners registered to the organization, `repo` for runners registered to the repository |
| `STALL_WAIT_S` | `300` | how long a job may wait before a line |
| `STALL_UNIT` | `actions.runner.{org}.{runner}.service` | the runner's systemd unit in the restart advice; a repository runner's is `actions.runner.{org}-{repo}.{runner}.service` |
| `STALL_TOKEN_FILE` | `$CREDENTIALS_DIRECTORY/gh-token` | the token file |
| `STALL_STATE` | required | a small JSON state file |
| `STALL_LOG` | required | the log file, appended to |
| `STALL_API` | `https://api.github.com` | the API base, for GitHub Enterprise Server |

## The token

Use a fine-grained personal access token or a GitHub App token with read access only. It needs "Actions: read" on the repository, and to list runners either "Self-hosted runners: read" on the organization (`org` scope) or "Administration: read" on the repository (`repo` scope). Give it nothing else.

## Install with systemd

1. Copy `stall_check.py` to `/usr/local/lib/picosecci-stall-check/`.
2. Copy the three files in `systemd/` to `/etc/systemd/system/` and set `STALL_ORG`, `STALL_REPO` and `STALL_LABEL` in the service.
3. Put the token at `/etc/picosecci-stall-check/gh-token`, owned by root, mode 600. The service reads it through `LoadCredential`, as a dynamic user, so the runner's own user (and every CI job) cannot read it.
4. Run `systemctl daemon-reload && systemctl enable --now picosecci-stall-check.timer`.
5. Read `/var/log/picosecci-stall-check/stall.log`, or point your alerting at it.

Watching several labels or repositories means one service per label, each with its own state and log file.

## Tests

```bash
python3 -I scripts/stall-check/test_stall_check.py
```

They need no network and no token: the logic tests use a fake GitHub, and the whole-script tests run it against a stub server on 127.0.0.1.

## Limits

- It reads the first 100 runners and the first 100 queued and in-progress runs. A larger organization needs paging added.
- It watches one repository and one label per process.
- The 5-minute default trades speed for quiet: a runner that takes a job within the wait never shows up.
