"""One-shot Issue claims on a trusted filesystem shared by pilot runners."""

from functools import partial
from hashlib import sha256
import os
import secrets

from .recovery import digest
from .snapshot import require


def namespace(directory):
    if directory is None:
        return None
    require(directory.is_dir() and not directory.is_symlink(), "existing shared claim directory")
    return str(directory.resolve())


def acquire(directory, issue, binding, refresh):
    """Return a guard and claim fingerprint only to the process that created this Issue's file."""
    key = digest(issue)
    # Independent attempts with identical Run IDs must still have distinct owners.
    token = digest([binding, issue, secrets.token_hex(16)]).encode("ascii")
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            claim = os.open(key, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=fd)
        except FileExistsError:
            return None
        with os.fdopen(claim, "wb") as stream:
            stream.write(token)
            stream.flush()
            os.fsync(stream.fileno())
        os.fsync(fd)
    finally:
        os.close(fd)
    return partial(owned, directory / key, token, refresh), sha256(token).hexdigest()


def owned(path, token, refresh):
    try:
        return (refresh() and path.is_file() and not path.is_symlink()
                and path.read_bytes() == token)
    except OSError:
        return False
