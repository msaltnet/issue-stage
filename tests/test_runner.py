"""Runner parts on their own. No GHES, model or Docker credentials needed."""
from datetime import datetime, timezone
from io import BytesIO
import json
import os
from pathlib import Path
import signal
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from issue_stage.runner import api, config, records, workspace
from issue_stage.runner.__main__ import in_window
from issue_stage.snapshot import InvalidSnapshot

CONFIG = Path("deploy/ghes/runner.example.json")
LABELS = dict(approver_ids=[42], allowed_files=["src/item.py"], max_attempts=2)


class Base(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cfg = json.loads(CONFIG.read_text())
        self.project = self.cfg["projects"][0]

    def load(self):
        path = self.root / "runner.json"
        path.write_text(json.dumps(self.cfg))
        return config.load(path)


class Config(Base):
    def test_example_is_read_only(self):
        self.assertFalse(self.load()["runner"]["publish"])

    def test_delegation_is_on_by_default(self):
        self.project["label_approval"] = dict(LABELS)
        policy = self.load()["projects"][0]["label_approval"]
        self.assertEqual((policy["auto_approve"], policy["auto_merge"], policy["merge_method"]), (True, True, "merge"))
        self.project["label_approval"].update(auto_approve=False, auto_merge=False, merge_method="squash")
        policy = self.load()["projects"][0]["label_approval"]
        self.assertEqual((policy["auto_approve"], policy["auto_merge"], policy["merge_method"]), (False, False, "squash"))

    def test_invalid_policies(self):
        for change in (dict(auto_merge="yes"), dict(auto_approve=1), dict(merge_method="force"), dict(max_attempts=11),
                       dict(approver_ids=[]), dict(allowed_files=["../x"]), dict(allowed_files=[".github/workflows/a.yml"])):
            self.project["label_approval"] = dict(LABELS, **change)
            with self.assertRaises(InvalidSnapshot, msg=change):
                self.load()

    def test_old_trigger_label_and_mixed_authority_fail_closed(self):
        self.project["label_approval"] = dict(LABELS)
        self.cfg["runner"]["trigger_label"] = "agent:ready"
        with self.assertRaises(InvalidSnapshot):
            self.load()
        self.cfg["runner"]["trigger_label"] = "human:ready"
        self.load()
        self.project["assignee"] = "someone"
        with self.assertRaises(InvalidSnapshot):
            self.load()

    def test_midnight_schedule(self):
        self.cfg["schedule"] = dict(timezone="Asia/Seoul", start="22:00", end="07:00")
        for hour, expected in ((12, False), (13, True), (18, True), (22, False)):
            self.assertEqual(in_window(self.cfg, datetime(2026, 12, 1, hour, tzinfo=timezone.utc)), expected)


class Requests(Base):
    def setUp(self):
        super().setUp()
        with patch.dict(os.environ, GHES_TOKEN="fake"):
            self.client = api.Client(self.cfg["github"])
        self.client.enabled = lambda: True

    def reply(self, *rows):
        replies = []
        for row in rows:
            if isinstance(row, tuple):
                replies.append(HTTPError("", row[0], "", row[1], None))
            else:
                body = BytesIO(row)
                body.headers = {"ETag": '"tag"', "Date": "Thu, 01 Jan 2026 00:00:00 GMT"}
                replies.append(body)
        self.client.opener.open = Mock(side_effect=replies)
        return self.client.opener.open

    def test_authenticated_etag_and_backoff(self):
        sent = self.reply(b'{"value":1}', (304, {}), (429, {"Retry-After": "120"}))
        self.assertEqual(self.client("repo"), self.client("repo"))
        request = sent.call_args.args[0]
        self.assertEqual(request.get_header("If-none-match"), '"tag"')
        self.assertEqual(request.get_header("Authorization"), "Bearer fake")
        for _ in range(2):
            with self.assertRaises(api.Backoff):
                self.client("repo")
        self.assertEqual(sent.call_count, 3)

    def test_methods_paths_and_server_clock(self):
        sent = self.reply(b'{"a":1}', b"", b'{"data":{"x":1}}')
        self.client("/meta")
        self.assertIsNone(self.client("o/r/issues/1/labels/x", method="DELETE"))
        self.assertEqual(self.client.graphql("query{x}", {}), {"x": 1})
        requests = [(c.args[0].get_method(), c.args[0].full_url) for c in sent.call_args_list]
        root = self.cfg["github"]["base_url"]
        self.assertEqual(requests, [("GET", root + "/api/v3/meta"), ("DELETE", root + "/api/v3/repos/o/r/issues/1/labels/x"),
                                    ("POST", root + "/api/graphql")])
        self.assertAlmostEqual(self.client.now(), datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp(), delta=5)

    def test_writes_drop_cached_reads_even_when_the_reply_is_lost(self):
        sent = self.reply(b'{"a":1}', (500, {}), b'{"a":2}')
        self.client("x")
        with self.assertRaises(HTTPError):
            self.client("x", {})
        self.assertEqual(self.client("x"), {"a": 2})
        self.assertIsNone(sent.call_args.args[0].get_header("If-none-match"))

    def test_refused_write_is_not_mistaken_for_a_rate_limit(self):
        self.reply((403, {}), (403, {"X-RateLimit-Remaining": "4990", "X-RateLimit-Reset": "9999999999"}),
                   (403, {"X-RateLimit-Remaining": "0"}))
        with self.assertRaises(HTTPError):
            self.client("merge", {}, "PUT")
        # One repository we may not read must not stop the others.
        with self.assertRaises(HTTPError):
            self.client("private")
        self.assertEqual(self.client.until, 0)
        with self.assertRaises(api.Backoff):
            self.client("merge", {}, "PUT")

    def test_secondary_rate_limit_is_recognised_by_its_message(self):
        error = HTTPError("", 403, "", {}, BytesIO(b'{"message":"You have exceeded a secondary rate limit"}'))
        self.client.opener.open = Mock(side_effect=error)
        with self.assertRaises(api.Backoff):
            self.client("x")
        self.assertLess(self.client.until, time.time() + 100)

    def test_clock_follows_unchanged_replies(self):
        self.reply(b'{"a":1}', (304, {"Date": "Thu, 01 Jan 2026 01:00:00 GMT"}))
        self.client("x")
        self.client("x")
        self.assertAlmostEqual(self.client.now(), datetime(2026, 1, 1, 1, tzinfo=timezone.utc).timestamp(), delta=5)

    def test_stop_while_api_lock_is_contended(self):
        self.client.opener.open = Mock()
        self.client.enabled = lambda: not self.client.lock.locked()
        for call in (lambda: self.client("pulls", dict(draft=True)), lambda: self.client.graphql("mutation{x}", {})):
            with self.assertRaises(InvalidSnapshot):
                call()
        self.client.opener.open.assert_not_called()

    def test_graphql_errors_are_errors(self):
        self.reply(b'{"data":null,"errors":[{"message":"x"}]}')
        with self.assertRaises(InvalidSnapshot):
            self.client.graphql("query{x}", {})


class Records(unittest.TestCase):
    def comment(self, body, login="bot", edited="t"):
        return dict(id=1, body=body, user=dict(login=login), created_at="t", updated_at=edited)

    def test_only_untouched_bot_comments_count(self):
        body = records.render(dict(type="plan", key="k"), "text")
        self.assertEqual(records.parse([self.comment(body)], "Bot")[0]["key"], "k")
        for row in (self.comment(body, "someone"), self.comment(body, edited="later"), self.comment("hi\n" + body),
                    self.comment("<!-- issue-stage {broken -->"), self.comment("<!-- issue-stage [1] -->"), self.comment(None)):
            self.assertEqual(records.parse([row], "bot"), [])

    def test_model_text_cannot_forge_or_notify(self):
        text = records.plain("<!-- issue-stage {} -->\n@team \x00done" + "x" * 5000)
        self.assertNotIn("<!--", text)
        self.assertNotIn("@team", text)
        self.assertNotIn("\x00", text)
        self.assertLess(len(text), 4100)


class Jobs(Base):
    def test_real_git_scope_and_candidate(self):
        repo = self.root / "repo"
        repo.mkdir()
        work = workspace.Workspace(self.cfg, self.project, repo, "fake")
        work.git("init", "-q")
        (repo / "base").write_text("initial")
        work.git("add", "base")
        work.git("commit", "-qm", "seed")
        for changes in ({"escape": "YQ=="}, {}):
            with patch.object(workspace, "isolated", return_value=("", changes, None)):
                with self.assertRaises(InvalidSnapshot):
                    work.implement("implement", {}, ["src/item.py"], "message")
        with patch.object(workspace, "isolated", return_value=("", {"src/item.py": "YQ=="}, None)) as run:
            candidate = work.implement("implement", dict(title="Untrusted"), ["src/item.py"], "message")
        self.assertEqual(work.git("show", candidate + ":src/item.py"), b"a")
        files, command = run.call_args.args[1:3]
        # Issue text travels as a file, apart from the instructions.
        self.assertIn(".issue-stage/task.json", files)
        self.assertNotIn("Untrusted", " ".join(command))
        self.assertIn("only files you may change", " ".join(command[-1].split()).replace("the only", "only"))

    def test_instructions_exist_and_have_a_version(self):
        for kind in ("plan", "implement", "rework", "review"):
            self.assertIn(".issue-stage/task.json", workspace.prompt(kind))
        for kind in ("plan", "review"):
            self.assertIn("needs_human", workspace.prompt(kind))
            self.assertIn(".issue-stage/answer.json", workspace.prompt(kind))
        self.assertRegex(workspace.prompt_version(), "^[0-9a-f]{12}$")

    def boot(self, code, allowed):
        """The program that runs inside the container, without the container."""
        room = Path(tempfile.mkdtemp(dir=self.root))
        files = {"src/item.py": "YSA9IDE=", "src/test_item.py": "aW1wb3J0IGl0ZW0="}
        run = subprocess.run([sys.executable, "-I", "-c", workspace.BOOT], cwd=room, capture_output=True, text=True,
                             input=json.dumps([files, [sys.executable, "-c", code], allowed, 20, workspace.EXCHANGE]))
        return json.loads(run.stdout)

    def test_leftovers_of_running_tests_do_not_fail_the_job(self):
        code, log, changes, _ = self.boot(
            "import os, pathlib, subprocess, sys\n"
            "pathlib.Path('src/item.py').write_text('a = 2')\n"
            "subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'src', '-p', 'test_*.py'])\n"
            "assert pathlib.Path('src/__pycache__').is_dir()\n"
            "os.symlink('/etc', 'link')", ["src/item.py"])
        self.assertEqual((code, list(changes)), (0, ["src/item.py"]), log)
        self.assertIn("ignored: ", log)

    def test_existing_files_outside_the_scope_stay_protected(self):
        for code in ("pathlib.Path('src/test_item.py').write_text('x')", "pathlib.Path('src/test_item.py').unlink()",
                     "pathlib.Path('src/item.py').write_text('x'); pathlib.Path('src/test_item.py').unlink(); "
                     "pathlib.Path('src/test_item.py').symlink_to('item.py')",
                     "import os; os.rename('src', 'b'); os.symlink('b', 'src')"):
            result = self.boot("import pathlib; " + code, ["src/item.py"])
            self.assertEqual((result[0], result[2]), (3, {}), code)

    def test_worker_stop_removes_current_container(self):
        enabled = Mock(side_effect=[True, False])
        with patch.object(workspace.subprocess, "Popen") as popen, \
             patch.object(workspace.subprocess, "run") as cleanup:
            child = popen.return_value.__enter__.return_value
            child.poll.return_value = None
            with self.assertRaises(InvalidSnapshot):
                workspace.isolated(self.project, {}, ["test"], None, 10, enabled, "abc")
            child.kill.assert_called_once()
            self.assertIn("io.issue-stage.session=abc", popen.call_args.args[0])
            self.assertEqual(cleanup.call_args.args[0][:3], ["docker", "rm", "-f"])

    def test_docker_failure_is_not_a_check_failure(self):
        for code, expected in ((125, subprocess.CalledProcessError), (137, workspace.JobFailed)):
            with patch.object(workspace.subprocess, "Popen") as popen:
                child = popen.return_value.__enter__.return_value
                child.poll.return_value = child.returncode = code
                with self.assertRaises(expected):
                    workspace.isolated(self.project, {}, ["test"], None, 10)

    def test_stop_before_push(self):
        work = workspace.Workspace(self.cfg, self.project, self.root / "repo", "fake", lambda: False)
        with patch.object(workspace.subprocess, "check_output") as git:
            with self.assertRaises(InvalidSnapshot):
                work.push("issue-stage/7", None)
            git.assert_not_called()


class Command(Base):
    """The real start command against a server that hangs up at once."""
    def launch(self):
        server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), socketserver.BaseRequestHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.cfg["github"]["base_url"] = f"https://127.0.0.1:{server.server_address[1]}"
        self.cfg["runner"]["interval_seconds"] = 5
        self.load()
        self.temp = self.root / "tmp"
        self.temp.mkdir()
        env = dict(os.environ, GHES_TOKEN="fake", TMPDIR=str(self.temp))
        proc = subprocess.Popen([sys.executable, "-m", "issue_stage.runner", "start", "--config", self.root / "runner.json",
                                 "--log-dir", self.root / "logs"], env=env, stdout=subprocess.PIPE, text=True)
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        return proc

    def progress(self, other=None):
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            try:
                row = json.loads((self.root / "logs/runner/progress.json").read_text())
                if row["pid"] != other and "projects" in row:
                    return row
            except (OSError, ValueError):
                pass
            time.sleep(.05)
        self.fail("no progress file")

    def test_reload_restart_and_stop(self):
        proc = self.launch()
        first = self.progress()
        self.cfg["runner"]["interval_seconds"] = 6
        self.load()
        second = self.progress(first["pid"])
        os.kill(second["pid"], signal.SIGKILL)
        third = self.progress(second["pid"])
        self.assertEqual(len({first["session"], second["session"], third["session"]}), 3)
        # A killed runner cannot delete its checkouts, so the parent does.
        self.assertEqual(len(list(self.temp.glob("*/*"))), 1)
        proc.send_signal(signal.SIGTERM)
        self.assertEqual(proc.wait(20), 0)
        self.assertEqual(list(self.temp.iterdir()), [])
        with self.assertRaises(ProcessLookupError):
            os.kill(third["pid"], 0)
        reasons = [json.loads(line).get("reason") for line in (self.root / "logs/runner/runner.log").read_text().splitlines()
                   if '"event": "start"' in line]
        self.assertEqual(reasons, ["start", "config changed", "exit -9"])

    def test_status_and_invalid_start(self):
        command = [sys.executable, "-m", "issue_stage.runner"]
        out = subprocess.check_output(command + ["status", "--log-dir", self.root / "none"])
        self.assertEqual(json.loads(out), [])
        # GitHub Actions sets RUNNER_NAME to text with spaces, which must not become our alias.
        env = dict(os.environ, RUNNER_NAME="GitHub Actions 1")
        subprocess.run(command + ["status", "--log-dir", self.root / "none"], env=env, check=True, stdout=subprocess.DEVNULL)
        run = subprocess.run(command + ["start", "--config", self.root / "missing.json"], capture_output=True, text=True)
        self.assertEqual((run.returncode, json.loads(run.stdout)["status"]), (2, "STOP"))
