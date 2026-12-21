"""Write-ahead recovery for one locked, trusted local simulation directory."""

import hashlib
import json
import os
from pathlib import Path
import tempfile

from .snapshot import load_json, mapping, require


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii")


def digest(value):
    return hashlib.sha256(encode(value)).hexdigest()


def save_state(path, descriptor, state):
    with tempfile.NamedTemporaryFile(mode="wb", dir=path.parent, prefix=".state-",
                                     delete=False) as temporary:
        temporary_path = Path(temporary.name)
        try:
            temporary.write(encode(state) + b"\n")
            temporary.flush()
            os.fsync(temporary.fileno())
            os.replace(temporary_path, path)
            os.fsync(descriptor)
        finally:
            temporary_path.unlink(missing_ok=True)


def checkpoint(path, descriptor, record):
    # The first run has no state.json yet. Remember that losing the journal
    # must never make an interrupted writer look like a fresh installation.
    if record["phase"] == "WRITING":
        save_state(path.with_name("recovery-required"), descriptor, {"version": 1})
    save_state(path, descriptor, {"record": record, "checksum": digest(record)})


def resume(path, state, binding):
    """Recover a prepared run on either side of the atomic state replacement."""
    if not path.is_symlink() and not path.exists():
        marker = path.with_name("recovery-required")
        require(not marker.exists() and not marker.is_symlink() and "journal_version" not in state,
                "missing recovery journal")
        return None
    require(path.is_file() and not path.is_symlink(), "regular recovery journal")
    envelope = mapping(load_json(path), "recovery journal")
    record = mapping(envelope.get("record"), "recovery record")
    require(envelope.get("checksum") == digest(record), "recovery journal checksum")
    phase = record.get("phase")
    current = digest(state)
    if phase == "COMMITTED":
        require(current == record.get("after"), "published state readback")
        return None
    require(phase in ("WRITING", "PREPARED"), "recovery phase")
    require(record.get("binding") == binding, "unresolved run binding")
    require(phase == "PREPARED", "UNKNOWN writer outcome, manual readback required")
    require(current in (record.get("before"), record.get("after")), "publication state readback")
    return record
