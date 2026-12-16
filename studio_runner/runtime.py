"""Local scheduling pilot for synthetic issues and a deterministic fixture engine."""

import fcntl
import hashlib
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Issue:
    id: str
    title: str
    target: int
    open: bool
    requirements_digest: str | None = None

    @property
    def revision(self):
        fields = [self.title, self.target]
        if self.requirements_digest is not None:
            fields.append(self.requirements_digest)
        requirements = json.dumps(fields, ensure_ascii=False)
        return hashlib.sha256(requirements.encode()).hexdigest()


def read_issues(path):
    entries = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(entries, list):
        raise ValueError("Issue source must be a JSON array")
    issues = {}
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {"id", "title", "target", "open"}:
            raise ValueError("Each issue needs id, title, target and open")
        issue = Issue(**entry)
        if (
            not isinstance(issue.id, str) or not issue.id.strip()
            or not isinstance(issue.title, str) or not issue.title.strip()
            or type(issue.target) is not int or not 1 <= issue.target <= 100
            or type(issue.open) is not bool or issue.id in issues
        ):
            raise ValueError("Invalid or duplicate sample issue")
        issues[issue.id] = issue
    return issues


class FixtureEngine:
    """Improve a synthetic artifact one step at a time."""

    def improve(self, ticket, checkpoint):
        return checkpoint + 1


def verify_candidate(issue, checkpoint, candidate):
    tests_passed = type(candidate) is int and candidate == issue.target
    review_accepted = type(candidate) is int and checkpoint < candidate <= issue.target
    return tests_passed, review_accepted


class Runner:
    def __init__(self, database, source, *, engine=None):
        self.database = Path(database).resolve()
        if isinstance(source, (str, Path)):
            path = Path(source).resolve()
            if self.database == path:
                raise ValueError("The ledger and issue source require different paths")
            source_identity = str(path)
            self.read_source = lambda: read_issues(path)
            self.read_issue = lambda issue_id: self.read_source().get(issue_id)
        else:
            source_identity = source.identity
            self.read_source = source.read
            self.read_issue = source.get
        self.engine = engine if engine is not None else FixtureEngine()
        with self._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS settings (
                    name TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS task (
                    issue_id TEXT PRIMARY KEY,
                    revision TEXT NOT NULL,
                    approval INTEGER NOT NULL DEFAULT 1,
                    budget INTEGER NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    checkpoint INTEGER NOT NULL DEFAULT 0,
                    state TEXT NOT NULL DEFAULT 'queued',
                    reason TEXT
                );
                CREATE TABLE IF NOT EXISTS evidence (
                    id INTEGER PRIMARY KEY,
                    issue_id TEXT NOT NULL,
                    revision TEXT NOT NULL,
                    approval INTEGER NOT NULL,
                    attempt INTEGER NOT NULL,
                    outcome TEXT NOT NULL,
                    candidate INTEGER,
                    candidate_digest TEXT,
                    tests_passed INTEGER,
                    review_accepted INTEGER,
                    UNIQUE (issue_id, approval, attempt)
                );
                CREATE TABLE IF NOT EXISTS git_evidence (
                    evidence_id INTEGER PRIMARY KEY,
                    reason TEXT,
                    feedback TEXT NOT NULL
                );
            """)
            db.execute("INSERT OR IGNORE INTO settings VALUES ('issue_source', ?)", (source_identity,))
            source = db.execute("SELECT value FROM settings WHERE name = 'issue_source'").fetchone()
            if source["value"] != source_identity:
                raise ValueError("The ledger belongs to a different issue source")
            engine_identity = getattr(self.engine, "identity", "fixture")
            db.execute("""
                INSERT OR IGNORE INTO settings
                SELECT 'runner_engine', CASE WHEN EXISTS (SELECT 1 FROM task) THEN 'fixture' ELSE ? END
            """, (engine_identity,))
            stored = db.execute("SELECT value FROM settings WHERE name = 'runner_engine'").fetchone()
            if stored["value"] != engine_identity:
                raise ValueError("The ledger belongs to a different engine configuration")

    @property
    def _git_mode(self):
        return hasattr(self.engine, "cycle")

    @contextmanager
    def _connect(self):
        with closing(sqlite3.connect(self.database, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            with db:
                yield db

    @contextmanager
    def _scheduler_lock(self):
        with self.database.with_name(self.database.name + ".lock").open("ab") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError("Another scheduler owns the ledger") from exc
            yield

    def approve(self, issue_id, revision, budget):
        if type(budget) is not int or not 1 <= budget <= 100:
            raise ValueError("Budget must be between 1 and 100 attempts")
        if self._git_mode and not self.engine.can_run(issue_id):
            raise ValueError("The selected issue has no local agent task configuration")
        with self._scheduler_lock(), self._connect() as db:
            issue = self.read_issue(issue_id)
            if issue is None or not issue.open or issue.revision != revision:
                raise ValueError("Approve the current revision of an open issue")
            current = db.execute("SELECT * FROM task WHERE issue_id = ?", (issue_id,)).fetchone()
            if current and current["revision"] == revision:
                if current["budget"] != budget:
                    raise ValueError("This revision already has an approved attempt budget")
                if current["state"] == "held":
                    complete = bool(current["checkpoint"]) if self._git_mode else current["checkpoint"] == issue.target
                    if complete:
                        self._set_state(db, issue_id, "needs_review")
                    elif current["attempts"] >= budget:
                        self._set_state(db, issue_id, "stopped", "budget_exhausted")
                    else:
                        self._set_state(db, issue_id, "queued")
                return
            if current and current["state"] == "running":
                self._record(db, current, "interrupted")
            db.execute("""
                INSERT INTO task (issue_id, revision, budget) VALUES (?, ?, ?)
                ON CONFLICT(issue_id) DO UPDATE SET revision = excluded.revision,
                    approval = task.approval + 1, budget = excluded.budget,
                    attempts = 0, checkpoint = 0,
                    state = 'queued', reason = NULL
            """, (issue_id, revision, budget))

    def status(self):
        with self._connect() as db:
            db.execute("BEGIN")
            tasks = [dict(row) for row in db.execute("SELECT * FROM task ORDER BY issue_id")]
            for task in tasks:
                task["evidence"] = [
                    dict(row) for row in db.execute("""
                        SELECT revision, approval, attempt, outcome, candidate, candidate_digest,
                               tests_passed, review_accepted, reason, feedback
                        FROM evidence LEFT JOIN git_evidence ON evidence.id = git_evidence.evidence_id
                        WHERE issue_id = ? ORDER BY evidence.id
                    """, (task["issue_id"],))
                ]
            return tasks

    def poll(self, workers):
        if type(workers) is not int or not 1 <= workers <= 32:
            raise ValueError("Workers must be between 1 and 32")
        with self._scheduler_lock():
            issues = self.read_source()
            tasks = self._claim(issues, workers)
            with ThreadPoolExecutor(max_workers=workers) as pool:
                list(pool.map(self._run, tasks))
            return len(tasks)

    @staticmethod
    def _hold_reason(issue, revision):
        if issue is None or not issue.open:
            return "issue_unavailable_or_closed"
        if issue.revision != revision:
            return "requirements_changed"
        return None

    def _claim(self, issues, workers):
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            active = db.execute("""
                SELECT * FROM task WHERE state IN ('queued', 'running', 'needs_review')
                ORDER BY attempts, issue_id
            """).fetchall()
            claimed = []
            for task in active:
                issue_id = task["issue_id"]
                reason = self._hold_reason(issues.get(issue_id), task["revision"])
                if task["state"] == "running":
                    self._record(db, task, "interrupted")
                if reason:
                    self._set_state(db, issue_id, "held", reason)
                elif task["state"] == "needs_review":
                    continue
                elif task["attempts"] >= task["budget"]:
                    self._set_state(db, issue_id, "stopped", "budget_exhausted")
                elif len(claimed) < workers:
                    db.execute("""
                        UPDATE task SET state = 'running', reason = NULL,
                                        attempts = attempts + 1 WHERE issue_id = ?
                    """, (issue_id,))
                    claimed.append(dict(task, attempts=task["attempts"] + 1))
                elif task["state"] == "running":
                    self._set_state(db, issue_id, "queued")
            return claimed

    def _current_issue(self, task):
        try:
            issue = self.read_issue(task["issue_id"])
        except (OSError, ValueError):
            return None, "issue_source_unreadable"
        return issue, self._hold_reason(issue, task["revision"])

    def _run(self, task):
        issue, reason = self._current_issue(task)
        if reason:
            self._finish(task, "held", reason)
            return
        if self._git_mode:
            self._run_git(task, issue)
            return
        try:
            candidate = self.engine.improve(issue, task["checkpoint"])
        except Exception:
            self._finish(task, "stopped", "engine_error")
            return
        _, reason = self._current_issue(task)
        if reason:
            self._finish(task, "held", reason)
            return
        tests_passed, review_accepted = verify_candidate(issue, task["checkpoint"], candidate)
        if not review_accepted:
            self._finish(task, "stopped", "no_verified_progress")
        elif tests_passed:
            self._finish(task, "needs_review", candidate=candidate, passed=True)
        elif task["attempts"] == task["budget"]:
            self._finish(task, "stopped", "budget_exhausted", candidate=candidate)
        else:
            self._finish(task, "queued", candidate=candidate)

    def _run_git(self, task, issue):
        with self._connect() as db:
            previous = db.execute("""
                SELECT candidate, git_evidence.reason, git_evidence.feedback FROM evidence
                JOIN git_evidence ON evidence.id = git_evidence.evidence_id
                WHERE issue_id = ? AND approval = ? AND outcome = 'queued'
                      AND tests_passed = 1
                ORDER BY attempt DESC LIMIT 1
            """, (task["issue_id"], task["approval"])).fetchone()
            recent = db.execute("""
                SELECT git_evidence.reason FROM evidence
                JOIN git_evidence ON evidence.id = git_evidence.evidence_id
                WHERE issue_id = ? AND approval = ? ORDER BY attempt DESC LIMIT 1
            """, (task["issue_id"], task["approval"])).fetchone()
        result = self.engine.cycle(issue, previous["candidate"] if previous else None,
                                   recent["reason"] if recent else None,
                                   previous["feedback"] if previous else "")
        _, reason = self._current_issue(task)
        if reason:
            self._finish(task, "held", reason)
            return
        accepted = result.tests_passed and result.review_accepted
        if accepted:
            state, stop = "needs_review", None
        elif result.retry and task["attempts"] < task["budget"]:
            state, stop = "queued", result.reason
        else:
            state, stop = "stopped", "budget_exhausted" if result.retry else result.reason
        with self._connect() as db:
            evidence = self._record(db, task, state, result.candidate, result.tests_passed,
                                    result.review_accepted)
            db.execute("INSERT INTO git_evidence VALUES (?, ?, ?)",
                       (evidence, result.reason, result.feedback))
            if accepted:
                db.execute("UPDATE task SET checkpoint = ? WHERE issue_id = ?",
                           (result.candidate, task["issue_id"]))
            self._set_state(db, task["issue_id"], state, stop)

    @staticmethod
    def _set_state(db, issue_id, state, reason=None):
        db.execute(
            "UPDATE task SET state = ?, reason = ? WHERE issue_id = ?",
            (state, reason, issue_id),
        )

    def _finish(self, task, outcome, reason=None, *, candidate=None, passed=False):
        with self._connect() as db:
            self._record(db, task, outcome, candidate, passed)
            if candidate is not None:
                db.execute(
                    "UPDATE task SET checkpoint = ? WHERE issue_id = ?",
                    (candidate, task["issue_id"]),
                )
            self._set_state(db, task["issue_id"], outcome, reason)

    @staticmethod
    def _record(db, task, outcome, candidate=None, passed=False, reviewed=True):
        digest = None if candidate is None else hashlib.sha256(str(candidate).encode()).hexdigest()
        return db.execute("""
            INSERT INTO evidence (issue_id, revision, approval, attempt, outcome, candidate,
                                  candidate_digest, tests_passed, review_accepted)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            task["issue_id"], task["revision"], task["approval"], task["attempts"], outcome, candidate, digest,
            None if candidate is None else passed, None if candidate is None else reviewed,
        )).lastrowid
