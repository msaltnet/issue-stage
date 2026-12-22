"""Linux supervision for a dedicated, single-threaded pilot CLI."""
import ctypes
import os
import signal
import sys
from time import monotonic, sleep

from .snapshot import require


PR_SET_CHILD_SUBREAPER = 36
PR_GET_CHILD_SUBREAPER = 37
DRAIN_SECONDS = 30


def prepare():
    require(sys.platform == "linux" and signal.getsignal(signal.SIGCHLD) == signal.SIG_DFL,
            "Linux child supervision")
    require(len(os.listdir("/proc/self/task")) == 1, "single-threaded supervisor")
    try:
        os.waitid(os.P_ALL, 0, os.WEXITED | os.WNOHANG | os.WNOWAIT)
    except ChildProcessError:
        pass
    else:
        require(False, "dedicated supervisor")
    libc = ctypes.CDLL(None)
    enabled = ctypes.c_int()
    require(libc.prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) == 0
            and libc.prctl(PR_GET_CHILD_SUBREAPER, ctypes.byref(enabled), 0, 0, 0) == 0
            and enabled.value == 1, "child subreaper")


def supervise(operation):
    """Fork before creating any threads. Only ECHILD proves the tree drained."""
    pid = os.fork()
    if pid == 0:
        try:
            operation()
        except BaseException:
            os._exit(2)
        os._exit(0)
    _, status = os.waitpid(pid, 0)
    deadline = monotonic() + DRAIN_SECONDS
    while True:
        try:
            reaped, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return os.waitstatus_to_exitcode(status)
        require(monotonic() < deadline, "descendant drain timeout")
        if not reaped:
            sleep(0.02)
