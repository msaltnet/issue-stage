"""Trusted Git driver and disposable, credential-free Docker jobs."""
import base64
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
from time import monotonic

from ..recovery import encode
from ..snapshot import json_object, require

LIMIT = 16 * 1024 * 1024
WORKER_LABEL = "io.issue-stage.worker=ghes"


def docker_env():
    return {"PATH": os.defpath, "DOCKER_HOST": os.getenv("DOCKER_HOST", "unix:///var/run/docker.sock")}


def idle():
    # A dedicated daemon is required. Never remove an unknown surviving job.
    rows = subprocess.check_output(["docker", "ps", "-aq", "--filter", "label=" + WORKER_LABEL],
                                   env=docker_env(), timeout=15, stderr=subprocess.DEVNULL)
    return not rows.strip()

# Executed as an unprivileged user in an empty tmpfs, never on the poller.
BOOT = """
import base64, json, pathlib, subprocess, sys
files, command, allowed, timeout = json.load(sys.stdin)
for name, data in files.items():
    path = pathlib.Path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(base64.b64decode(data))
subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
               stderr=subprocess.DEVNULL, check=True, timeout=timeout)
if allowed:
    result = {}
    for path in pathlib.Path('.').rglob('*'):
        if path.is_symlink():
            sys.exit(1)
        if path.is_file():
            result[str(path)] = base64.b64encode(path.read_bytes()).decode()
    if set(files) - set(result) or any(k not in allowed and v != files.get(k) for k,v in result.items()):
        sys.exit(1)
    print(json.dumps({k:v for k,v in result.items() if v != files.get(k)}))
"""


def isolated(project, files, command, allowed, timeout, enabled=lambda: True):
    name = "issue-stage-" + secrets.token_hex(12)
    network = project["network"] if allowed else "none"
    args = ["docker", "run", "--rm", "--pull=never", "--name", name, "--label", WORKER_LABEL, "-i",
            "--read-only", "--user", "65534:65534", "--cap-drop=ALL",
            "--security-opt=no-new-privileges", "--pids-limit=128", "--memory=1g", "--cpus=1",
            "--network", network, "--tmpfs", "/tmp:rw,size=256m,mode=1777",
            "--tmpfs", "/work:rw,size=256m,mode=1777", "-w", "/work", "-e", "HOME=/tmp",
            "-e", "OPENCODE_DISABLE_AUTOUPDATE=true", "--entrypoint", "python3",
            project["image"], "-I", "-c", BOOT]
    env = docker_env()
    deadline = monotonic() + timeout
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as source:
        source.write(encode([files, command, allowed, timeout]))
        source.seek(0)
        require(enabled(), "paused")
        with subprocess.Popen(args, stdin=source, stdout=output, stderr=subprocess.DEVNULL, env=env) as proc:
            try:
                while proc.poll() is None:
                    require(enabled(), "paused")
                    if monotonic() >= deadline:
                        raise subprocess.TimeoutExpired("isolated job", timeout)
                    try:
                        proc.wait(timeout=.5)
                    except subprocess.TimeoutExpired:
                        continue
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
                    subprocess.run(["docker", "rm", "-f", name], stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=15, env=env, check=True)
            if proc.returncode:
                raise subprocess.CalledProcessError(proc.returncode, "isolated job")
        if allowed:
            output.seek(0)
            raw = output.read(LIMIT + 1)
            require(len(raw) <= LIMIT, "agent output")
            return json.loads(raw, object_pairs_hook=json_object)


class Workspace:
    def __init__(self, config, project, root, token, enabled=lambda: True):
        self.enabled = enabled
        self.config, self.project = config, project
        self.root = Path(root)
        self.token = token
        self.timeout = config["runner"]["timeout_seconds"]
        self.origin = config["github"]["base_url"] + "/" + project["repo"] + ".git"
        self.ask = self.root.parent / "askpass"
        self.ask.write_text('#!/bin/sh\ncase "$1" in *Username*) echo x-access-token;; *) printf "%s\\n" "$PAT";; esac\n')
        self.ask.chmod(0o700)

    def git(self, *args, auth=False):
        env = dict(PATH=os.defpath, HOME=str(self.root.parent), LC_ALL="C", GIT_CONFIG_NOSYSTEM="1",
                   GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="https",
                   GIT_AUTHOR_NAME="Issue Stage", GIT_COMMITTER_NAME="Issue Stage",
                   GIT_AUTHOR_EMAIL="runner@example.invalid", GIT_COMMITTER_EMAIL="runner@example.invalid")
        if auth:
            env.update(GIT_ASKPASS=str(self.ask), PAT=self.token)
            if self.config["github"].get("ca_bundle"):
                env["GIT_SSL_CAINFO"] = self.config["github"]["ca_bundle"]
        if args[0] == "push":
            require(self.enabled(), "push paused")
        return subprocess.check_output(["git", "-c", "core.hooksPath=/dev/null", "-c",
                                        "http.followRedirects=false", *args], cwd=self.root, env=env,
                                       stderr=subprocess.DEVNULL, timeout=self.timeout)

    def checkout(self, ref, expected):
        self.root.mkdir()
        self.git("init", "--template=", "-q")
        self.git("fetch", "--no-tags", "--depth=1", self.origin, "refs/heads/" + ref, auth=True)
        require(self.git("rev-parse", "FETCH_HEAD").decode().strip() == expected, "remote moved")
        self.git("checkout", "--detach", "FETCH_HEAD")

    def files(self):
        files = {}
        size = 0
        for name in self.git("ls-files", "-z").decode().split("\0")[:-1]:
            path = self.root / name
            require(path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(self.root),
                    "regular source files")
            size += path.stat().st_size
            require(size <= LIMIT and len(files) < 10000, "source size")
            files[name] = base64.b64encode(path.read_bytes()).decode()
        return files

    def implement(self, approval, prompt):
        command = ["opencode", "run", "--model", self.config["agent"]["model"], "Task data: " + prompt]
        changes = isolated(self.project, self.files(), command, approval["files"], self.timeout, self.enabled)
        require(type(changes) is dict and changes and set(changes) <= set(approval["files"]), "scope")
        for name, content in changes.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(base64.b64decode(content, validate=True))
        self.git("add", "--", *changes)
        self.git("commit", "-qm", "Apply approved Issue Stage change")
        head = self.git("rev-parse", "HEAD").decode().strip()
        require(set(self.git("diff", "--name-only", "-z", "HEAD^", "HEAD").decode().split("\0")[:-1])
                == set(changes), "commit paths")
        return head

    def check(self, gate):
        isolated(self.project, self.files(), self.project["checks"][gate], [], self.timeout, self.enabled)

    def push(self, branch, previous):
        ref = "refs/heads/" + branch
        self.git("push", "--force-with-lease=" + ref + ":" + (previous or ""),
                 self.origin, "HEAD:" + ref, auth=True)
