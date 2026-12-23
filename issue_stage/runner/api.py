"""GHES REST transport. Never redirect bearer credentials or retry mutations."""
import json
import os
import ssl
import threading
from time import time
from urllib.error import HTTPError
from urllib.request import build_opener, HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request

from ..recovery import digest, encode
from ..snapshot import json_object, require


def revision(issue):
    return digest([issue["title"], issue["body"] or ""])


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Backoff(Exception):
    pass


class Client:
    def __init__(self, config):
        self.url = config["base_url"] + "/api/v3/"
        self.token = os.environ[config["token_env"]]
        require(self.token and not any(c.isspace() for c in self.token), "token")
        context = ssl.create_default_context(cafile=config.get("ca_bundle"))
        self.opener = build_opener(ProxyHandler({}), NoRedirect(), HTTPSHandler(context=context))
        self.cache = {}
        self.until = 0
        self.lock = threading.Lock()
        self.enabled = lambda: False

    def __call__(self, path, payload=None):
        with self.lock:
            if time() < self.until:
                raise Backoff()
            headers = {"Authorization": "Bearer " + self.token, "Accept": "application/vnd.github+json",
                       "Content-Type": "application/json", "User-Agent": "issue-stage-poller"}
            cached = self.cache.get(path) if payload is None else None
            if cached:
                headers["If-None-Match"] = cached[0]
            endpoint = "user" if path == "/user" else "repos/" + path
            request = Request(self.url + endpoint, None if payload is None else encode(payload), headers)
            if payload is not None:
                require(self.enabled(), "write paused")
            try:
                response = self.opener.open(request, timeout=15)
            except HTTPError as error:
                with error:
                    if error.code == 304 and cached:
                        return cached[1]
                    if error.code in (403, 429):
                        self.until = time() + 60
                        self.until = max(self.until, time() + int(error.headers.get("Retry-After", "0")),
                                         int(error.headers.get("X-RateLimit-Reset", "0")))
                        raise Backoff() from None
                    raise
            with response:
                raw = response.read(4_000_001)
                require(len(raw) <= 4_000_000, "response limit")
                data = json.loads(raw, object_pairs_hook=json_object)
                if payload is not None:
                    self.cache.clear()
                elif response.headers.get("ETag"):
                    if len(self.cache) >= 64:
                        self.cache.clear()
                    self.cache[path] = response.headers["ETag"], data
                else:
                    self.cache.pop(path, None)
                return data


def pages(api, path):
    rows = []
    separator = "&" if "?" in path else "?"
    for page in range(1, 11):
        batch = api(f"{path}{separator}per_page=100&page={page}")
        require(type(batch) is list, "API list")
        rows.extend(batch)
        if len(batch) < 100:
            return rows
    require(False, "pagination limit")
