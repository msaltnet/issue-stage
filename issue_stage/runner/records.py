"""Append-only facts the bot leaves in Issue and PR comments."""
import json
import re

from ..recovery import encode

PREFIX = "<!-- issue-stage "
SUFFIX = " -->"


def render(record, text):
    """Only identifiers and fixed words belong in record. Free text goes in the visible part."""
    return PREFIX + encode(record).decode("ascii") + SUFFIX + "\n" + text


def parse(comments, bot):
    """Ignore comments by other accounts and any the bot did not leave untouched."""
    rows = []
    for comment in comments:
        first, _, text = (comment["body"] or "").replace("\r\n", "\n").partition("\n")
        if (comment["user"]["login"].lower() != bot.lower() or comment["created_at"] != comment["updated_at"]
                or not first.startswith(PREFIX) or not first.endswith(SUFFIX)):
            continue
        try:
            record = json.loads(first[len(PREFIX):-len(SUFFIX)])
        except ValueError:
            continue
        if type(record) is dict and "type" in record:
            rows.append(dict(record, id=comment["id"], created=comment["created_at"], text=text))
    return rows


def plain(text, limit=4000):
    """Model and repository text cannot forge a record, notify people or flood a thread."""
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", str(text))
    text = text.replace("<!--", "&lt;!--").replace("@", "@\u200b")
    return text if len(text) <= limit else text[:limit] + "…"
