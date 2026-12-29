"""Trusted Git driver and disposable, credential-free Docker jobs."""
import base64
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
from time import monotonic

from .watch import PULSE
from ..recovery import digest, encode
from ..snapshot import InvalidSnapshot, json_object, require

LIMIT = 16 * 1024 * 1024
LOG_LIMIT = 1024 * 1024
WORKER_LABEL = "io.issue-stage.worker=ghes"
SESSION_LABEL = "io.issue-stage.session="
PROTOCOLS = "https"
PROMPTS = Path(__file__).parent / "prompts"
EXCHANGE = ".issue-stage/"


def docker_env():
    return {"PATH": os.defpath, "DOCKER_HOST": os.getenv("DOCKER_HOST", "unix:///var/run/docker.sock")}


def remove_session(session):
    """Remove containers of one finished runner process. Other runners share the daemon."""
    try:
        rows = subprocess.check_output(["docker", "ps", "-aq", "--filter", "label=" + SESSION_LABEL + session],
                                       env=docker_env(), timeout=15, stderr=subprocess.DEVNULL).split()
        if rows:
            subprocess.run(["docker", "rm", "-f", *rows], env=docker_env(), timeout=30,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        pass


# Executed as an unprivileged user in an empty tmpfs, never on the poller.
BOOT = """
import base64, json, pathlib, subprocess, sys
files, command, allowed, timeout, exchange = json.load(sys.stdin)
for name, data in files.items():
    path = pathlib.Path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(base64.b64decode(data))
with open('/tmp/issue-stage.log', 'w+b') as log:
    try:
        code = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                              timeout=timeout).returncode
    except subprocess.TimeoutExpired:
        code = 124
    log.seek(0, 2)
    log.seek(max(0, log.tell() - 1048576))
    text = log.read().decode(errors='replace')
changes, answer = {}, None
if allowed is not None and not code:
    def read(name):
        path = pathlib.Path(name)
        if path.is_file() and not any(p.is_symlink() for p in (path, *path.parents)):
            return base64.b64encode(path.read_bytes()).decode()
    answer = read(exchange + 'answer.json')
    files = {k: v for k, v in files.items() if not k.startswith(exchange)}
    result = {k: read(k) for k in {*files, *allowed}}
    result = {k: v for k, v in result.items() if v is not None}
    # Running tests leaves caches behind. New files outside the scope are dropped, never applied.
    extra = sorted(str(p) for p in pathlib.Path('.').rglob('*') if (p.is_symlink() or p.is_file())
                   and str(p) not in result and not str(p).startswith(exchange))
    if allowed and extra:
        text += '\\nignored: ' + ', '.join(extra[:20]) + (' ...' if extra[20:] else '')
    changes = {k: v for k, v in result.items() if v != files.get(k)}
    if allowed and (set(files) - set(result) or set(changes) - set(allowed)):
        code = 3
        text += '\\nout of scope: ' + ', '.join(sorted((set(files) - set(result)) | (set(changes) - set(allowed))))
    if code or not allowed:
        changes = {}
print(json.dumps([code, text, changes, answer]))
sys.exit(1 if code else 0)
"""


class Moved(Exception):
    """The branch changed after we read it. Look again instead of working on an old commit."""


class JobFailed(Exception):
    """The command ran and failed."""
    def __init__(self, code, log):
        super().__init__(f"exit {code}")
        self.code, self.log = code, log


def isolated(project, files, command, allowed, timeout, enabled=lambda: True, session="none"):
    """allowed None: offline check. []: read-only agent. Paths: the only files an agent may change."""
    name = "issue-stage-" + secrets.token_hex(12)
    network = "none" if allowed is None else project["network"]
    args = ["docker", "run", "--rm", "--pull=never", "--name", name, "--label", WORKER_LABEL,
            "--label", SESSION_LABEL + session, "-i",
            "--read-only", "--user", "65534:65534", "--cap-drop=ALL",
            "--security-opt=no-new-privileges", "--pids-limit=128", "--memory=1g", "--cpus=1",
            "--network", network, "--tmpfs", "/tmp:rw,size=256m,mode=1777",
            "--tmpfs", "/work:rw,size=256m,mode=1777", "-w", "/work", "-e", "HOME=/tmp",
            "-e", "OPENCODE_DISABLE_AUTOUPDATE=true", "--entrypoint", "python3",
            project["image"], "-I", "-c", BOOT]
    env = docker_env()
    deadline = monotonic() + timeout + 30
    with PULSE.limit(timeout + 120), tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as source:
        source.write(encode([files, command, allowed, timeout, EXCHANGE]))
        source.seek(0)
        require(enabled(), "paused")
        with subprocess.Popen(args, stdin=source, stdout=output, stderr=subprocess.DEVNULL, env=env) as proc:
            try:
                while proc.poll() is None:
                    require(enabled(), "paused")
                    if monotonic() >= deadline:
                        raise JobFailed(124, "time limit")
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
        # Docker itself failed, so this says nothing about the project.
        if proc.returncode in (125, 126, 127):
            raise subprocess.CalledProcessError(proc.returncode, "docker run")
        output.seek(0)
        raw = output.read(2 * LIMIT + 1)
        try:
            require(len(raw) <= 2 * LIMIT, "agent output")
            code, log, changes, answer = json.loads(raw, object_pairs_hook=json_object)
        except ValueError:
            raise JobFailed(proc.returncode or 1, "no result") from None
        if proc.returncode or code:
            raise JobFailed(code or proc.returncode, log)
        return log, changes, answer


def prompt(kind):
    return (PROMPTS / (kind + ".md")).read_text()


def prompt_version():
    return digest([path.read_text() for path in sorted(PROMPTS.glob("*.md"))])[:12]


class Git:
    def __init__(self, config, project, root, token, enabled=lambda: True):
        self.enabled = enabled
        self.config, self.project = config, project
        self.root = Path(root)
        self.token = token
        self.origin = config["github"]["base_url"] + "/" + project["repo"] + ".git"
        self.timeout = config["runner"]["timeout_seconds"]
        self.askpass = self.root.parent / (self.root.name + ".askpass")
        self.askpass.write_text('#!/bin/sh\ncase "$1" in *Username*) echo x-access-token;; *) printf "%s\\n" "$PAT";; esac\n')
        self.askpass.chmod(0o700)

    def git(self, *args, auth=False):
        env = dict(PATH=os.defpath, HOME=str(self.root.parent), LC_ALL="C", GIT_CONFIG_NOSYSTEM="1",
                   GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL=PROTOCOLS,
                   GIT_AUTHOR_NAME="Issue Stage", GIT_COMMITTER_NAME="Issue Stage",
                   GIT_AUTHOR_EMAIL="runner@example.invalid", GIT_COMMITTER_EMAIL="runner@example.invalid")
        if auth:
            env.update(GIT_ASKPASS=str(self.askpass), PAT=self.token)
            if self.config["github"].get("ca_bundle"):
                env["GIT_SSL_CAINFO"] = self.config["github"]["ca_bundle"]
        # Shorter than a claim, so its owner always gets to renew between commands.
        limit = min(self.timeout, 300)
        with PULSE.limit(limit + 60):
            return subprocess.check_output(["git", "-c", "core.hooksPath=/dev/null", "-c",
                                            "http.followRedirects=false", *args], cwd=self.root, env=env,
                                           stderr=subprocess.DEVNULL, timeout=limit)


class Workspace(Git):
    def __init__(self, config, project, root, token, enabled=lambda: True, session="none",
                 output=lambda title, text: None):
        super().__init__(config, project, root, token, enabled)
        self.session, self.output = session, output

    def preflight(self):
        """Do not spend an attempt when Docker or the pinned image is unavailable."""
        subprocess.run(["docker", "image", "inspect", self.project["image"]], env=docker_env(), timeout=15,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

    def fetch(self, ref, expected, *options):
        self.git("fetch", "--no-tags", *options, self.origin, "refs/heads/" + ref, auth=True)
        if self.git("rev-parse", "FETCH_HEAD").decode().strip() != expected:
            raise Moved(ref)

    def checkout(self, ref, expected, *, full=False):
        self.root.mkdir()
        self.git("init", "--template=", "-q")
        self.fetch(ref, expected, *([] if full else ["--depth=1"]))
        self.git("checkout", "--detach", "FETCH_HEAD")

    def merge(self, ref, sha):
        """Merge the current base without committing. Returns conflicting paths."""
        self.fetch(ref, sha)
        try:
            self.git("merge", "--no-ff", "--no-commit", sha)
            return []
        except subprocess.CalledProcessError:
            rows = self.git("diff", "--name-only", "-z", "--diff-filter=U").decode().split("\0")[:-1]
            require(rows, "merge failed")
            return rows

    def files(self):
        files = {}
        size = 0
        for name in dict.fromkeys(self.git("ls-files", "-z").decode().split("\0")[:-1]):
            path = self.root / name
            require(path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(self.root.resolve())
                    and not name.startswith(EXCHANGE), "regular source files")
            size += path.stat().st_size
            require(size <= LIMIT and len(files) < 10000, "source size")
            files[name] = base64.b64encode(path.read_bytes()).decode()
        return files

    def run(self, title, files, command, allowed):
        try:
            result = isolated(self.project, files, command, allowed, self.timeout, self.enabled, self.session)
        except JobFailed as error:
            self.output(f"{title} failed: {error}", error.log)
            raise
        self.output(title, result[0])
        return result

    def agent(self, kind, data, allowed):
        files = self.files()
        files[EXCHANGE + "task.json"] = base64.b64encode(encode(data)).decode()
        command = ["opencode", "run", "--model", self.config["agent"]["model"], prompt(kind)]
        return self.run(kind, files, command, allowed)

    def ask(self, kind, data):
        """A read-only run. Returns its JSON answer, or None when there is no usable one."""
        try:
            answer = json.loads(base64.b64decode(self.agent(kind, data, [])[2] or "", validate=True))
        except InvalidSnapshot:
            raise
        except (JobFailed, ValueError):
            return None
        return answer if type(answer) is dict else None

    def implement(self, kind, data, allowed, message, conflicts=()):
        changes = self.agent(kind, data, allowed)[1]
        require(type(changes) is dict and changes and set(changes) <= set(allowed)
                and set(conflicts) <= set(changes), "scope")
        for name, content in changes.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(base64.b64decode(content, validate=True))
            require(name not in conflicts or not any(line.startswith((b"<<<<<<< ", b">>>>>>> "))
                                                    for line in path.read_bytes().splitlines()), "unresolved conflict")
        self.git("add", "--", *changes)
        return self.commit(message, None if conflicts else set(changes))

    def commit(self, message, paths=None):
        self.git("commit", "-qm", message)
        if paths is not None:
            require(set(self.git("diff", "--name-only", "-z", "HEAD^", "HEAD").decode().split("\0")[:-1])
                    == paths, "commit paths")
        return self.git("rev-parse", "HEAD").decode().strip()

    def diff(self, base):
        return self.git("diff", "--no-ext-diff", "--no-textconv", base, "HEAD").decode(errors="replace")

    def check(self, gate):
        self.run("check " + gate, self.files(), self.project["checks"][gate], None)

    def push(self, branch, previous):
        ref = "refs/heads/" + branch
        require(self.enabled(), "push paused")
        self.git("push", "--force-with-lease=" + ref + ":" + (previous or ""),
                 self.origin, "HEAD:" + ref, auth=True)
