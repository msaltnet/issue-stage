"""Local progress and log files. Written for people, never read back for decisions."""
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import sys
from threading import RLock
from time import time

LOG_BYTES = 10_000_000
RUN_BYTES = 5_000_000
KEEP_DAYS = 30


def stamp():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Journal:
    def __init__(self, root, name, session, token=""):
        self.name, self.session, self.token = name, session, token
        self.lock = RLock()
        self.issues = {}
        self.dir = self.fd = None
        self.warned = False
        self.cleaned = 0
        if root is not None:
            self.safely(self.open, Path(root))

    def open(self, root):
        root.mkdir(parents=True, mode=0o700, exist_ok=True)
        # Runners sharing a directory and a name still get separate files.
        for i in range(1, 65):
            path = root / (self.name if i == 1 else f"{self.name}-{i}")
            path.mkdir(mode=0o700, exist_ok=True)
            fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                os.close(fd)
                continue
            (path / "runs").mkdir(mode=0o700, exist_ok=True)
            self.name, self.dir, self.fd = path.name, path, fd
            return
        raise OSError("no free runner directory")

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.dir = self.fd = None

    def safely(self, action, *args):
        """Losing a log must never change what the runner does."""
        try:
            with self.lock:
                action(*args)
        except (OSError, ValueError) as error:
            if not self.warned:
                print(f"log write failed: {type(error).__name__}", file=sys.stderr, flush=True)
            self.warned = True

    def mask(self, text):
        return text.replace(self.token, "***") if self.token else text

    def append(self, path, text, limit):
        text = self.mask(text)
        if path.exists() and path.stat().st_size + len(text) > limit:
            os.replace(path, path.with_name(path.name + ".1"))
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", errors="replace") as file:
            file.write(text)

    def event(self, name, /, **fields):
        if self.dir:
            row = dict(time=stamp(), event=name, **fields)
            self.safely(self.append, self.dir / "runner.log",
                        json.dumps(row, ensure_ascii=False, default=str) + "\n", LOG_BYTES)

    def output(self, repo, number, run, title, text):
        if self.dir:
            name = re.sub(r"[^A-Za-z0-9_.-]", "_", f"{repo}-{number}-{run}") + ".log"
            self.safely(self.append, self.dir / "runs" / name,
                        f"=== {stamp()} {title}\n{text[-RUN_BYTES:]}\n", RUN_BYTES * 2)

    def issue(self, repo, number, **fields):
        with self.lock:
            key = f"{repo}#{number}"
            old = self.issues.get(key, {})
            changed = any(old.get(k) != v for k, v in fields.items() if k in ("stage", "status", "action"))
            row = {k: v for k, v in {**old, **fields}.items() if v is not None}
            row["since"] = stamp() if changed or not old else old["since"]
            self.issues[key] = row
        if changed or not old:
            self.event("issue", repo=repo, issue=int(number), **{k: v for k, v in fields.items() if v is not None})
        self.progress()

    def keep(self, repo, numbers):
        with self.lock:
            for key in list(self.issues):
                owner, _, number = key.rpartition("#")
                if owner == repo and number not in numbers:
                    del self.issues[key]

    def progress(self, **fields):
        if self.dir:
            self.safely(self.replace, fields)

    def replace(self, fields):
        self.summary = {**getattr(self, "summary", {}), **fields}
        row = dict(runner=self.name, session=self.session, pid=os.getpid(), updated_at=stamp(),
                   **self.summary, issues=self.issues)
        target = self.dir / "progress.json"
        temporary = self.dir / ".progress.tmp"
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(self.mask(json.dumps(row, ensure_ascii=False, indent=2, default=str)) + "\n")
        os.replace(temporary, target)

    def clean(self):
        if self.dir and time() - self.cleaned > 86400:
            self.cleaned = time()
            self.safely(self.expire)

    def expire(self):
        for path in (self.dir / "runs").iterdir():
            if path.is_file() and time() - path.stat().st_mtime > KEEP_DAYS * 86400:
                path.unlink()


def progress(root):
    """Every runner's last progress file, for the status command only."""
    rows = []
    for path in sorted(Path(root).glob("*/progress.json")):
        try:
            rows.append(json.loads(path.read_text()))
        except (OSError, ValueError):
            rows.append(dict(runner=path.parent.name, error="unreadable"))
    return rows
