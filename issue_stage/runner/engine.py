"""Move one Issue forward. Every decision is computed from GitHub, never from local files."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from functools import cached_property
from pathlib import Path
import re
import secrets
import tempfile
from threading import BoundedSemaphore, Lock
from time import monotonic
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.parse import quote

from . import mission
from .api import Backoff, pages, revision
from .labels import (APPROVED, AUTO_APPROVED, AUTO_MERGE, BLOCKED, CHECKED, DELEGATED, DONE, History, MANAGED,
                     MISSION, NEEDS_REVIEW, PLANNED, STOPS, VERIFYING, WAITING, WORKING, contract, names, satisfied)
from .config import READY
from .records import parse, plain, render
from .workspace import JobFailed, Moved, Workspace, prompt_version
from ..concurrent import VERIFIERS
from ..quality import FANOUT
from ..recovery import digest
from ..snapshot import InvalidSnapshot, require


SLOTS = BoundedSemaphore(VERIFIERS)
CONTEXT = "issue-stage/local"
TRAILER = "Issue-Stage-Run: "
CRASHES = 3
STEPS = 20
DIFF_LIMIT = 400_000
CI_GRACE = 600
CI_SETTLE = 90
# The Issue list may lag behind a create by this much.
CHILD_SETTLE = 60
# Children recorded under one budget that may never show up before a person has to look.
ORPHANS = 3
OWNERS = {WAITING: "선행 Issue 담당자", PLANNED: "승인자", WORKING: "러너", VERIFYING: "러너",
          NEEDS_REVIEW: "PR 리뷰어", CHECKED: "병합 담당자", DONE: "없음", BLOCKED: "댓글에 적힌 담당자"}
REASONS = {
    "contract": "Issue 양식이나 허용 파일이 올바르지 않습니다. 요청자가 본문을 고쳐 주세요.",
    "budget": "시도 한도를 모두 썼습니다. 승인자가 원인을 확인하고 계속할지 결정해 주세요.",
    "checks": "검사를 통과하지 못했습니다. 담당자가 실패한 검사를 확인해 주세요.",
    "crashed": "같은 단계에서 러너가 반복해서 중단됐습니다. 운영자가 러너 로그를 확인해 주세요.",
    "foreign_branch": "작업 브랜치에 러너가 만들지 않은 커밋만 있습니다. 담당자가 브랜치를 정리해 주세요.",
    "pr_closed": "작업 PR이 병합되지 않은 채 닫혔습니다. 이어서 하려면 PR을 다시 열고, 처음부터 하려면 작업 브랜치를 삭제해 주세요.",
    "pr_changed": "작업 PR의 작성자, 대상 브랜치 또는 표식이 다릅니다. 담당자가 PR을 확인해 주세요.",
    "scope": "PR에 승인되지 않은 파일 변경이 있습니다. 담당자가 해당 변경을 되돌려 주세요.",
    "conflict": "허용된 파일 밖에서 기준 브랜치와 충돌했습니다. 담당자가 해결해 주세요.",
    "dependency": "선행 Issue가 완료되지 않은 채 닫혔거나 순서가 순환합니다. 담당자가 blocked by 관계를 고쳐 주세요.",
    "mission_label": "`human:mission`을 등록된 승인자가 붙이지 않았습니다. 승인자가 뗐다가 다시 붙여 주세요.",
    "mission_off": "이 프로젝트는 Mission을 허용하지 않습니다. 운영자가 `max_children`을 설정해 주세요.",
    "children": "하위 Issue 한도를 모두 썼습니다. 승인자가 진행 상황을 확인하고 계속할지 결정해 주세요.",
    "delegation": "에이전트가 다음 작업을 정하지 못했거나 승인 범위를 벗어난 작업을 제안했습니다. 담당자가 Mission 본문과 하위 Issue를 확인해 주세요.",
    "create": "하위 Issue를 만들지 못했거나, 만들었지만 목록에서 찾을 수 없습니다. 운영자가 봇이 라벨을 붙여 Issue를 만들 수 있는지 확인해 주세요.",
    "mission_conflict": "Mission 브랜치가 기준 브랜치와 충돌했습니다. 담당자가 Mission 브랜치에서 충돌을 해결해 push해 주세요.",
    "child_changed": "하위 Issue가 Mission이 승인한 내용과 다릅니다. 등록된 뒤 본문이 바뀌었거나 Mission Scope 밖의 파일을 포함합니다. 되돌리거나 이 Issue를 닫아 주세요.",
}


class Unsettled(Exception):
    """GitHub is changing under us. Look again next cycle without calling it an error."""


class Registering(Unsettled):
    """A Mission recorded a child that has not appeared yet, which is no fault of anyone."""


class NotAnIssue(InvalidSnapshot):
    """The number belongs to a pull request."""


class Stop(Exception):
    """Finish this turn with the given status."""


def outcome(issue):
    return "open" if issue["state"] == "open" else "done" if satisfied(issue) else "abandoned"


def lineage(issue, labels):
    """(Mission number, child key) an Issue claims to belong to. Anyone can write one, so it grants nothing."""
    return mission.link(issue) if DELEGATED in labels else None


def holds(issue, f):
    """The state, text and labels that f was judged by still stand."""
    labels = names(issue)
    granted = getattr(f, "grant", None)
    claimed = lineage(issue, labels)
    return (labels.isdisjoint(STOPS) and issue["state"] == "open" and revision(issue) == f.revision
            and claimed == f.claimed and (f.link or READY in labels and (MISSION in labels) == f.mission)
            and not (granted and not granted.auto and APPROVED not in labels))


class Facts:
    """One lazily read view of an Issue. Discard it after every write.

    linked=False reads a Mission for its child: links are not followed, so they cannot form a chain or a loop.
    """
    def __init__(self, task, linked=True):
        self.task, self.api = task, task.api
        self.issue = self.api(task.path)
        if "pull_request" in self.issue:
            raise NotAnIssue("issue")
        require(str(self.issue["number"]) == task.number, "issue")
        self.labels = names(self.issue)
        self.stopped = not self.labels.isdisjoint(STOPS)
        self.revision = revision(self.issue)
        self.claimed = lineage(self.issue, self.labels)
        self.link = self.claimed if linked else None
        # The bot creates nothing but children. Text and labels can be edited but the author cannot, so an Issue of
        # ours without a valid link is a damaged child, never other work.
        self.stray = not self.claimed and (self.issue.get("user") or {}).get("login", "").lower() == task.bot.lower()
        # A child never hands out work itself, whichever way it is read.
        self.mission = MISSION in self.labels and not self.claimed and not self.stray
        # The task keeps these: every check of where a PR merges compares against them.
        task.parent = self.link[0] if self.link else None
        task.base = "issue-stage/" + task.parent if self.link else task.project["base"]
        self.assigned = self.issue["state"] == "open" and bool(self.entry if self.link else READY in self.labels)

    @cached_property
    def parent(self):
        """The Mission a child names."""
        return Facts(Task(self.task.ctx, self.task.project, self.link[0]), linked=False)

    @cached_property
    def entry(self):
        """The Mission's own record of this very Issue. Raises Registering while the Mission is still registering."""
        try:
            rows = self.parent.children
        except NotAnIssue:
            return None
        except HTTPError as error:
            if error.code not in (404, 410):
                raise
            return None
        return next((row for row in rows if row["record"]["key"] == self.link[1]
                     and str(row["issue"]["number"]) == self.task.number), None)

    @cached_property
    def sponsor(self):
        """What the Mission lends its child right now, or None."""
        return self.parent.task.backing(self.parent) if self.link else None

    @cached_property
    def backed(self):
        """An approver stands behind this assignment, directly or through the Mission."""
        if self.link:
            return bool(self.sponsor)
        return self.history.approver(self.ready, self.task.policy, self.task.bot)

    @cached_property
    def basis(self):
        """The text an agent judges. A child is judged against its Mission too."""
        return digest([self.revision, self.sponsor["revision"]]) if self.link else self.revision

    @cached_property
    def history(self):
        return History(pages(self.api, self.task.path + "/events"), self.labels)

    @cached_property
    def ready(self):
        if self.link:
            return dict(id=self.entry["record"]["id"], created_at=self.entry["record"]["created"])
        return self.history.latest[READY]

    @cached_property
    def records(self):
        return parse(pages(self.api, self.task.path + "/comments"), self.task.bot)

    def of(self, kind):
        return [row for row in self.records if row["type"] == kind]

    @cached_property
    def unblock(self):
        return self.history.unblocks[-1]["id"] if self.history.unblocks else 0

    @cached_property
    def renewal(self):
        """The last time an approver lifted a block, which also renews the attempt budget."""
        rows = [row["id"] for row in self.history.unblocks
                if self.history.approver(row, self.task.policy, self.task.bot)]
        return rows[-1] if rows else 0

    @cached_property
    def must_block(self):
        """A reason was published but the runner died before adding the label."""
        rows = self.of("blocked")
        return bool(rows) and rows[-1]["unblock"] == self.unblock and rows[-1]["ready"] == self.ready["id"]

    @cached_property
    def base(self):
        return self.api(self.task.at("git/ref/heads/" + self.task.base))["object"]["sha"]

    @cached_property
    def head(self):
        rows = self.api(self.task.at("git/matching-refs/heads/" + self.task.branch))
        rows = [row["object"]["sha"] for row in rows if row["ref"] == "refs/heads/" + self.task.branch]
        return rows[0] if rows else None

    @cached_property
    def pulls(self):
        owner = self.task.repo.split("/")[0]
        return pages(self.api, self.task.at("pulls?state=all&head=" + quote(owner + ":" + self.task.branch, safe="")))

    @cached_property
    def merged(self):
        rows = [p for p in self.pulls if p.get("merged_at") and p["merged_at"] > self.ready["created_at"]
                and p["user"]["login"].lower() == self.task.bot.lower() and p["base"]["ref"] == self.task.base]
        return rows[0] if rows else None

    @cached_property
    def pr(self):
        rows = [p for p in self.pulls if p["state"] == "open"]
        require(len(rows) <= 1, "single open PR")
        return rows[0] if rows else None

    @cached_property
    def rejected(self):
        """A person closed our PR and nobody has asked to go on since."""
        closed = [p for p in self.pulls if p["state"] == "closed" and not p.get("merged_at")]
        if not closed or self.pr:
            return False
        if self.head:
            # Reusing the branch would lose the objections on that PR, so it has to be deleted first.
            known = max((row["pr"] for row in self.of("branch" if self.mission else "start")), default=0)
            return max(p["number"] for p in closed) > known
        resumed = max([self.ready["created_at"]] + [row["created_at"] for row in self.history.unblocks])
        return max(p["closed_at"] for p in closed) >= resumed

    @cached_property
    def comparison(self):
        return self.api(self.task.at(f"compare/{self.base}...{self.head}"))

    @cached_property
    def finished(self):
        """Runs whose result really is on the branch, oldest first."""
        text = "\n".join(row["commit"]["message"] for row in self.comparison["commits"])
        lines = set(text.splitlines())
        return [row for row in self.of("start") if TRAILER + row["run"] in lines]

    @cached_property
    def registered(self):
        """Issues the bot created for this Mission, by the key in their record."""
        records = self.of("child")
        if not records:
            return {}
        found = {}
        # Each child was created after its record, so older Missions drop out of the list. The extra minute keeps
        # a child whose times differ slightly from those of its record.
        since = datetime.strptime(records[0]["created"], "%Y-%m-%dT%H:%M:%SZ") - timedelta(seconds=60)
        for issue in pages(self.api, self.task.at("issues?state=all&sort=created&direction=asc&labels="
                                                  + quote(DELEGATED, safe="") + "&since="
                                                  + quote(since.strftime("%Y-%m-%dT%H:%M:%SZ"), safe=""))):
            parent, key = mission.link(issue) or (None, None)
            if ("pull_request" not in issue and parent == self.task.number
                    and (issue["user"] or {}).get("login", "").lower() == self.task.bot.lower()
                    and (key not in found or issue["number"] < found[key]["number"])):
                found[key] = issue
        if any(row["key"] not in found and self.task.ctx.age(row["created"]) < CHILD_SETTLE for row in records):
            raise Registering()
        return found

    @cached_property
    def children(self):
        """Registered Issues with their records, in the order they were recorded."""
        return [dict(record=row, issue=self.registered[row["key"]]) for row in self.of("child")
                if row["key"] in self.registered]

    @cached_property
    def orphans(self):
        """Records whose Issue never appeared: the runner died, the create failed or the Issue lost its label."""
        return [row for row in self.of("child") if row["key"] not in self.registered]

    @cached_property
    def answered(self):
        """Human reviews that already led to more work."""
        if not self.mission:
            return {row["review"] for row in self.finished}
        batches = {}
        for child in self.children:
            batches.setdefault(child["record"]["batch"], []).append(child)
        # A batch cut short or partly given up covers only some of what the review asked for.
        return {rows[0]["record"]["review"] for rows in batches.values()
                if len(rows) == rows[0]["record"]["size"] and all(outcome(c["issue"]) != "abandoned" for c in rows)}

    @cached_property
    def requested(self):
        """The configured reviewer's request for changes that nothing has answered yet."""
        if self.human and self.human["state"] == "CHANGES_REQUESTED" and self.human["id"] not in self.answered:
            return self.human["id"]
        return None

    @cached_property
    def failures(self):
        """Integration checks that failed on this very head. Lifting a block asks to check it again."""
        rows = [row for row in self.of("checks") if row["head"] == self.head
                and row["unblock"] == self.unblock] if self.mission else []
        return rows[-1]["failed"] if rows else []

    @cached_property
    def changed(self):
        paths = set()
        for row in self.comparison.get("files", []):
            paths |= {row["filename"], row.get("previous_filename", row["filename"])}
        return paths

    @cached_property
    def decisions(self):
        """Everyone's latest review decision on any commit, by login."""
        return {(row["user"] or {}).get("login", "").lower(): row
                for row in pages(self.api, self.task.at(f"pulls/{self.pr['number']}/reviews"))
                if row["state"] in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED")}

    @cached_property
    def human(self):
        """The configured reviewer's decision. Nobody else can approve or order a rework."""
        return self.decisions.get(self.task.project["reviewer"].lower())

    @cached_property
    def objected(self):
        return any(row["state"] == "CHANGES_REQUESTED" for row in self.decisions.values())

    @cached_property
    def verdict(self):
        rows = [row for row in parse(pages(self.api, self.task.at(f"issues/{self.pr['number']}/comments")),
                                     self.task.bot)
                if row["type"] == "review" and row["head"] == self.head and row["revision"] == self.basis]
        return rows[-1] if rows else None

    @cached_property
    def statuses(self):
        rows = pages(self.api, self.task.at(f"commits/{self.head}/statuses"))
        return [row for row in rows if row["context"] == CONTEXT
                and (row["creator"] or {}).get("login", "").lower() == self.task.bot.lower()]

    def posted(self, state, text):
        return any(row["state"] == state and row["description"] == self.task.describe(text) for row in self.statuses)

    def latest(self, state, text):
        return bool(self.statuses) and self.statuses[0]["state"] == state \
            and self.statuses[0]["description"] == self.task.describe(text)

    @cached_property
    def blockers(self):
        """Open prerequisites. Raises Stop("dependency") when waiting can never end."""
        if not self.task.ctx.dependencies:
            return []
        seen, queue, waiting = set(), [(self.task.repo, self.task.number)], []
        while queue:
            repo, number = queue.pop()
            for row in pages(self.api, f"{repo}/issues/{number}/dependencies/blocked_by"):
                owner = "/".join(row["repository_url"].split("/")[-2:])
                key = owner, str(row["number"])
                direct = (repo, number) == (self.task.repo, self.task.number)
                if direct and row["state"] == "closed" and not satisfied(row):
                    raise Stop("dependency")
                if row["state"] == "closed":
                    continue
                if key == (self.task.repo, self.task.number):
                    raise Stop("dependency")
                if direct:
                    waiting.append(f"{owner}#{row['number']}")
                if key not in seen and len(seen) < 50:
                    seen.add(key)
                    queue.append(key)
        return waiting


class Decision(SimpleNamespace):
    def __init__(self, stage, action=None, status=None, extras=(), **fields):
        super().__init__(stage=stage, action=action, extras=frozenset(extras), **fields)
        self.status = status or (stage or "none").removeprefix("agent:").replace("-", "_").upper()


class Task:
    def __init__(self, ctx, project, number):
        self.ctx, self.project, self.number = ctx, project, number
        self.config, self.api = ctx.config, ctx.api
        self.policy = project["label_approval"]
        self.repo, self.base, self.parent = project["repo"], project["base"], None
        self.branch = "issue-stage/" + number
        self.bot = self.config["github"]["bot"]
        self.path = f"{self.repo}/issues/{number}"
        self.marker = f"<!-- issue-stage-pr:{digest([self.repo, number])} -->"
        self.lease = None
        self.lock = Lock()
        self.checked = self.trusted = 0

    def at(self, suffix):
        return self.repo + "/" + suffix

    def describe(self, text):
        return f"Issue Stage #{self.number} {text}"

    # --- decide -------------------------------------------------------------------------------

    def decide(self, f):
        if f.stopped:
            return Decision(None, status="STOPPED")
        if not f.assigned:
            return Decision(None, status="RELEASED")
        if f.merged:
            return Decision(DONE, "finish", extras=f.labels & {AUTO_APPROVED, AUTO_MERGE})
        if BLOCKED in f.labels or f.must_block:
            return Decision(BLOCKED, extras=f.labels & {AUTO_APPROVED})
        if f.link and not f.sponsor:
            return Decision(None, status="SUSPENDED")
        try:
            return self.progress(f)
        except Stop as reason:
            return Decision(BLOCKED, "block", reason=str(reason), detail="")

    def progress(self, f):
        if f.stray:
            raise Stop("child_changed")
        try:
            task = f.contract = contract(f.issue, self.policy)
        except InvalidSnapshot as error:
            return Decision(BLOCKED, "block", reason="contract", detail=str(error))
        if f.mission:
            return self.steer(f, task)
        if f.link and (f.entry["record"]["revision"] != self.original(f.issue)
                       or not set(task["files"]) <= set(f.sponsor["files"])):
            raise Stop("child_changed")
        if f.rejected:
            raise Stop("pr_closed")
        if f.head and not f.finished:
            raise Stop("foreign_branch")
        if not f.head and f.blockers:
            return Decision(WAITING, waiting=f.blockers)
        plan = self.plan(f)
        grant = plan and self.grant(f, plan)
        # A person approves the request itself. The agent only judged it against one base.
        if not plan or grant and grant.auto and not f.head and plan["base"] != f.base:
            return Decision(None, "plan", status="PENDING")
        f.moved = plan["base"] != f.base
        if not grant:
            return Decision(PLANNED)
        extras = {AUTO_APPROVED} if grant.auto else set()
        f.grant = grant
        budget = f"{grant.id}:{f.renewal}"
        used = sum(row["budget"] == budget for row in f.of("start"))

        def implement(kind, review=None):
            if used >= self.policy["max_attempts"]:
                raise Stop("budget")
            return Decision(WORKING, "implement", extras=extras, kind=kind, review=review, budget=budget,
                            attempt=used + 1)

        if not f.head or f.finished[-1]["revision"] != task["revision"]:
            return implement("implement" if not f.head else "rework")
        return self.pull(f, task, extras, implement, merge=True)

    def original(self, issue):
        """What a child's record holds. GitHub's editor saves CRLF, which would make a restored text look changed."""
        return digest([issue["title"], (issue["body"] or "").replace("\r\n", "\n")])

    def commissioned(self, f):
        """Only an approver can let the agent create Issues."""
        marked = f.history.latest.get(MISSION, {})
        return marked.get("event") == "labeled" and f.history.approver(marked, self.policy, self.bot)

    def sanction(self, f):
        """The Mission's plan and the approval it has now. The Mission and its children both rest on this."""
        if not self.commissioned(f):
            raise Stop("mission_label")
        if "max_children" not in self.policy:
            raise Stop("mission_off")
        plan = self.plan(f)
        return plan, plan and self.grant(f, plan)

    def backing(self, f):
        """What this Mission lends its children, or None while it may not run itself."""
        if f.stopped or not f.assigned or not f.mission:
            return None
        try:
            task = f.contract = contract(f.issue, self.policy)
        except InvalidSnapshot:
            return None
        try:
            _, f.grant = self.sanction(f)
        except Stop:
            return None
        return f.grant and dict(files=task["files"], revision=f.revision, title=f.issue["title"],
                                description=f.issue["body"])

    def steer(self, f, task):
        """A Mission writes no code. It hands out child Issues until its own criteria are met."""
        plan, grant = self.sanction(f)
        if f.rejected:
            raise Stop("pr_closed")
        if f.head and not f.of("branch"):
            raise Stop("foreign_branch")
        if not f.head and f.blockers:
            return Decision(WAITING, waiting=f.blockers)
        if not plan or grant and grant.auto and not f.head and plan["base"] != f.base:
            return Decision(None, "plan", status="PENDING")
        f.moved = plan["base"] != f.base
        if not grant:
            return Decision(PLANNED)
        extras = {AUTO_APPROVED} if grant.auto else set()
        f.grant = grant
        budget = f"{grant.id}:{f.renewal}"
        waiting = [f"{self.repo}#{row['issue']['number']}" for row in f.children if row["issue"]["state"] == "open"]
        if waiting:
            return Decision(WORKING, status="DELEGATED", extras=extras, waiting=waiting)
        if f.head and f.comparison["behind_by"]:
            return Decision(WORKING, "sync", extras=extras)

        def delegate(kind="implement", review=None):
            # They do not use up max_children, so without this the agent would be asked forever.
            if sum(row["budget"] == budget for row in f.orphans) >= ORPHANS:
                raise Stop("create")
            used = sum(row["record"]["budget"] == budget for row in f.children)
            return Decision(WORKING, "delegate", extras=extras, kind=kind, review=review, budget=budget,
                            room=max(0, self.policy["max_children"] - used))

        # Asked before completeness: work that moved the branch may have covered only part of the review.
        if f.head and f.pr and f.requested:
            return delegate("rework", f.requested)
        if f.head and f.failures:
            return delegate("checks")
        if not f.head or not any(row["head"] == f.head and row["revision"] == f.revision for row in f.of("complete")):
            return delegate()
        return self.pull(f, task, extras, delegate, merge=False)

    def pull(self, f, task, extras, rework, merge):
        """From a finished branch to its merge. rework(kind, review) asks for more changes."""
        if not f.pr:
            return Decision(WORKING, "open_pr", extras=extras)
        pr = f.pr
        if (pr["user"]["login"].lower() != self.bot.lower() or pr["base"]["ref"] != self.base
                or pr["head"]["repo"]["full_name"].lower() != self.repo.lower() or self.marker not in (pr["body"] or "")):
            raise Stop("pr_changed")
        if pr["head"]["sha"] != f.head:
            raise Unsettled()
        if not f.changed <= set(task["files"]):
            raise Stop("scope")
        human = f.human
        if f.requested:
            return rework("rework", f.requested)
        if f.comparison["behind_by"]:
            return Decision(VERIFYING, "sync", extras=extras, implement=rework)
        # A Mission gets here with a failed head only to try it again, whatever passed before.
        if not f.posted("pending", "checks passed") or f.mission and f.latest("failure", "checks failed"):
            return Decision(VERIFYING, "check", extras=extras)
        if not f.verdict:
            return Decision(VERIFYING, "review", extras=extras)
        if f.verdict["verdict"] == "changes":
            return rework("rework")
        # Once a person has reviewed this PR, the merge is theirs too.
        if merge and f.verdict["verdict"] == "auto" and self.policy["auto_merge"] and not human and not f.objected:
            extras |= {AUTO_MERGE}
            if not f.latest("success", "auto review passed"):
                return Decision(CHECKED, "accept", extras=extras)
            if f.blockers:
                return Decision(CHECKED, status="WAITING", extras=extras)
            return Decision(CHECKED, "merge", extras=extras)
        if human and human["state"] == "APPROVED" and human["commit_id"] == f.head:
            if not f.latest("success", f"review {human['id']} checked"):
                return Decision(VERIFYING, "recheck", extras=extras, review=human["id"])
            return Decision(CHECKED, extras=extras)
        if not f.latest("pending", "checks passed"):
            return Decision(NEEDS_REVIEW, "withhold", extras=extras)
        return Decision(NEEDS_REVIEW, extras=extras)

    def plan_key(self, f):
        """Changing the request, its assignment, a stop or the operator policy needs a new plan."""
        # A plan to write one change says nothing about handing out several.
        return digest([self.config["github"], self.config["agent"], self.project, self.number, f.contract,
                       f.ready["id"], f.history.stop, *(["mission"] if f.mission else []),
                       *(["child", f.basis] if f.link else [])])

    def plan(self, f):
        key = self.plan_key(f)
        rows = [row for row in f.of("plan") if row["key"] == key]
        return rows[-1] if rows else None

    def grant(self, f, plan):
        event = f.history.latest.get(APPROVED)
        if APPROVED in f.labels and f.history.approver(event, self.policy, self.bot) \
                and plan["created"] < event["created_at"]:
            return SimpleNamespace(id=event["id"], auto=False)
        if plan["verdict"] == "auto" and self.policy["auto_approve"] and f.backed:
            return SimpleNamespace(id=f.ready["id"], auto=True)
        return None

    def delegated(self, f):
        """None when an approver saw exactly this text and asked for it, otherwise why not."""
        if not self.policy["auto_approve"]:
            return "이 프로젝트는 모든 계획을 사람이 승인합니다."
        if f.link:
            # Its text is held to the record. Anyone can lift a stop, so that takes an approver.
            return "이 하위 Issue를 중지한 적이 있어 승인자의 확인이 필요합니다." if f.history.stop else None
        if not f.backed:
            return "등록된 승인자가 `human:ready`를 붙이지 않았습니다."
        if f.history.stop > f.ready["id"]:
            return "중지한 뒤에 `human:ready`를 다시 붙이지 않았습니다."
        owner, name = self.repo.split("/")
        try:
            row = self.api.graphql("query($owner:String!,$name:String!,$number:Int!){repository(owner:$owner,"
                                   "name:$name){issue(number:$number){lastEditedAt}}}",
                                   dict(owner=owner, name=name, number=int(self.number)))["repository"]["issue"]
            edited = row["lastEditedAt"]
        except (InvalidSnapshot, HTTPError, KeyError, TypeError):
            return "본문을 언제 고쳤는지 확인하지 못했습니다."
        if f.history.renamed > f.ready["id"] or edited is not None and edited >= f.ready["created_at"]:
            return "`human:ready`를 붙인 뒤에 Issue가 바뀌었습니다."
        return None

    # --- act ----------------------------------------------------------------------------------

    def advance(self, claims):
        """Take the Issue, move it until someone else has to act, then give it back."""
        self.lease = claims.acquire(self.number)
        if not self.lease:
            return Decision(None, status="BUSY")
        try:
            for _ in range(STEPS):
                f = Facts(self)
                d = self.decide(f)
                if not d.action and not self.difference(f, d):
                    self.report(f, d)
                    return d
                writing = d.action in ("implement", "sync")
                crashes = self.lease.mark(d.action or "labels", self.step_head(f), f.contract["files"] if writing else [])
                require(self.lease.alive(), "claim")
                if crashes >= CRASHES and d.action not in ("block", "finish") and not f.stopped and f.assigned:
                    d = Decision(BLOCKED, "block", reason="crashed", detail=d.action or "labels")
                if writing and self.lease.rivals(f.contract["files"]):
                    return Decision(d.stage, status="OVERLAP")
                self.report(f, d)
                if d.action != "block":
                    # The reason comes first, so a blocked label never lacks an explanation.
                    self.relabel(f, d)
                if d.action:
                    getattr(self, "do_" + d.action)(f, d)
                if d.action == "finish":
                    return d
            raise Unsettled()
        except (Unsettled, Moved):
            return Decision(None, status="SETTLING")
        finally:
            self.lease.release()

    def step_head(self, f):
        # The branch of a finished Mission is gone, and a suspended child needs neither.
        return (f.head or f.base) if f.assigned and not f.stopped and (f.sponsor or not f.link) else ""

    def report(self, f, d):
        fields = dict(stage=d.stage, status=d.status, action=d.action, next=OWNERS.get(d.stage),
                      parent=int(self.parent) if self.parent else None)
        if d.stage == CHECKED and AUTO_MERGE in d.extras:
            fields["next"] = "러너"
        for key in ("attempt", "reason", "detail", "waiting", "kind"):
            fields[key] = getattr(d, key, None)
        if f.assigned and not f.stopped:
            fields.update(title=f.issue["title"], head=f.head, pr=(f.merged or f.pr or {}).get("number"))
        # None clears what an earlier step left behind.
        self.ctx.journal.issue(self.repo, self.number, error=None, **fields)

    def difference(self, f, d):
        wanted = {d.stage, *d.extras} - {None}
        current = f.labels & MANAGED
        return [(True, name) for name in sorted(wanted - current)] + \
            [(False, name) for name in sorted(current - wanted)]

    def relabel(self, f, d):
        for add, name in self.difference(f, d):
            if add:
                self.write(self.path + "/labels", dict(labels=[name]))
            else:
                try:
                    self.write(self.path + "/labels/" + quote(name, safe=""), method="DELETE")
                except HTTPError as error:
                    if error.code != 404:
                        raise

    def write(self, path, payload=None, method=None):
        require(self.ctx.enabled() and self.lease.keep(), "write permission")
        return self.api(path, payload, method)

    def comment(self, number, record, text):
        self.write(self.at(f"issues/{number}/comments"), dict(body=render(record, text)))

    def status(self, f, state, text, sha=None):
        self.write(self.at("statuses/" + (sha or f.head)), dict(state=state, context=CONTEXT,
                                                              description=self.describe(text)))

    def altered(self, f, fresh):
        """The request, its assignment or the Mission behind it is not what it was."""
        return (fresh.stopped or not fresh.assigned or fresh.revision != f.revision or fresh.link != f.link
                or fresh.link and not fresh.sponsor)

    def confirm(self, f, created=None):
        """Nothing that justified this step may have changed while it ran. created: the branch this step made."""
        fresh = Facts(self)
        require(self.ctx.enabled() and self.lease.keep(), "write permission")
        if self.altered(f, fresh) or fresh.head != (created or f.head):
            raise Unsettled()
        if fresh.mission != f.mission or f.mission and not self.commissioned(fresh):
            raise Unsettled()
        fresh.contract = f.contract
        plan = self.plan(fresh)
        grant = plan and self.grant(fresh, plan)
        if not grant or grant.id != f.grant.id:
            raise Unsettled()

    def guard(self, f):
        """Checked twice a second inside jobs: keep the claim and notice a stop or an edit."""
        self.checked = 0
        self.trusted = monotonic()

        def allowed():
            if not self.ctx.enabled():
                return False
            with self.lock:
                if not self.lease.keep():
                    return False
                if monotonic() >= self.checked:
                    self.checked = monotonic() + min(15, self.config["runner"]["interval_seconds"])
                    try:
                        held = holds(self.api(self.path), f) \
                            and (not f.link or holds(self.api(f.parent.task.path), f.parent))
                    except (Backoff, OSError):
                        # One failed read must not waste a long run, but silence is not consent.
                        return monotonic() - self.trusted < 120
                    self.trusted = monotonic() if held else float("-inf")
                return self.trusted != float("-inf")
        return allowed

    def workspace(self, f, temp, run):
        def output(title, text):
            self.ctx.journal.output(self.repo, self.number, run, title, text)
        return Workspace(self.config, self.project, Path(temp) / "repo", self.api.token, self.guard(f),
                         self.ctx.session, output)

    def tests(self, workspace):
        def run(gate):
            with SLOTS:
                try:
                    workspace.check(gate)
                    return "PASS"
                except JobFailed:
                    return "FAIL"
        with ThreadPoolExecutor(3) as pool:
            return dict(zip(FANOUT, pool.map(run, FANOUT)))

    def details(self, f):
        task = dict(title=f.issue["title"], description=f.issue["body"], files=f.contract["files"],
                    acceptance=f.contract["acceptance"])
        if f.link:
            task["mission"] = dict(title=f.sponsor["title"], description=f.sponsor["description"])
        return task

    def do_block(self, f, d):
        text = f"**진행을 멈췄습니다.** {REASONS[d.reason]}\n"
        if d.detail:
            text += f"\n- 상세: {plain(d.detail, 500)}\n"
        text += f"\n해결한 뒤 `{BLOCKED}` 라벨을 떼면 이어서 진행합니다."
        self.comment(self.number, dict(type="blocked", reason=d.reason, unblock=f.unblock, ready=f.ready["id"]), text)

    def do_plan(self, f, d):
        with tempfile.TemporaryDirectory() as temp:
            why = self.delegated(f)
            answer = None
            if why is None:
                workspace = self.workspace(f, temp, "plan-" + secrets.token_hex(4))
                workspace.preflight()
                workspace.checkout(self.base, f.base)
                kind = "mission-plan" if f.mission else "child-plan" if f.link else "plan"
                answer = workspace.ask(kind, self.details(f))
                why = "에이전트의 판단을 얻지 못했습니다."
        auto = False
        summary = ""
        if answer and type(answer.get("needs_human")) is bool and type(answer.get("reason")) is str:
            auto, why = not answer["needs_human"], answer["reason"]
            summary = str(answer.get("summary", ""))
        fresh = Facts(self)
        if self.altered(f, fresh):
            raise Unsettled()
        paths = ", ".join(f"`{path}`" for path in f.contract["files"])
        limits = f"최대 {self.policy['max_attempts']}회 시도, UT·E2E·Docs 검사 후 Draft PR"
        if f.mission:
            limits = f"하위 Issue 최대 {self.policy['max_children']}개, 통합 검사 뒤 Draft PR, 병합은 사람"
        text = (f"**Issue #{self.number} 실행 계획**\n\n- 변경 허용 파일: {paths}\n- 기준: `{self.base}` `{f.base}`\n"
                f"- {limits}\n")
        if summary:
            text += f"- 구현 방향: {plain(summary, 2000)}\n"
        if auto:
            text += (f"\n**자동 승인:** 사람의 승인이 필요하지 않다고 판단해 바로 진행합니다. {plain(why, 1000)}\n\n"
                     "중단하려면 `human:stop`을 붙이세요.")
        else:
            text += (f"\n**승인 필요:** {plain(why, 1000)}\n\n본문과 계획을 확인한 승인자가 `{APPROVED}`를 붙이면 진행합니다. "
                     "이미 붙어 있다면 뗐다가 다시 붙이세요.")
        self.comment(self.number, dict(type="plan", key=self.plan_key(f), base=f.base,
                                       verdict="auto" if auto else "human"), text)

    def feedback(self, f, d):
        if d.kind == "implement":
            return []
        # One delegation answers both a review and failed checks, so it has to hear of both.
        failed = ["통합 검사 실패: " + ", ".join(f.failures)] if f.failures else []
        if d.review:
            rows = pages(self.api, self.at(f"pulls/{f.pr['number']}/reviews/{d.review}/comments"))
            return [f.human["body"] or ""] + [f"{r['path']}:{r.get('line') or ''} {r['body']}" for r in rows] + failed
        if failed:
            return failed
        return [f.verdict["text"]] if f.pr and f.verdict and f.verdict["verdict"] == "changes" else []

    def do_delegate(self, f, d):
        """Ask what is left, then hand it out. Nothing is written until the whole answer has been accepted."""
        notes = self.feedback(f, d)
        rows = [dict(number=row["issue"]["number"], title=row["issue"]["title"], state=outcome(row["issue"]))
                for row in f.children]
        with tempfile.TemporaryDirectory() as temp:
            workspace = self.workspace(f, temp, "delegate-" + secrets.token_hex(4))
            workspace.preflight()
            workspace.checkout(self.branch if f.head else self.base, f.head or f.base)
            answer = workspace.ask("delegate", dict(self.details(f), children=rows, feedback=notes, room=d.room))
        self.confirm(f)
        children = mission.proposal(answer, f.contract["files"], bool(notes))
        reason = answer["reason"] if answer and type(answer.get("reason")) is str else ""
        if children is None or not children and not (f.head and f.changed):
            return self.do_block(f, Decision(BLOCKED, "block", reason="delegation", detail=reason))
        if len(children) > d.room:
            return self.do_block(f, Decision(BLOCKED, "block", reason="children", detail=reason))
        if not children:
            return self.comment(self.number, dict(type="complete", head=f.head, revision=f.revision),
                                f"완료 조건을 모두 채웠다고 판단해 통합 검사로 넘어갑니다. {plain(reason, 1000)}\n\n"
                                f"- 대상 커밋: `{f.head}`")
        if not f.head:
            self.comment(self.number, dict(type="branch", base=f.base, pr=self.closed(f)),
                         f"하위 작업을 모을 브랜치 `{self.branch}`를 `{self.base}` `{f.base}`에서 만듭니다.")
            try:
                self.write(self.at("git/refs"), dict(ref="refs/heads/" + self.branch, sha=f.base))
            except HTTPError as error:
                if error.code != 422:
                    raise
                raise Unsettled() from None
        batch = secrets.token_hex(8)
        for child in children:
            # Each child is a new use of the approval, so a stop also ends a half-registered batch.
            self.confirm(f, f.head or f.base)
            key = secrets.token_hex(8)
            title, body = mission.render(self.number, key, child)
            # Recorded first, so an Issue without a record is never ours. A record without an Issue is ignored.
            self.comment(self.number, dict(type="child", key=key, revision=digest([title, body]), budget=d.budget,
                                           review=d.review, batch=batch, size=len(children)),
                         f"하위 Issue를 등록합니다: {plain(title)}\n\n- 이유: {plain(reason, 1000)}")
            try:
                self.write(self.at("issues"), dict(title=title, body=body, labels=[DELEGATED]))
            except HTTPError as error:
                if error.code not in (403, 404, 410, 422):
                    raise
                return self.do_block(f, Decision(BLOCKED, "block", reason="create", detail=f"HTTP {error.code}"))

    def closed(self, f):
        """The newest closed PR of this branch name. Work that starts now is not bound by it."""
        return max((p["number"] for p in f.pulls if p["state"] == "closed"), default=0)

    def do_implement(self, f, d, conflict=False):
        run = secrets.token_hex(8)
        with tempfile.TemporaryDirectory() as temp:
            workspace = self.workspace(f, temp, run)
            workspace.preflight()
            data = dict(self.details(f), feedback=self.feedback(f, d), conflicts=[])
            # Everything that can fail for outside reasons comes before the attempt is counted.
            workspace.checkout(self.branch if f.head else self.base, f.head or f.base, full=conflict)
            if conflict:
                data["conflicts"] = workspace.merge(self.base, f.base)
            self.confirm(f)
            moved = f" 계획 이후 `{self.base}`가 바뀌어 `{f.base}`에서 시작합니다." if f.moved and not f.head else ""
            self.comment(self.number, dict(type="start", run=run, budget=d.budget, attempt=d.attempt,
                                           revision=f.revision, head=f.head or f.base, review=d.review,
                                           pr=self.closed(f), prompts=prompt_version()),
                         f"구현을 시작했습니다. {self.policy['max_attempts']}회 중 {d.attempt}번째 시도입니다. "
                         f"러너 `{self.ctx.journal.name}`, 실행 `{run}`{moved and '.' + moved}")
            candidate = workspace.implement(d.kind, data, f.contract["files"],
                                            f"Issue #{self.number}: apply approved change\n\n{TRAILER}{run}",
                                            data["conflicts"])
            checks = self.tests(workspace)
            if set(checks.values()) != {"PASS"}:
                return self.failed(f, checks, candidate)
            self.confirm(f)
            workspace.push(self.branch, f.head)
        self.status(f, "pending", "checks passed", candidate)

    def failed(self, f, checks, sha):
        evidence = " · ".join(f"{gate} {checks[gate]}" for gate in FANOUT)
        self.do_block(f, Decision(BLOCKED, "block", reason="checks", detail=f"{evidence}, 커밋 {sha}"))

    def do_open_pr(self, f, d):
        self.confirm(f)
        # "Fix #12" in a title could close another Issue when this is merged.
        title = re.sub(r"#(?=\d)", "", f.issue["title"])
        self.write(self.at("pulls"), dict(title=f"Issue #{self.number}: {title}"[:250], head=self.branch,
                                          base=self.base, draft=True, body=f"Refs #{self.number}\n\n{self.marker}"))

    def do_sync(self, f, d):
        """New base commits always produce a new head, so every earlier review stops counting."""
        with tempfile.TemporaryDirectory() as temp:
            workspace = self.workspace(f, temp, "sync-" + secrets.token_hex(4))
            workspace.checkout(self.branch, f.head, full=True)
            conflicts = workspace.merge(self.base, f.base)
            if not conflicts:
                workspace.commit(f"Merge {self.base} into {self.branch}")
                self.confirm(f)
                workspace.push(self.branch, f.head)
                return
        if f.mission:
            return self.do_block(f, Decision(BLOCKED, "block", reason="mission_conflict", detail=", ".join(conflicts)))
        if not set(conflicts) <= set(f.contract["files"]):
            return self.do_block(f, Decision(BLOCKED, "block", reason="conflict", detail=", ".join(conflicts)))
        try:
            step = d.implement("rework")
        except Stop as reason:
            return self.do_block(f, Decision(BLOCKED, "block", reason=str(reason), detail="기준 브랜치와 충돌"))
        self.do_implement(f, step, conflict=True)

    def verify(self, f, state, text):
        with tempfile.TemporaryDirectory() as temp:
            workspace = self.workspace(f, temp, "check-" + secrets.token_hex(4))
            workspace.preflight()
            workspace.checkout(self.branch, f.head)
            checks = self.tests(workspace)
        self.confirm(f)
        if set(checks.values()) == {"PASS"}:
            return self.status(f, state, text)
        self.status(f, "failure", "checks failed")
        if not f.mission:
            return self.failed(f, checks, f.head)
        failed = [gate for gate in FANOUT if checks[gate] != "PASS"]
        self.comment(self.number, dict(type="checks", head=f.head, failed=failed, unblock=f.unblock),
                     f"통합 검사를 통과하지 못했습니다. 실패: {', '.join(failed)}. 수정 작업을 정합니다.\n\n"
                     f"- 대상 커밋: `{f.head}`")

    def do_check(self, f, d):
        self.verify(f, "pending", "checks passed")

    def do_recheck(self, f, d):
        self.verify(f, "success", f"review {d.review} checked")

    def do_withhold(self, f, d):
        self.status(f, "pending", "checks passed")

    def do_accept(self, f, d):
        self.confirm(f)
        self.status(f, "success", "auto review passed")

    def do_review(self, f, d):
        with tempfile.TemporaryDirectory() as temp:
            workspace = self.workspace(f, temp, "review-" + secrets.token_hex(4))
            workspace.preflight()
            workspace.checkout(self.branch, f.head)
            workspace.fetch(self.base, f.base, "--depth=1")
            diff = workspace.diff(f.base)
            answer = workspace.ask("child-review" if f.link else "review", dict(self.details(f), diff=diff)) \
                if len(diff) <= DIFF_LIMIT else None
        self.confirm(f)
        verdict, reason, findings = "human", "에이전트의 판단을 얻지 못했습니다.", []
        if (answer and answer.get("verdict") in ("changes", "pass") and type(answer.get("needs_human")) is bool
                and type(answer.get("reason")) is str and type(answer.get("findings", [])) is list):
            reason, findings = answer["reason"], [str(row) for row in answer.get("findings", [])][:30]
            if answer["verdict"] == "changes":
                verdict = "changes" if findings else "human"
            elif not answer["needs_human"]:
                verdict = "auto"
        self.judge(f, verdict, reason, findings)

    def judge(self, f, verdict, reason, findings=()):
        titles = dict(changes="수정이 필요합니다.", human="사람의 리뷰가 필요합니다.", auto="사람의 리뷰가 필요하지 않습니다.")
        text = f"**에이전트 리뷰:** {titles[verdict]} {plain(reason, 1000)}\n\n- 대상 커밋: `{f.head}`\n"
        text += "".join(f"- {plain(row, 1000)}\n" for row in findings)
        self.comment(f.pr["number"], dict(type="review", head=f.head, revision=f.basis, verdict=verdict), text)

    def ci(self, f):
        """FAIL, PENDING or PASS over every status and check run on the head."""
        statuses = self.api(self.at(f"commits/{f.head}/status?per_page=100"))
        checks = self.api(self.at(f"commits/{f.head}/check-runs?per_page=100"))
        rows, runs = [row["state"] for row in statuses["statuses"]], checks["check_runs"]
        if statuses.get("total_count", 0) > len(rows) or checks.get("total_count", 0) > len(runs):
            return "FAIL"
        rows += [(row["conclusion"] or "failure") if row["status"] == "completed" else "pending" for row in runs]
        if any(row not in ("success", "pending", "neutral", "skipped") for row in rows):
            return "FAIL"
        return "PENDING" if "pending" in rows else "PASS"

    def settling(self, f, fresh):
        """CI often skips drafts, so checks may only be created after the PR became ready."""
        ready = [row["created_at"] for row in pages(self.api, self.at(f"issues/{f.pr['number']}/events"))
                 if row["event"] == "ready_for_review"]
        pushed = fresh.statuses[-1]["created_at"]
        return self.ctx.age(max([pushed, *ready])) < CI_SETTLE

    def do_merge(self, f, d):
        turn = self.lease.claims.acquire("merge")
        if not turn:
            raise Unsettled()
        try:
            self.confirm(f)
            # Another merge may have landed while we waited for our turn.
            fresh = Facts(self)
            again = self.decide(fresh)
            if again.action != "merge" or fresh.head != f.head:
                return
            pr = self.api(self.at(f"pulls/{f.pr['number']}"))
            if pr["head"]["sha"] != f.head:
                raise Unsettled()
            if pr["draft"]:
                require(self.ctx.enabled() and self.lease.keep(), "write permission")
                self.api.graphql("mutation($id:ID!){markPullRequestReadyForReview(input:{pullRequestId:$id})"
                                 "{pullRequest{isDraft}}}", dict(id=pr["node_id"]))
                return
            state, ci = pr.get("mergeable_state"), self.ci(f)
            if ci == "FAIL":
                return self.judge(f, "human", "CI가 실패했거나 결과를 모두 확인할 수 없습니다.")
            if self.settling(f, fresh):
                raise Unsettled()
            if ci == "PENDING" or state in (None, "unknown", "behind", "dirty"):
                raise Unsettled()
            if state not in ("clean", "has_hooks", "unstable"):
                # A required check may not have been registered yet.
                accepted = next(row["created_at"] for row in fresh.statuses if row["state"] == "success")
                if self.ctx.age(accepted) < CI_GRACE:
                    raise Unsettled()
                return self.judge(f, "human", "브랜치 보호 규칙이 자동 병합을 허용하지 않습니다.")
            # The reads above take time. A retargeted PR would land where nobody approved it.
            last = self.api(self.at(f"pulls/{pr['number']}"))
            if last["base"]["ref"] != self.base or last["head"]["sha"] != f.head:
                raise Unsettled()
            require(turn.alive(), "merge turn")
            try:
                self.write(self.at(f"pulls/{pr['number']}/merge"),
                           dict(sha=f.head, merge_method=self.policy["merge_method"],
                                commit_title=f"Issue #{self.number} (#{pr['number']})",
                                commit_message=f"Reviewed commit {f.head}"), "PUT")
            except HTTPError as error:
                if error.code in (403, 404, 405, 422):
                    return self.judge(f, "human", "GitHub가 자동 병합을 거부했습니다.")
                raise Unsettled() from None
        finally:
            turn.release()

    def do_finish(self, f, d):
        if f.head and f.head == f.merged["head"]["sha"]:
            self.lease.claims.delete_branch(self.branch, f.head)
        self.write(self.path, dict(state="closed", state_reason="completed"), "PATCH")
