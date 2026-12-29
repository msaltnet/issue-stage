"""Progress signals from the runner and the parent process that restarts it."""
from contextlib import contextmanager
import json
import os
import secrets
import select
import signal
import subprocess
import sys
from threading import Event, Lock
from time import monotonic, sleep

RELOAD = 75
SILENCE = 180
STEADY = 600


class Pulse:
    """Healthy while every operation is inside its time limit and work moves between operations."""
    def __init__(self):
        self.lock = Lock()
        self.limits = {}
        self.fd = None
        self.moved = monotonic()

    def idle(self):
        """The main loop is waiting on purpose."""
        self.moved = monotonic()
        self.beat()

    @contextmanager
    def limit(self, seconds):
        key = object()
        with self.lock:
            self.limits[key] = monotonic() + seconds
            self.moved = monotonic()
        try:
            yield
        finally:
            with self.lock:
                del self.limits[key]
                self.moved = monotonic()

    def healthy(self):
        with self.lock:
            if not self.limits:
                return monotonic() - self.moved < SILENCE
            return all(limit > monotonic() for limit in self.limits.values())

    def beat(self):
        if self.fd is not None and self.healthy():
            try:
                os.write(self.fd, b".")
            except OSError:
                pass


PULSE = Pulse()


def reap(proc, grace):
    """The runner has its own process group, so its git and docker clients go with it."""
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(grace)
        except subprocess.TimeoutExpired:
            pass
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    proc.wait()


def supervise(command, cleanup, *, silence=SILENCE, first=10, longest=300, grace=45, report=print):
    """Restart until an operator stops us. command(session, fd, reason) builds the child argv."""
    done = Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: done.set())
    delay, reason = first, "start"
    while not done.is_set():
        session = secrets.token_hex(8)
        read, write = os.pipe()
        started = last = monotonic()
        proc = subprocess.Popen(command(session, write, reason), pass_fds=(write,), start_new_session=True)
        os.close(write)
        reason = None
        try:
            while not done.is_set() and proc.poll() is None:
                if select.select([read], [], [], .2)[0]:
                    if os.read(read, 4096):
                        last = monotonic()
                    else:
                        sleep(.05)
                if monotonic() - last > silence:
                    reason = "unresponsive"
                    break
        finally:
            reap(proc, grace if done.is_set() else 5)
            os.close(read)
            cleanup(session)
        if done.is_set():
            break
        if reason is None:
            if proc.returncode == 0:
                return 0
            reason = "config changed" if proc.returncode == RELOAD else f"exit {proc.returncode}"
        if monotonic() - started > STEADY:
            delay = first
        wait = 0 if proc.returncode == RELOAD else delay
        report(json.dumps(dict(status="RESTART", reason=reason, wait=wait)))
        sys.stdout.flush()
        if wait:
            delay = min(longest, delay * 2)
            done.wait(wait)
    return 0
