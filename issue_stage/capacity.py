"""Shared writer reservations and bounded verifier slots for the local M4 pilot."""

from collections import Counter
from contextlib import contextmanager
import fcntl
from hashlib import sha256
import os
from time import monotonic, sleep

from .claims import acquire
from .planner import admission
from .recovery import digest, save_state
from .snapshot import load_json, mapping, read_snapshot, require


@contextmanager
def slot(directory, name, count, deadline):
    """Close our copy on exit. A verifier child may still hold the same flock."""
    access = os.O_RDONLY if name == "verify" else os.O_RDWR
    while monotonic() < deadline:
        for index in range(count):
            path = directory / f"{name}-{index}.lock"
            fd = os.open(path, access | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            try:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    continue
                yield fd
                return
            finally:
                os.close(fd)
        sleep(0.01)
    require(False, "capacity lock timeout")


class SharedCapacity:
    def __init__(self, directory, snapshot, policy):
        self.directory = directory
        self.claim_digests = {}
        self.projects, self.issues, self.active = read_snapshot(snapshot, policy)
        self.limits = snapshot["capacity"]
        quotas = {repo: project["capacity"] for repo, project in self.projects.items()}
        self.binding = digest([policy, self.limits, quotas, self.active])
        self.path = directory / "capacity.json"

    @contextmanager
    def ledger(self):
        with slot(self.directory, "capacity", 1, monotonic() + 5):
            marker = self.directory / "capacity-required"
            fd = os.open(self.directory, os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                require(not marker.is_symlink() and not self.path.is_symlink(), "capacity paths")
                if not marker.exists() and not self.path.exists():
                    reservations = {}
                    yield reservations
                    save_state(marker, fd, {"binding": self.binding})
                    self.save(fd, reservations)
                    return
                require(marker.is_file() and self.path.is_file()
                        and load_json(marker) == {"binding": self.binding}, "capacity policy or state")
                data = mapping(load_json(self.path), "capacity state")
                reservations = mapping(data.get("reservations"), "reservations")
                before = digest([self.binding, reservations])
                require(data.get("checksum") == before, "capacity checksum")
                yield reservations
                if digest([self.binding, reservations]) != before:
                    self.save(fd, reservations)
            finally:
                os.close(fd)

    def save(self, fd, reservations):
        save_state(self.path, fd, {"reservations": reservations,
                                   "checksum": digest([self.binding, reservations])})

    def reserve(self, item, binding, refresh, batch=None):
        issue = item["issue"]
        repo = issue.split("#")[0]
        with self.ledger() as reservations:
            if (self.directory / digest(issue)).exists() or issue in reservations:
                return None, "CLAIMED_ELSEWHERE"
            occupied = self.active + list(reservations.values())
            rejected = admission(self.issues[issue], repo, self.projects[repo], self.limits, occupied,
                                 Counter(run["issue"].split("#")[0] for run in occupied),
                                 Counter(run["model"] for run in occupied))
            if rejected:
                return None, rejected[1]
            claim = acquire(self.directory, issue, binding, refresh)
            if claim is None:
                return None, "CLAIMED_ELSEWHERE"
            guard, fingerprint = claim
            self.claim_digests[issue] = fingerprint
            reservations[issue] = dict(issue=issue, branch=item["branch"], paths=item["allowed_paths"],
                                       model=item["model"], binding=binding, claim_digest=fingerprint)
            if batch is not None:
                # Persist local proof before publishing the shared reservation.
                batch.record(dict(issue=issue, status="RESERVED", checks={}, claim_digest=fingerprint))
                reservations[issue]["prestart"] = True
        return guard, None

    def start_writer(self, issue, batch):
        """Close the recovery window before the writer can be submitted."""
        with self.ledger() as reservations:
            owner = reservations.get(issue, {})
            require(owner.get("prestart") is True and owner.get("binding") == batch.binding
                    and owner.get("claim_digest") == self.claim_digests[issue],
                    "missing prestart reservation")
            batch.record(dict(issue=issue, status="UNKNOWN", checks={},
                              claim_digest=self.claim_digests[issue]))
            del owner["prestart"]

    def recover_reservations(self, reservations, batch, *, drained=False):
        """Called with both locks held, before admitting any new writer."""
        recovered = []
        for issue, entry in batch.entries.items():
            if issue not in reservations:
                continue
            if entry.get("status") == "RESERVED":
                if reservations[issue].get("prestart") is not True:
                    continue
            elif entry.get("status") == "UNKNOWN":
                # Only this supervisor knows which claims its own child inherited.
                if (not drained or "prestart" in reservations[issue]
                        or self.claim_digests.get(issue) != entry.get("claim_digest")):
                    continue
            elif entry.get("status") not in ("PASS", "FAIL"):
                continue
            fingerprint = entry.get("claim_digest")
            if not fingerprint:  # Older checkpoints cannot prove claim identity.
                continue
            owner = reservations[issue]
            path = self.directory / digest(issue)
            require(entry.get("issue") == owner.get("issue") == issue
                    and owner.get("binding") == batch.binding
                    and owner.get("claim_digest") == fingerprint
                    and not path.is_symlink() and path.is_file()
                    and sha256(path.read_bytes()).hexdigest() == fingerprint,
                    "reservation owner evidence")
            del reservations[issue]
            recovered.append(issue)
        return sorted(recovered)

    def release(self, issue, binding):
        with self.ledger() as reservations:
            require(issue in reservations and reservations[issue]["binding"] == binding,
                    "reservation owner")
            del reservations[issue]
