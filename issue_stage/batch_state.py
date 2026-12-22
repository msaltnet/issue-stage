"""One durable batch per locked directory. Serialize claims and writer checkpoints."""

import re
from threading import Lock

from .recovery import digest, save_state
from .snapshot import load_json, mapping, require, string


class BatchState:
    def __init__(self, directory, fd, run_id, initial, fail_issue, local_remote=False, claim_namespace=None):
        self.path = directory / "batch.json"
        self.fd = fd
        self.durable = run_id is not None
        self.entries = {}
        self.lock = Lock()
        require(not local_remote or self.durable, "local remote requires batch ID")
        require(claim_namespace is None or self.durable, "shared claims require batch ID")
        marker = directory / "batch-required"
        require(not marker.is_symlink() and not self.path.is_symlink(), "batch state paths")
        if marker.exists() or self.path.exists():
            require(self.durable and marker.is_file() and self.path.is_file(), "incomplete batch state")
        if not self.durable:
            return

        string(run_id, "batch ID", re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}"))
        self.binding = digest([2 if local_remote else 1, run_id, initial, fail_issue])
        if claim_namespace is not None:
            self.binding = digest([self.binding, claim_namespace])
        if not marker.exists():
            save_state(marker, fd, {"binding": self.binding})
            self.save()
            return

        require(load_json(marker) == {"binding": self.binding}, "batch input changed")
        data = mapping(load_json(self.path), "batch state")
        entries = mapping(data.get("entries"), "batch entries")
        require(data.get("checksum") == digest([self.binding, entries]), "batch checksum")
        require(set(entries) <= {item["issue"] for item in initial["run_plans"]}, "batch issues")
        self.entries = entries

    def save(self):
        if self.durable:
            save_state(self.path, self.fd, {
                "entries": self.entries, "checksum": digest([self.binding, self.entries]),
            })

    def record(self, result):
        with self.lock:
            self.entries[result["issue"]] = result
            self.save()
