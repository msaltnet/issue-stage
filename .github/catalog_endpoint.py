"""Serve OpenCode's one synthetic JSON request via the runner-local Ollama API."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from urllib.request import Request, urlopen


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/v1/chat/completions":
            self.send_error(404)
            return
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        messages = [m for m in request["messages"] if m["role"] == "user"]
        content = messages[-1]["content"]
        if isinstance(content, list):
            content = "\n".join(part["text"] for part in content if part["type"] == "text")
        if 'Append "sample"' not in content:
            self.send_error(400)
            return
        payload = {
            "model": "qwen3:4b", "prompt": content[content.index("Edit the following JSON catalog."):content.index("/no_think")], "think": False,
            "format": "json", "stream": False,
            "options": {"temperature": 0, "num_predict": 256, "num_ctx": 2048},
        }
        query = Request("http://127.0.0.1:11434/api/generate", json.dumps(payload).encode(),
                        {"Content-Type": "application/json"})
        with urlopen(query, timeout=210) as response:
            result = json.load(response)
        if result.get("done_reason") != "stop":
            self.send_error(502)
            return
        print("Ollama generated", result["eval_count"], "tokens", flush=True)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for delta, reason in [({"role": "assistant", "content": result["response"]}, None), ({}, "stop")]:
            chunk = {"id": "catalog", "object": "chat.completion.chunk", "model": request["model"],
                     "choices": [{"index": 0, "delta": delta, "finish_reason": reason}]}
            self.wfile.write(b"data: " + json.dumps(chunk).encode() + b"\n\n")
        self.wfile.write(b"data: [DONE]\n\n")


HTTPServer(("127.0.0.1", 11435), Handler).serve_forever()
