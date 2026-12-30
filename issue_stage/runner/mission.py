"""Pure rules of a Mission: the child Issues it may create and how they point back to it."""
import re

from .labels import contract
from .records import plain
from ..snapshot import InvalidSnapshot

LINK = re.compile(r"<!-- issue-stage-child:([1-9][0-9]*):([0-9a-f]{16}) -->")
MAX_CHILDREN = MAX_CRITERIA = 10


def link(issue):
    """(Mission number, child key) from the first body line, or None."""
    match = LINK.fullmatch((issue["body"] or "").partition("\n")[0].rstrip("\r"))
    return match.groups() if match else None


def render(parent, key, child):
    """Title and body of a child, in the form of any other Issue."""
    body = [f"<!-- issue-stage-child:{parent}:{key} -->",
            f"Mission #{parent}의 하위 작업입니다. 제목이나 본문을 고치면 진행이 멈춥니다.",
            "", "## Goal", child["goal"],
            "## Scope", *(f"- {path}" for path in child["files"]),
            "## Acceptance Criteria", *(f"- AC-{i}: {text}" for i, text in enumerate(child["acceptance"], 1))]
    return child["title"], "\n".join(body)


def _line(text, limit):
    """Model text on one line, so it cannot add a heading, a criterion or a record."""
    if type(text) is not str:
        return ""
    try:
        text.encode()
    except UnicodeEncodeError:
        # A lone surrogate from a JSON escape. GitHub could not store it as recorded.
        return ""
    return plain(" ".join(text.split()), limit).strip()


def _child(row, files):
    if type(row) is not dict:
        return None
    paths, criteria = row.get("files"), row.get("acceptance")
    if not (type(paths) is list and all(type(path) is str and path in files for path in paths)
            and type(criteria) is list and 0 < len(criteria) <= MAX_CRITERIA):
        return None
    # "Fix #12" in a title could close another Issue, as in engine.do_open_pr.
    child = dict(title=re.sub(r"#+(?=\d)", "", _line(row.get("title"), 200)), goal=_line(row.get("goal"), 2000),
                 files=list(paths), acceptance=[_line(text, 500) for text in criteria])
    if not (child["title"] and child["goal"] and all(child["acceptance"])):
        return None
    # The child must read back as the same task once it is an Issue.
    title, body = render("1", "0" * 16, child)
    try:
        task = contract(dict(title=title, body=body), dict(allowed_files=files))
    except InvalidSnapshot:
        return None
    return child if task["files"] == child["files"] else None


def proposal(answer, files, pending):
    """Children to create, [] when the Mission is complete, None for an unusable answer.

    pending means someone asked for changes, so "complete" does not answer it.
    """
    if not (type(answer) is dict and type(answer.get("complete")) is bool
            and type(answer.get("reason")) is str and type(answer.get("children")) is list):
        return None
    rows = answer["children"]
    if answer["complete"]:
        return None if rows or pending else []
    if not 0 < len(rows) <= MAX_CHILDREN:
        return None
    children = [_child(row, files) for row in rows]
    return None if None in children else children
