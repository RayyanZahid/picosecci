#!/usr/bin/env python3
"""stall_check.py: say when a GitHub Actions job waits on self-hosted runners that are not taking it.

A self-hosted runner whose listener has lost its connection to GitHub can still show as online and
idle while jobs for its label sit queued. Run this every minute (systemd/ has a service and a timer).
It reads GitHub with GET requests only and appends lines to a log. It restarts nothing; the restart
command it suggests is for a person to run.

One line goes to the log per event:
  STALL        a job has waited STALL_WAIT_S seconds while a labelled runner is online and not busy
  OFFLINE      a job has waited STALL_WAIT_S seconds with every labelled runner offline
  LABEL        no runner carries the label, so no job for it can start
  READ_FAILED  three reads in a row failed, so this check cannot see the queue
  CLEARED      the last STALL, OFFLINE, LABEL or READ_FAILED has ended

Settings, from the environment:
  STALL_ORG            the organization or user that owns the repository (required)
  STALL_REPO           the repository name, without the owner (required)
  STALL_LABEL          the runner label to watch (required)
  STALL_RUNNER_SCOPE   org (runners registered to the organization, the default) or repo
  STALL_WAIT_S         seconds a job may wait before a STALL or OFFLINE line (default 300)
  STALL_UNIT           the runner's systemd unit name, with {org}, {repo} and {runner} filled in
                       (default actions.runner.{org}.{runner}.service, what the runner's svc.sh
                       names an organization runner; a repository runner is
                       actions.runner.{org}-{repo}.{runner}.service)
  STALL_TOKEN_FILE     a file holding a read-only token (default $CREDENTIALS_DIRECTORY/gh-token,
                       which systemd's LoadCredential provides)
  STALL_STATE          the state file (required)
  STALL_LOG            the log file (required)
  STALL_API            the API base (default https://api.github.com)

The token is read from its file, sent only in the Authorization header, and never printed or logged.
Exit code 0, or 1 while reads are failing.
"""
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

READ_FAILS = 3
NAME = re.compile(r"^[A-Za-z0-9_.-]+$")


class ReadFailed(Exception):
    pass


class Config:
    def __init__(self, org, repo, label, scope="org", wait_s=300, unit="actions.runner.{org}.{runner}.service"):
        for what, value in (("STALL_ORG", org), ("STALL_REPO", repo), ("STALL_LABEL", label)):
            if not value or not NAME.match(value):
                raise ValueError(f"{what} must be set, using letters, digits, dot, dash and underscore only")
        if scope not in ("org", "repo"):
            raise ValueError("STALL_RUNNER_SCOPE must be org or repo")
        self.org, self.repo, self.label, self.scope = org, repo, label, scope
        self.wait_s = int(wait_s)
        self.unit = unit

    @classmethod
    def from_env(cls, env):
        return cls(
            env.get("STALL_ORG", ""),
            env.get("STALL_REPO", ""),
            env.get("STALL_LABEL", ""),
            env.get("STALL_RUNNER_SCOPE") or "org",
            env.get("STALL_WAIT_S") or 300,
            env.get("STALL_UNIT") or "actions.runner.{org}.{runner}.service",
        )

    @property
    def full_repo(self):
        return f"{self.org}/{self.repo}"

    def runners_path(self):
        if self.scope == "repo":
            return f"/repos/{self.full_repo}/actions/runners?per_page=100"
        return f"/orgs/{self.org}/actions/runners?per_page=100"

    def runs_path(self, status):
        return f"/repos/{self.full_repo}/actions/runs?status={status}&per_page=100"

    def jobs_path(self, run_id):
        return f"/repos/{self.full_repo}/actions/runs/{int(run_id)}/jobs?filter=latest&per_page=100"


def plain(value):
    """A name from GitHub, reduced to a short plain token, so a log line cannot be forged or carry much."""
    return re.sub(r"[^A-Za-z0-9_.:-]", "_", str(value))[:60] or "?"


def seconds(stamp):
    return datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()


def http_get(base, token):
    def get(path):
        request = urllib.request.Request(base + path, method="GET", headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "picosecci-stall-check",
        })
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return json.load(response)
        except (urllib.error.URLError, OSError, ValueError) as e:
            # Only the kind of failure: an exception's text is never logged.
            raise ReadFailed(type(e).__name__) from None
    return get


def queued_jobs(cfg, get):
    """Queued jobs for the label. A run that has started some jobs is in_progress while others wait,
    so both kinds of run are read."""
    jobs, seen = [], set()
    for status in ("queued", "in_progress"):
        for run in get(cfg.runs_path(status))["workflow_runs"]:
            run_id = int(run["id"])
            if run_id in seen:
                continue
            seen.add(run_id)
            for job in get(cfg.jobs_path(run_id))["jobs"]:
                if job.get("status") == "queued" and cfg.label in job.get("labels", []):
                    jobs.append(job)
    return jobs


def advice(cfg, runner):
    unit = cfg.unit.format(org=cfg.org, repo=cfg.repo, runner=plain(runner))
    return f"restart=sudo systemctl restart {unit} undo=sudo systemctl start {unit} (if it stays down)"


def check(cfg, now, state, get):
    """One tick. Returns the new state and the lines to log."""
    lines = []
    try:
        runners = get(cfg.runners_path())["runners"]
        labelled = [r for r in runners if cfg.label in [x.get("name") for x in r.get("labels", [])]]
        jobs = queued_jobs(cfg, get) if labelled else []
    except (ReadFailed, KeyError, TypeError, ValueError):
        fails = state.get("fails", 0) + 1
        new = {**state, "fails": fails}
        if fails == READ_FAILS and state.get("open") != "READ_FAILED":
            new["open"] = "READ_FAILED"
            lines.append(f"READ_FAILED {fails} reads in a row failed, so this check cannot see the queue")
        return new, lines

    new = {"since": state.get("since"), "kind": state.get("kind"), "open": state.get("open")}
    online = [r for r in labelled if r.get("status") == "online"]
    idle = [r for r in online if not r.get("busy")]
    # The runner a line names: an idle one for a stall, since that is the one not taking work.
    named = (idle or labelled or [{}])[0]
    if not labelled:
        kind = "LABEL"
    elif not jobs:
        kind = None
    elif not online:
        kind = "OFFLINE"
    elif idle:
        kind = "STALL"
    else:
        kind = None

    if kind != new["kind"]:
        new["kind"], new["since"] = kind, now
    waited = now - new["since"] if kind else 0

    if new["open"] == "READ_FAILED":
        lines.append("CLEARED READ_FAILED")
        new["open"] = None

    label = plain(cfg.label)
    if kind == "LABEL" and new["open"] != "LABEL":
        new["open"] = "LABEL"
        lines.append(f"LABEL the {label} label is on no runner, so no {label} job can start")
    elif kind in ("STALL", "OFFLINE") and waited >= cfg.wait_s and new["open"] != kind:
        new["open"] = kind
        job = min(jobs, key=lambda j: j["created_at"])
        state_text = "idle" if kind == "STALL" else "offline"
        lines.append(
            f"{kind} label={label} job={plain(job.get('name'))} run={int(job['run_id'])} "
            f"queued_s={int(now - seconds(job['created_at']))} runner={plain(named.get('name'))} "
            f"{state_text}_s={int(waited)} jobs_queued={len(jobs)} {advice(cfg, named.get('name'))}"
        )
    elif not kind and new["open"]:
        lines.append(f"CLEARED {new['open']}")
        new["open"] = None
    return new, lines


def main():
    env = os.environ
    try:
        cfg = Config.from_env(env)
    except ValueError as e:
        print(f"stall_check: {e}", file=sys.stderr)
        return 2
    token_file = env.get("STALL_TOKEN_FILE") or os.path.join(env.get("CREDENTIALS_DIRECTORY", ""), "gh-token")
    state_file = env["STALL_STATE"]
    log_file = env["STALL_LOG"]
    with open(token_file, encoding="utf-8") as f:
        token = f.read().strip()
    try:
        with open(state_file, encoding="utf-8") as f:
            state = json.load(f)
    except (OSError, ValueError):
        state = {}
    now = time.time()
    state, lines = check(cfg, now, state, http_get(env.get("STALL_API", "https://api.github.com"), token))
    with open(log_file, "a", encoding="utf-8") as f:
        for line in lines:
            f.write(f"{datetime.fromtimestamp(now, timezone.utc):%Y-%m-%dT%H:%M:%SZ} {line}\n")
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(state_file) or ".")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(tmp, state_file)
    return 0 if not state.get("fails") else 1


if __name__ == "__main__":
    sys.exit(main())
