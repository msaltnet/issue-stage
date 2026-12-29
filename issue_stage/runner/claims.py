"""One runner per Issue, using compare-and-swap updates of a Git ref in the target repository."""
import json
import secrets
import subprocess
from threading import RLock
from time import monotonic

from .workspace import Git
from ..recovery import encode

REFS = "refs/issue-stage/claims/"
LEASE = 600
RENEW = 120
MARGIN = 60


class Claims(Git):
    def __init__(self, config, project, root, token, session, name, now):
        super().__init__(config, project, root, token)
        self.session, self.name, self.now = session, name, now
        self.lock = RLock()
        self.root.mkdir(parents=True)
        self.git("init", "--bare", "--template=", "-q")
        self.tree = self.git("hash-object", "-w", "-t", "tree", "/dev/null").decode().strip()

    def read(self):
        """Current claims as {key: (sha, data)}. Unreadable data counts as expired."""
        with self.lock:
            self.git("fetch", "-q", "--prune", "--no-tags", self.origin,
                     f"+{REFS}*:refs/claims/*", auth=True)
            rows = {}
            for line in self.git("for-each-ref", "--format=%(refname) %(objectname) %(contents:subject)",
                                 "refs/claims/").decode().splitlines():
                ref, sha, text = (line.split(" ", 2) + [""])[:3]
                try:
                    data = json.loads(text)
                    data = data if type(data["expires"]) in (int, float) else dict(expires=0)
                except (ValueError, KeyError, TypeError):
                    data = dict(expires=0)
                rows[ref.removeprefix("refs/claims/")] = sha, data
            return rows

    def live(self, data):
        return data["expires"] > self.now()

    def swap(self, key, old, data):
        """Write or delete only if the ref still holds old. Returns (won, sha)."""
        ref = REFS + key
        with self.lock:
            sha = ""
            if data is not None:
                sha = self.git("commit-tree", self.tree, "-m", encode(data).decode("ascii")).decode().strip()
            try:
                self.git("push", "-q", f"--force-with-lease={ref}:{old}", self.origin, f"{sha}:{ref}", auth=True)
                return True, sha
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                # A rejected push and a lost response look alike. Only the ref can tell.
                current = self.read().get(key, ("", None))[0]
                return current == sha, sha

    def delete_branch(self, branch, sha):
        """Tidy up after a merge. Someone else may have deleted or moved it, which is fine."""
        ref = "refs/heads/" + branch
        with self.lock:
            try:
                self.git("push", "-q", f"--force-with-lease={ref}:{sha}", self.origin, ":" + ref, auth=True)
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                pass

    def acquire(self, key):
        old, data = self.read().get(key, ("", None))
        if data and self.live(data):
            return None
        fresh = dict(session=self.session, runner=self.name, nonce=secrets.token_hex(4), since=self.now(),
                     expires=self.now() + LEASE, stage="", head="", files=[], crashes=0)
        if data:
            # Until this owner starts the same step, remember who died in it.
            fresh.update({k: data[k] for k in ("stage", "head", "crashes") if k in data})
        won, sha = self.swap(key, old, fresh)
        return Lease(self, key, sha, fresh, data) if won else None


class Lease:
    def __init__(self, claims, key, sha, data, prior):
        self.claims, self.key, self.sha, self.data = claims, key, sha, data
        self.prior = (prior.get("stage"), prior.get("head"), prior.get("crashes", 0)) if prior else None
        self.lost = False
        self.retry = 0

    def alive(self):
        return not self.lost and self.claims.now() < self.data["expires"] - MARGIN

    def update(self, **fields):
        with self.claims.lock:
            data = dict(self.data, **fields, expires=self.claims.now() + LEASE)
            won, sha = self.claims.swap(self.key, self.sha, data)
            if won:
                self.sha, self.data = sha, data
            else:
                current = self.claims.read().get(self.key, ("", None))[0]
                self.lost = current != self.sha
            return won

    def keep(self):
        """Renew when due. A failed renewal is retried until the lease is no longer safe."""
        if self.alive() and self.claims.now() > self.data["expires"] - LEASE + RENEW and monotonic() > self.retry:
            self.retry = monotonic() + 15
            try:
                self.update()
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                pass
        return self.alive()

    def mark(self, stage, head, files):
        """Name the current step. Returns how often it has been cut short in a row."""
        crashes = 0
        if self.prior and self.prior[:2] == (stage, head):
            crashes = self.prior[2] + 1
        wanted = dict(stage=stage, head=head, files=sorted(files), crashes=crashes)
        if files and not self.data["files"]:
            # Writing starts now. Planning for a long time earns no priority.
            wanted["since"] = self.claims.now()
        if any(self.data.get(k) != v for k, v in wanted.items()):
            self.update(**wanted)
        return crashes

    def rivals(self, files):
        """Other Issues being written right now that touch the same files and started first."""
        mine = self.data["since"], self.data["nonce"]
        return [key for key, (_, data) in self.claims.read().items()
                if key != self.key and self.claims.live(data) and set(data.get("files", [])) & set(files)
                and (data.get("since", 0), data.get("nonce", "")) < mine]

    def release(self):
        try:
            self.claims.swap(self.key, self.sha, None)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            pass
        self.lost = True
