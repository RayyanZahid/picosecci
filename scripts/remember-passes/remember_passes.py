#!/usr/bin/env python3
"""Run a list of tests, and skip each one that already passed on exactly the files it reads.

    remember_passes.py --store ~/.cache/passes --root . --salt "$(node --version)" \\
        --tests tests.txt --jobs 4 -- node {test}

Each test runs under strace, which records every file the test and its child processes look at below
--root, including files that were looked for and not found. When the test passes, that record is kept
with a sha256 of each file. On a later run the test is skipped only when every file in a record is
unchanged. A failure is never remembered.

--report-only runs every test and says which ones it would have skipped. It exits 1 when one of those
failed, so you can prove the recipe on your own suite before you let it skip anything.

Exit codes: 0 all passed or remembered, 1 a test failed or ran out of time (or a would-be skip failed), 2 bad usage.
"""
import argparse
import concurrent.futures
import fnmatch
import glob
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

FORMAT = 1
KEEP = 8  # records kept for each test, newest first
CALLS = (
    "open,openat,openat2,creat,execve,execveat,stat,lstat,newfstatat,statx,access,faccessat,"
    "faccessat2,readlink,readlinkat,chdir,fchdir,rename,renameat,renameat2,mkdir,mkdirat,"
    "link,linkat,symlink,symlinkat,unlink,unlinkat,rmdir,clone,clone3,fork,vfork,"
    "connect,sendto,sendmsg,sendmmsg"
)
STRING = r'"((?:[^"\\]|\\.)*)"(\.\.\.)?'
FD = r"(AT_FDCWD|\d+)(?:<((?:[^>\\]|\\.)*)>)?"
LINE = re.compile(r"^(\d+\.\d+) (\w+)\((.*)\)\s+=\s+(-?\d+|\?)(?:<((?:[^>\\]|\\.)*)>)?")
PATHS = re.compile(rf"(?:{FD},\s*)?{STRING}")
NETWORK = {"connect", "sendto", "sendmsg", "sendmmsg"}
FORKS = {"clone", "clone3", "fork", "vfork"}
RENAMES = {"rename", "renameat", "renameat2"}
LINKS = {"link", "linkat", "symlink", "symlinkat"}
REMOVES = {"unlink", "unlinkat", "rmdir"}
ESCAPES = {"n": 10, "t": 9, "r": 13, "v": 11, "f": 12, '"': 34, "\\": 92}


def unescape(text):
    """strace writes unusual bytes as C escapes: \\n, \\", \\303 or \\x3e."""
    out, i = bytearray(), 0
    while i < len(text):
        if text[i] != "\\":
            out += text[i].encode("utf-8", "surrogateescape")
            i += 1
            continue
        m = re.match(r"\\(?:x([0-9a-fA-F]{2})|([0-7]{1,3})|(.))", text[i:])
        if m[1]:
            out.append(int(m[1], 16))
        elif m[2]:
            out.append(int(m[2], 8) & 255)
        else:
            out.append(ESCAPES.get(m[3], ord(m[3]) & 255))
        i += m.end()
    return out.decode("utf-8", "surrogateescape")


class Trace:
    """What one test looked at. Anything unclear sets `unsure`, and then no record is kept."""

    def __init__(self, root, cwd):
        self.root, self.start = root, cwd
        self.seen, self.listed, self.wrote = set(), set(), set()
        self.found = set()  # looked at and there, before the test wrote it
        self.outside, self.unsure, self.lines = set(), None, 0

    def look(self, path, there, opened=False):
        path = os.path.normpath(path)
        if path == self.root or path.startswith(self.root + os.sep):
            self.seen.add(path)
            if there and path not in self.wrote:
                self.found.add(path)
            if there and opened:
                self.listed.add(path)

    def write(self, path):
        path = os.path.normpath(path)
        if path.startswith(self.root + os.sep):
            if path in self.found:
                self.unsure = f"it changed {os.path.relpath(path, self.root)}, which was there before"
            self.wrote.add(path)

    def remove(self, path):
        path = os.path.normpath(path)
        if path.startswith(self.root + os.sep) and not self.own(path):
            self.unsure = f"it removed {os.path.relpath(path, self.root)}, which was there before"

    def own(self, path):
        while len(path) > len(self.root):
            if path in self.wrote:
                return True
            path = os.path.dirname(path)
        return False

    def read(self, texts):
        """texts: {process id: its trace}. All calls are read in the order they began."""
        calls = []
        for pid, text in texts.items():
            for line in text.split("\n"):
                m = LINE.match(line)
                if m:
                    calls.append((float(m[1]), pid, m[2], m[3], m[4], m[5]))
        calls.sort(key=lambda c: c[0])
        self.lines = len(calls)
        folders = {}  # process id -> [its working folder]; threads share one list
        for at, pid, call, args, result, real in calls:
            if not folders:
                folders[pid] = [self.start]
            self.step(folders, pid, call, args, result, real)

    def step(self, folders, pid, call, args, result, real):
        good = not result.startswith("-") and result != "?"
        if call in NETWORK:
            return self.network(args)
        if call in FORKS:
            if good and pid in folders:
                folders[int(result)] = folders[pid] if "CLONE_FS" in args else list(folders[pid])
            return
        here = re.match(r"AT_FDCWD<((?:[^>\\]|\\.)*)>", args)
        if here:
            folders.setdefault(pid, [None])[0] = unescape(here[1])
        if call == "fchdir":
            m = re.match(r"\d+<((?:[^>\\]|\\.)*)>", args)
            if good:
                folders.setdefault(pid, [None])[0] = unescape(m[1]) if m else None
            return
        paths = []
        for p in PATHS.finditer(args.split(", [", 1)[0] if call.startswith("execve") else args):
            folder, name = p[2], unescape(p[3])
            if p[4]:
                self.unsure = "a path was too long to read"
            if call.startswith("symlink") and not paths:
                paths.append(None)  # the text of the link, not a file
                continue
            if not name.startswith("/"):
                base = unescape(folder) if folder else folders.get(pid, [None])[0] if p[1] in (None, "AT_FDCWD") else None
                if base is None:
                    self.unsure = "a relative path in an unknown folder"
                    continue
                name = os.path.join(base, name)
            paths.append(name)
            if call not in RENAMES and call not in LINKS:
                break  # only the first string of these calls is a path
        if not paths:
            return
        if call == "chdir":
            self.look(paths[0], good)
            if good:
                folders.setdefault(pid, [None])[0] = os.path.normpath(paths[0])
        elif call in RENAMES and good:
            self.remove(paths[0])
            self.write(paths[-1])
        elif call in LINKS and good:
            if paths[0]:
                self.look(paths[0], True)
            self.write(paths[-1])
        elif call in REMOVES and good:
            self.remove(paths[0])
        elif call.startswith("mkdir") and good:
            self.write(paths[0])
        elif good and (call == "creat" or re.search(r"\bO_TRUNC\b|\bO_CREAT\b.*\bO_EXCL\b", args)):
            self.write(paths[0])
        else:
            opened = call.startswith("open")
            for p in filter(None, paths):
                self.look(p, good, opened)
            if opened and good and real and real.startswith("/"):
                self.look(unescape(real), True, True)

    def network(self, args):
        for a in re.findall(r'inet_addr\("([^"]+)"\)', args):
            if not a.startswith("127.") and a != "0.0.0.0":
                self.outside.add(a)
        for a in re.findall(r'inet_pton\(AF_INET6, "([^"]+)"', args):
            if a not in ("::1", "::") and not a.startswith("::ffff:127."):
                self.outside.add(a)
        # A resolver on this machine asks others for the answer.
        if re.search(r"_port=htons\(53\)|systemd/resolve|systemd\.Resolve", args):
            self.outside.add("a name lookup")


def digest(path, listed, own=()):
    """One text for what is at path now. A folder that was opened counts its names, else only its presence.
    own: names in it that the test writes itself."""
    try:
        if os.path.islink(path):
            return "link " + os.readlink(path)
        if os.path.isdir(path):
            if not listed:
                return "folder"
            names = "\0".join(sorted(set(os.listdir(path)) - set(own)))
            return "names " + hashlib.sha256(names.encode("utf-8", "surrogateescape")).hexdigest()
        if not os.path.exists(path):
            return "missing"
        if not os.path.isfile(path):
            return "special"
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                h.update(block)
        return f"file {os.stat(path).st_mode & 0o111:o} {h.hexdigest()}"
    except OSError as e:
        return f"error {e.errno}"


class Store:
    def __init__(self, folder, root, command, salt, env, ignored):
        self.folder, self.root = folder, root
        base = [FORMAT, command, salt, sorted(ignored), {k: os.environ.get(k) for k in sorted(env)}]
        self.base = hashlib.sha256(json.dumps(base, sort_keys=True).encode()).hexdigest()
        self.now = {}  # one digest for each path in this run, since many tests share files
        os.makedirs(folder, exist_ok=True)

    def path(self, test):
        return os.path.join(self.folder, hashlib.sha256(f"{self.base}\0{test}".encode()).hexdigest() + ".json")

    def load(self, test):
        try:
            with open(self.path(test), encoding="utf-8") as f:
                d = json.load(f)
            return d["records"] if d["format"] == FORMAT and d["test"] == test else []
        except (OSError, ValueError, KeyError, TypeError):
            return []

    def current(self, rel, listed, own):
        k = (rel, listed, tuple(own))
        if k not in self.now:
            self.now[k] = digest(os.path.join(self.root, rel), listed, own)
        return self.now[k]

    def hit(self, test, max_age):
        for r in self.load(test):
            if not 0 <= time.time() - r["at"] <= max_age:
                continue
            if all(self.current(rel, listed, own) == want for rel, listed, own, want in r["files"]):
                return r
        return None

    def save(self, test, files, seconds):
        new = {"at": time.time(), "seconds": round(seconds, 2), "files": files}
        records = [new] + [r for r in self.load(test) if r["files"] != files]
        fd, tmp = tempfile.mkstemp(dir=self.folder)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"format": FORMAT, "test": test, "records": records[:KEEP]}, f)
        os.replace(tmp, self.path(test))


# The status goes to a file, because strace itself waits for every process the test leaves behind.
WRAP = 's=$1; shift; "$@"; echo $? >"$s.new"; mv "$s.new" "$s"'


def strace_options():
    text = subprocess.run(["strace", "--help"], capture_output=True, text=True).stdout
    return [o for o in ("--kill-on-exit", "--seccomp-bpf") if o in text]


def run(test, args, store):
    """Runs one test under strace. Returns passed (None when time ran out), seconds, output and why no record was kept, if none was."""
    command = [a.replace("{test}", test) for a in args.command]
    with tempfile.TemporaryDirectory(prefix="remember-") as tmp:
        prefix, status = os.path.join(tmp, "t"), os.path.join(tmp, "status")
        full = ["strace", "-f", "-ff", "-y", "-ttt", "-qq", "-s", "4096", *args.options, "-e", f"trace={CALLS}",
                "-e", "signal=none", "-o", prefix, "--", "sh", "-c", WRAP, "sh", status, *command]
        began, start = time.time(), time.monotonic()
        with tempfile.TemporaryFile() as out:
            # A file and not a pipe, so a server the test leaves behind can't hold this run open.
            p = subprocess.Popen(full, cwd=args.root, stdin=subprocess.DEVNULL, stdout=out,
                                 stderr=subprocess.STDOUT, start_new_session=True)
            while not os.path.exists(status) and p.poll() is None and time.monotonic() - start < args.timeout:
                time.sleep(0.02)
            code = None
            if os.path.exists(status):
                with open(status) as f:
                    code = int(f.read())
            elif p.poll() is not None:
                code = p.returncode or 1  # strace ended without the test's own status
            stop_group(p.pid)
            p.wait()
            out.seek(0)
            text = out.read().decode("utf-8", "replace")
        seconds = time.monotonic() - start
        if code is None:
            return None, seconds, text + f"\nstopped after {args.timeout} s", None
        if code:
            return False, seconds, text, None
        trace = Trace(store.root, store.root)
        texts = {}
        for f in glob.glob(glob.escape(prefix) + ".*"):
            with open(f, encoding="utf-8", errors="surrogateescape", newline="\n") as h:
                texts[int(f.rsplit(".", 1)[1])] = h.read()
        trace.read(texts)
    if not trace.lines:
        return True, seconds, text, "the trace was empty"
    if trace.unsure:
        return True, seconds, text, trace.unsure
    trace.outside = {a for a in trace.outside if not any(fnmatch.fnmatch(a, g) for g in args.ignore_address)}
    if trace.outside:
        return True, seconds, text, "it used the network: " + ", ".join(sorted(trace.outside)[:3])
    files = []
    for path in sorted(trace.seen):
        if trace.own(path):
            continue
        rel = os.path.relpath(path, store.root)
        own = sorted(os.path.basename(w) for w in trace.wrote if os.path.dirname(w) == path)
        listed = path in trace.listed
        now = digest(path, listed, own)
        if now.startswith(("error", "special")):
            return True, seconds, text, f"{rel} can't be read"
        # The change time can't be set back, unlike the modification time. 0.01 covers the kernel's clock step.
        if now.startswith("file") or (now.startswith("names") and not own):
            try:
                if os.stat(path).st_ctime >= began - 0.01:
                    return True, seconds, text, f"{rel} changed during the run"
            except OSError:
                return True, seconds, text, f"{rel} went away during the run"
        files.append([rel, listed, own, now])
    if not any(f[3].startswith("file") for f in files):
        return True, seconds, text, "it read no file below the root"
    store.save(test, files, seconds)
    return True, seconds, text, None


def stop_group(group):
    if group <= 1:
        return
    try:
        os.killpg(group, 9)
    except ProcessLookupError:
        pass


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--store", required=True, help="folder for the records; keep it between runs")
    parser.add_argument("--root", default=".", help="files below this folder are tracked (default .)")
    parser.add_argument("--salt", required=True, help="text for what is outside the root: tool versions, OS, dependencies")
    parser.add_argument("--env", action="append", default=[], help="name of a variable the tests depend on; repeatable")
    parser.add_argument("--always", action="append", default=[], help="glob of tests that always run; repeatable")
    parser.add_argument("--ignore-address", action="append", default=[],
                        help="glob of addresses whose use doesn't matter, such as a browser's own probe; repeatable")
    parser.add_argument("--max-age-hours", type=float, default=24, help="an older pass doesn't count (default 24)")
    parser.add_argument("--timeout", type=float, default=300, help="seconds for each test (default 300)")
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--report-only", action="store_true", help="run everything and check the would-be skips")
    parser.add_argument("--json", help="write the results to this file")
    parser.add_argument("--tests", required=True, help="file with one test on each line, or - for stdin")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="-- then the command, with {test} in it")
    args = parser.parse_args(argv)
    args.command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not any("{test}" in a for a in args.command):
        parser.error("the command needs {test}")
    if not shutil.which("strace"):
        parser.error("strace is not installed")
    args.options = strace_options()
    args.root = os.path.realpath(args.root)
    source = sys.stdin if args.tests == "-" else open(args.tests, encoding="utf-8")
    with source:
        tests = list(dict.fromkeys(line.strip() for line in source if line.strip()))
    if not tests:
        parser.error("the list of tests is empty")
    folder = os.path.realpath(args.store)
    if folder == args.root or folder.startswith(args.root + os.sep):
        parser.error("keep --store outside --root")
    store = Store(folder, args.root, shlex.join(args.command), args.salt, args.env, args.ignore_address)

    # Decided before any test runs, so a test that writes into the root can't change another one's answer.
    known = {t: None if any(fnmatch.fnmatch(t, g) for g in args.always)
             else store.hit(t, args.max_age_hours * 3600) for t in tests}
    todo = [t for t in tests if args.report_only or not known[t]]
    results = {t: {"result": "remembered", "saved": known[t]["seconds"]} for t in tests if t not in todo}
    with concurrent.futures.ThreadPoolExecutor(max(1, args.jobs)) as pool:
        for t, (passed, seconds, text, why) in zip(todo, pool.map(lambda t: run(t, args, store), todo)):
            results[t] = {"result": "timeout" if passed is None else "passed" if passed else "failed", "seconds": round(seconds, 2)}
            if known[t]:
                results[t]["would_skip"] = True
            if why:
                results[t]["not_remembered"] = why
            print(f"{results[t]['result']} {t} {seconds:.1f} s" + (f" (not remembered: {why})" if why else ""), flush=True)
            if not passed:
                print(text[-4000:], flush=True)

    count = lambda r: sum(v["result"] == r for v in results.values())
    line = f"{count('passed')} passed, {count('failed')} failed, {count('timeout')} out of time, {count('remembered')} remembered"
    saved = sum(v.get("saved", 0) for v in results.values())
    if saved:
        line += f", {saved:.0f} s of tests not repeated"
    wrong = [t for t, v in results.items() if v.get("would_skip") and v["result"] == "failed"]
    if args.report_only:
        would = sum(1 for v in results.values() if v.get("would_skip"))
        line += f"; report only: {would} would be skipped, {len(wrong)} of them failed"
        for t in wrong:
            print(f"WRONG SKIP {t}: it failed, and its record said nothing had changed")
    print("remember-passes: " + line)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=1)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(f"Tests: {line}\n")
    return 1 if count("failed") or count("timeout") else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
