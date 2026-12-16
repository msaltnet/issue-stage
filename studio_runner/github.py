"""Anonymous read-only access to explicitly selected github.com issues."""

import hashlib
import json
import re
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .runtime import Issue


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _get_public_json(url):
    request = Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "issue-stage-pilot",
    }, method="GET")
    try:
        with build_opener(_NoRedirect()).open(request, timeout=10) as response:
            body = response.read(1_048_577)
    except HTTPError as exc:
        with exc:
            if exc.code in (403, 429) and exc.headers.get("X-RateLimit-Remaining") == "0":
                raise OSError("Public GitHub API rate limit exhausted") from None
            raise OSError(f"Public GitHub API returned HTTP {exc.code}") from None
    except (URLError, TimeoutError):
        raise OSError("Public GitHub API could not be reached") from None
    if len(body) > 1_048_576:
        raise ValueError("Public GitHub response exceeds the size limit")
    return json.loads(body)


class PublicGitHubIssues:
    def __init__(self, repository, numbers, *, fetch=_get_public_json):
        if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", repository):
            raise ValueError("GitHub repository must use owner/repo")
        owner, name = repository.lower().split("/")
        if name in {".", ".."}:
            raise ValueError("Invalid GitHub repository name")
        numbers = tuple(numbers)
        if not numbers or any(type(value) is not int or value < 1 for value in numbers):
            raise ValueError("Provide positive GitHub issue numbers")
        if len(set(numbers)) != len(numbers):
            raise ValueError("GitHub issue numbers must be unique")
        self.api = f"https://api.github.com/repos/{owner}/{name}"
        self.numbers = {f"{owner}/{name}#{number}": number for number in sorted(numbers)}
        self.identity = f"{self.api}/issues:{','.join(map(str, self.numbers.values()))}"
        self.fetch = fetch

    def read(self):
        return {issue_id: self.get(issue_id) for issue_id in self.numbers}

    def get(self, issue_id):
        number = self.numbers.get(issue_id)
        if number is None:
            return None
        payload = self.fetch(f"{self.api}/issues/{number}")
        if not isinstance(payload, dict):
            raise ValueError("Invalid GitHub issue response")
        if "pull_request" in payload:
            raise ValueError(f"{issue_id} is a pull request")
        repo = payload.get("repository_url")
        if (
            not isinstance(repo, str) or repo.lower() != self.api
            or type(payload.get("number")) is not int or payload["number"] != number
            or type(payload.get("id")) is not int or payload["id"] < 1
        ):
            raise ValueError("GitHub issue identity does not match the request")
        title, body, state = (payload.get(key) for key in ("title", "body", "state"))
        if (
            not isinstance(title, str) or not title.strip() or "body" not in payload
            or (body is not None and not isinstance(body, str)) or state not in ("open", "closed")
        ):
            raise ValueError("Invalid GitHub issue requirements or state")
        requirements = json.dumps([payload["id"], body], ensure_ascii=False).encode()
        # The public issue is an input for exercising the scheduler's sample engine.
        return Issue(issue_id, title, 2, state == "open", hashlib.sha256(requirements).hexdigest())
