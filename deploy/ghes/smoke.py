"""Local-only smoke. Uses a cached Python image and no model, PAT or network."""
import base64
import json

from issue_stage.runner.workspace import JobFailed, isolated

project = {"image": "python:3.12-slim", "network": "none"}
files = {"src/a": "YQ==", ".issue-stage/task.json": "e30="}


def python(code):
    return ["python3", "-c", """
from pathlib import Path
import os
assert os.geteuid() == 65534 and 'GHES_TOKEN' not in os.environ
assert not Path('/var/run/docker.sock').exists()
assert Path('src/a').read_text() == 'a'
print('visible in the run log')
""" + code]


def fails(command, allowed, expected, timeout=20):
    try:
        isolated(project, files, command, allowed, timeout)
    except JobFailed as error:
        assert expected == error.code or str(expected) in error.log, (error.code, error.log)
    else:
        raise AssertionError(expected)


log, changes, answer = isolated(project, files, python("Path('src/a').write_text('b')"), ["src/a"], 20)
assert changes == {"src/a": "Yg=="} and answer is None and "visible" in log
log, changes, answer = isolated(project, files, python(
    "Path('src/a').write_text('b'); Path('src/__pycache__').mkdir(); Path('src/__pycache__/a.pyc').write_text('')"), ["src/a"], 20)
assert changes == {"src/a": "Yg=="} and "ignored: src/__pycache__/a.pyc" in log
log, changes, answer = isolated(project, files, python(
    "Path('src/a').write_text('b'); Path('.issue-stage/answer.json').write_text('{\"needs_human\": true}')"), [], 20)
assert changes == {} and json.loads(base64.b64decode(answer)) == {"needs_human": True}
assert "visible" in isolated(project, files, python(""), None, 20)[0]
fails(python("Path('src/a').write_text('b')"), ["src/b"], "out of scope: src/a")
fails(python("Path('src/a').unlink()"), ["src/a"], "out of scope: src/a")
fails(python("raise SystemExit(7)"), None, 7)
fails(python("import time; time.sleep(30)"), None, 124, 2)
print("Isolated change, read-only answer, check, scope and time limits passed")
