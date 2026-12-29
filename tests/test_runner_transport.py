"""Exercise private CA verification, conditional API requests and real HTTPS Git."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import os
import ssl
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from issue_stage.runner.api import Client
from issue_stage.runner.workspace import Workspace
from issue_stage.snapshot import load_json


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == "/api/v3/user":
            if self.headers.get("Authorization") != "Bearer synthetic":
                return self.send_error(401)
            if self.headers.get("If-None-Match") == '"v1"':
                self.server.conditional = True
                self.send_response(304)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("ETag", '"v1"')
            self.end_headers()
            self.wfile.write(b'{"login":"issue-stage-bot"}')
            return
        if not self.headers.get("Authorization"):
            self.send_response(401)
            self.send_header("Content-Length", "0")
            self.send_header("WWW-Authenticate", 'Basic realm="fixture"')
            self.end_headers()
            return
        path, _, query = self.path.partition("?")
        size = self.headers.get("Content-Length", "0")
        env = dict(PATH=os.defpath, GIT_HTTP_EXPORT_ALL="1", GIT_PROJECT_ROOT=self.server.root,
                   PATH_INFO=path, REQUEST_METHOD=self.command, QUERY_STRING=query,
                   CONTENT_TYPE=self.headers.get("Content-Type", ""), CONTENT_LENGTH=size,
                   REMOTE_USER="synthetic")
        response = subprocess.check_output(["git", "http-backend"], env=env, timeout=10,
                                           input=self.rfile.read(int(size)))
        headers, body = response.split(b"\r\n\r\n", 1)
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        for line in headers.decode().splitlines():
            key, value = line.split(":", 1)
            self.send_header(key, value.strip())
        self.end_headers()
        self.wfile.write(body)

    do_POST = do_GET


class Transport(unittest.TestCase):
    def test_rest_and_lease_over_private_tls(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cert, key = root / "cert.pem", root / "key.pem"
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                            "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1",
                            "-keyout", key, "-out", cert, "-days", "1"],
                           stderr=subprocess.DEVNULL, check=True)
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            server.root = temp
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert, key)
            server.socket = context.wrap_socket(server.socket, server_side=True)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                cfg = load_json("deploy/ghes/runner.example.json")
                cfg["github"].update(base_url=f"https://127.0.0.1:{server.server_port}", ca_bundle=str(cert))
                with patch.dict(os.environ, GHES_TOKEN="synthetic"):
                    client = Client(cfg["github"])
                self.assertEqual(client("/user"), client("/user"))
                self.assertTrue(server.conditional)
                project = cfg["projects"][0]
                seed = Workspace(cfg, project, root / "seed", client.token)
                seed.root.mkdir()
                seed.git("init", "-q", "--initial-branch=main")
                (seed.root / "file").write_text("before")
                seed.git("add", "file")
                seed.git("commit", "-qm", "initial")
                base = seed.git("rev-parse", "HEAD").decode().strip()
                subprocess.run(["git", "clone", "-q", "--bare", seed.root, root / "example/atlas.git"], check=True)
                work = Workspace(cfg, project, root / "work", client.token)
                work.checkout("main", base)
                with patch("issue_stage.runner.workspace.isolated", return_value=("", {"file": "YQ=="}, None)):
                    head = work.implement("implement", {}, ["file"], "fixture")
                work.push("issue-stage/7", None)
                self.assertEqual(seed.git("--git-dir=" + str(root / "example/atlas.git"),
                                          "rev-parse", "issue-stage/7").decode().strip(), head)
                other = Workspace(cfg, project, root / "other", client.token)
                other.checkout("main", base)
                with self.assertRaises(subprocess.CalledProcessError):
                    other.push("issue-stage/7", None)
            finally:
                server.shutdown()
                server.server_close()
                thread.join()
