"""GHES REST/GraphQL transport. Never redirect bearer credentials or retry mutations."""
from email.utils import parsedate_to_datetime
import json
import os
import ssl
import threading
from time import time
from urllib.error import HTTPError
from urllib.request import build_opener, HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request

from .watch import PULSE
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
        self.root = config["base_url"] + "/api/"
        self.token = os.environ[config["token_env"]]
        require(self.token and not any(c.isspace() for c in self.token), "token")
        context = ssl.create_default_context(cafile=config.get("ca_bundle"))
        self.opener = build_opener(ProxyHandler({}), NoRedirect(), HTTPSHandler(context=context))
        self.cache = {}
        self.until = 0
        self.skew = 0
        self.lock = threading.Lock()
        self.enabled = lambda: False

    def now(self):
        """Server time, so leases do not depend on the clock of each runner host."""
        return time() + self.skew

    def tune(self, headers):
        if headers.get("Date"):
            self.skew = parsedate_to_datetime(headers["Date"]).timestamp() - time()

    def __call__(self, path, payload=None, method=None):
        """A leading slash is relative to the API root, otherwise to repos/."""
        endpoint = path[1:] if path.startswith("/") else "repos/" + path
        method = method or ("GET" if payload is None else "POST")
        return self.send("v3/" + endpoint, payload, method, method != "GET")

    def graphql(self, query, variables):
        data = self.send("graphql", dict(query=query, variables=variables), "POST",
                         query.lstrip().startswith("mutation"))
        require(type(data) is dict and not data.get("errors") and type(data.get("data")) is dict, "GraphQL")
        return data["data"]

    def send(self, endpoint, payload, method, mutation):
        with PULSE.limit(300), self.lock:
            if time() < self.until:
                raise Backoff()
            headers = {"Authorization": "Bearer " + self.token, "Accept": "application/vnd.github+json",
                       "Content-Type": "application/json", "User-Agent": "issue-stage-poller"}
            cached = self.cache.get(endpoint) if method == "GET" else None
            if cached:
                headers["If-None-Match"] = cached[0]
            request = Request(self.root + endpoint, None if payload is None else encode(payload), headers,
                              method=method)
            if mutation:
                require(self.enabled(), "write paused")
                # Drop reads made before the write even if its response is lost.
                self.cache.clear()
            try:
                response = self.opener.open(request, timeout=15)
            except HTTPError as error:
                with error:
                    self.tune(error.headers)
                    if error.code == 304 and cached:
                        return cached[1]
                    empty = error.headers.get("X-RateLimit-Remaining") == "0"
                    # Any other 403 is a missing permission and concerns this request alone.
                    if (error.code == 429 or "Retry-After" in error.headers or empty
                            or error.code == 403 and b"rate limit" in (error.fp.read(10_000) if error.fp else b"").lower()):
                        self.until = max(time() + 60, time() + int(error.headers.get("Retry-After", "0")),
                                         int(error.headers.get("X-RateLimit-Reset", "0")) if empty else 0)
                        raise Backoff() from None
                    raise
            with response:
                raw = response.read(4_000_001)
                require(len(raw) <= 4_000_000, "response limit")
                self.tune(response.headers)
                data = json.loads(raw, object_pairs_hook=json_object) if raw.strip() else None
                if method == "GET" and response.headers.get("ETag"):
                    if len(self.cache) >= 512:
                        self.cache.clear()
                    self.cache[endpoint] = response.headers["ETag"], data
                elif method == "GET":
                    self.cache.pop(endpoint, None)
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
