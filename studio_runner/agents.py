"""Headless adapters for structured edit and review proposals."""

import json
import os
import re
import signal
import subprocess
import tempfile
from pathlib import Path


class AgentError(RuntimeError):
    pass


def run_process(argv, *, cwd, env, stdin=None, timeout=120, capture=True):
    with tempfile.TemporaryFile() as output, subprocess.Popen(
        argv, cwd=cwd, env=env, text=True, stdin=subprocess.PIPE,
        stdout=output if capture else subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, start_new_session=True,
    ) as process:
        try:
            process.communicate(stdin, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise AgentError("process_timeout") from None
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        if process.returncode in {-signal.SIGTERM, -signal.SIGKILL, 128 + signal.SIGTERM, 128 + signal.SIGKILL}:
            raise AgentError("process_interrupted")
        if process.returncode:
            raise AgentError("process_failed")
        if not capture:
            return ""
        output.seek(0)
        content = output.read(1_048_577)
        if len(content) > 1_048_576:
            raise AgentError("output_too_large")
        return content.decode("utf-8")


def clean_env(home):
    return {"PATH": os.defpath, "HOME": str(home), "LANG": "C.UTF-8", "TMPDIR": str(home)}


class AgentCLI:
    def __init__(self, *, execute=run_process):
        self.execute = execute

    def __call__(self, profile, prompt):
        kind = profile["kind"]
        with tempfile.TemporaryDirectory(prefix="studio-agent-") as private:
            cwd = Path(private)
            env = clean_env(cwd)
            for key in profile.get("environment", []):
                if key in os.environ:
                    env[key] = os.environ[key]

            if kind == "opencode":
                provider = profile["model"].partition("/")[0]
                config = {
                    "providers": profile.get("opencode_config", {}).get("providers", {}),
                    "permissions": [{"action": "*", "resource": "*", "effect": "deny"}],
                    "policies": [
                        {"action": action, "resource": "*", "effect": "deny"}
                        for action in ("provider.use", "tool.use", "mcp.use", "skill.use", "plugin.use", "websearch.use")
                    ] + [{"action": "provider.use", "resource": provider, "effect": "allow"}],
                    "mcp": {"servers": {}}, "plugins": [], "update": "disable",
                }
                config_dir = cwd / ".config" / "opencode"
                config_dir.mkdir(parents=True)
                (config_dir / "opencode.json").write_text(json.dumps(config), encoding="utf-8")
                argv = [profile.get("executable", "opencode"), "run", "--standalone",
                        "--format", "json", "--model", profile["model"]]
            elif kind == "claude":
                argv = [profile.get("executable", "claude"), "--bare", "-p", "--output-format", "json",
                        "--model", profile["model"], "--tools", "", "--strict-mcp-config",
                        "--setting-sources", "", "--no-session-persistence", "--disable-slash-commands"]
            else:
                raise AgentError("unsupported_agent")

            try:
                output = self.execute([*profile.get("launcher", []), *argv], cwd=cwd, env=env,
                                      stdin=prompt, timeout=profile.get("timeout", 120))
                if kind == "claude":
                    response = json.loads(output)
                    if response.get("type") != "result" or response.get("is_error"):
                        raise AgentError("agent_failed")
                    result = response["result"]
                else:
                    events = [json.loads(line) for line in output.splitlines() if line.strip()]
                    if any(item.get("type") == "error" for item in events):
                        raise AgentError("agent_failed")
                    result = "".join(item["part"]["text"] for item in events if item.get("type") == "text")
                fenced = re.fullmatch(r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n```", result.strip(), re.DOTALL)
                return json.loads(fenced.group(1) if fenced else result)
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                raise AgentError("agent_output_rejected") from None
