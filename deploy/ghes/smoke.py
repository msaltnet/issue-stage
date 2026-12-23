"""Local-only smoke. Uses a cached Python image and no model, PAT or network."""
import subprocess
from issue_stage.runner.workspace import isolated

project = {"image": "python:3.12-slim", "network": "none"}
files = {"src/a": "YQ=="}
command = ["python3", "-c", """
from pathlib import Path
import os
assert os.geteuid() == 65534 and 'GHES_TOKEN' not in os.environ
assert not Path('/var/run/docker.sock').exists()
assert Path('src/a').read_text() == 'a'
Path('src/a').write_text('b')
"""]
assert isolated(project, files, command, ["src/a"], 20) == {"src/a": "Yg=="}
isolated(project, files, command, [], 20)
try:
    isolated(project, files, command, ["src/b"], 20)
except subprocess.CalledProcessError:
    print("Isolated change, check and scope rejection passed")
else:
    raise AssertionError("out-of-scope edit")
