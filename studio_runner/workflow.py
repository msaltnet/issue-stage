"""Durable issue-to-QA workflow with a local pool of stage workers."""

import fcntl
import hashlib
import json
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path

from .runtime import read_issues


WAITING = ("needs_input", "needs_approval", "needs_review", "paused")
TERMINAL = ("done", "cancelled", "stale", "stopped")
SPECIALTIES = ("architecture", "design")

SCHEMA = """
CREATE TABLE IF NOT EXISTS workflow_settings (
    name TEXT PRIMARY KEY, value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS workflow_task (
    id INTEGER PRIMARY KEY,
    issue_id TEXT NOT NULL,
    revision TEXT NOT NULL,
    title TEXT NOT NULL,
    state TEXT NOT NULL,
    phase TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    batch INTEGER NOT NULL DEFAULT 0,
    budget INTEGER NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    refinements INTEGER NOT NULL DEFAULT 1,
    draft TEXT,
    approved_draft TEXT,
    clarifications TEXT NOT NULL DEFAULT '[]',
    candidate TEXT,
    previous TEXT,
    feedback TEXT NOT NULL DEFAULT '',
    answer TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    resume_state TEXT,
    paused_from TEXT
);
CREATE TABLE IF NOT EXISTS workflow_run (
    id INTEGER PRIMARY KEY,
    task_id INTEGER NOT NULL REFERENCES workflow_task(id),
    batch INTEGER NOT NULL,
    role TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'queued',
    sha TEXT,
    result TEXT
);
CREATE TABLE IF NOT EXISTS workflow_verification_policy (
    task_id INTEGER PRIMARY KEY REFERENCES workflow_task(id),
    min_cycles INTEGER NOT NULL,
    max_cycles INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS workflow_review (
    task_id INTEGER NOT NULL REFERENCES workflow_task(id),
    batch INTEGER NOT NULL,
    sha TEXT NOT NULL,
    revision TEXT NOT NULL,
    draft_digest TEXT NOT NULL,
    draft TEXT NOT NULL,
    PRIMARY KEY (task_id, batch)
);
CREATE TABLE IF NOT EXISTS workflow_decision (
    id INTEGER PRIMARY KEY,
    task_id INTEGER NOT NULL REFERENCES workflow_task(id),
    version INTEGER NOT NULL,
    action TEXT NOT NULL,
    message TEXT NOT NULL,
    revision TEXT NOT NULL,
    draft_digest TEXT,
    sha TEXT
);
CREATE TABLE IF NOT EXISTS workflow_decision_criterion (
    decision_id INTEGER PRIMARY KEY REFERENCES workflow_decision(id),
    criterion TEXT NOT NULL
);
"""


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def criteria_index(draft):
    return {f"C{index}": criterion for index, criterion in enumerate(draft["acceptance"], 1)}


def _joint_draft(draft):
    return bool(draft and isinstance(draft["acceptance"][0], dict))


def _criterion_text(value, limit=1000):
    return isinstance(value, str) and bool(value.strip()) and len(value) <= limit


def _valid_acceptance(acceptance):
    if all(_criterion_text(entry) for entry in acceptance):
        return len(set(acceptance)) == len(acceptance)
    if not all(isinstance(entry, dict) and entry.keys() == {"criterion", "method"}
               and all(_criterion_text(value) for value in entry.values()) for entry in acceptance):
        return False
    return len({entry["criterion"] for entry in acceptance}) == len(acceptance)


def _validate_joint_qa(work, result, clean):
    expected = criteria_index(work["draft"])
    verdicts = result.get("criteria")
    if not isinstance(verdicts, dict) or verdicts.keys() != expected.keys():
        raise ValueError("QA must assess every approved criterion")
    runs = {entry["run_id"]: entry for entry in work["evidence"] if entry["sha"] == work["sha"]}
    criteria = []
    for key in expected:
        entry = verdicts[key]
        if (not isinstance(entry, dict) or entry.keys() != {"status", "note", "evidence"}
            or entry["status"] not in ("pass", "fail", "unverified") or not _criterion_text(entry["note"])
            or not isinstance(entry["evidence"], list)
            or any(type(ref) is not int or ref not in runs for ref in entry["evidence"])):
            raise ValueError("Invalid QA verdict or candidate evidence reference")
        status = entry["status"]
        note = entry["note"]
        if status != "unverified" and not entry["evidence"]:
            status, note = "unverified", "QA supplied no run evidence"
        elif status == "pass" and not any(runs[ref]["outcome"] == "pass" for ref in entry["evidence"]):
            status, note = "unverified", "No passing check supports the QA verdict"
        criteria.append({"id": key, "status": status, "note": note, "evidence": list(dict.fromkeys(entry["evidence"]))})
    clean["criteria"] = criteria
    if any(run["outcome"] != "pass" for run in runs.values()):
        clean.update(outcome="revise", note="A required candidate check failed")
    elif any(entry["status"] == "fail" for entry in criteria):
        clean.update(outcome="revise", note=clean["note"] or "QA found a failing criterion")
    elif any(entry["status"] == "unverified" for entry in criteria):
        clean.update(outcome="ask", note=clean["note"] or "QA found an unverified criterion")


def _draft_digest(task):
    if not task["draft"]:
        return None
    contract = _json([task["draft"], task["clarifications"]])
    return hashlib.sha256(contract.encode()).hexdigest()


class Workflow:
    def __init__(self, database, source, execute, *, reviews=None, identity="workflow"):
        self.database = Path(database).resolve()
        self.execute = execute
        self.reviews = reviews or {}
        for roles in self.reviews.values():
            if not isinstance(roles, list) or any(role not in SPECIALTIES for role in roles):
                raise ValueError("Reviews must list architecture or design")
            if len(set(roles)) != len(roles):
                raise ValueError("Review roles must be unique")
        if isinstance(source, (str, Path)):
            path = Path(source).resolve()
            if path in (self.database, self.database.with_name(self.database.name + ".lock")):
                raise ValueError("The issue and ledger files must differ")
            self.read = lambda: read_issues(path)
            self.get_issue = lambda issue_id: self.read().get(issue_id)
            source_identity = str(path)
        else:
            self.read = source.read
            self.get_issue = source.get
            source_identity = source.identity
        with self._connect() as db:
            db.executescript(SCHEMA)
            bound = _json([identity, source_identity, self.reviews])
            db.execute("INSERT OR IGNORE INTO workflow_settings VALUES ('identity', ?)", (bound,))
            value = db.execute("SELECT value FROM workflow_settings WHERE name = 'identity'").fetchone()
            if value["value"] != bound:
                raise ValueError("Workflow ledger belongs to a different configuration or issue source")

    @contextmanager
    def _connect(self, *, write=False):
        with closing(sqlite3.connect(self.database, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            with db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db

    @staticmethod
    def _task(db, task_id):
        row = db.execute("SELECT * FROM workflow_task WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise ValueError("Unknown task")
        return row

    @staticmethod
    def _current(issue, task):
        return issue is not None and issue.open and issue.revision == task["revision"]

    def start(self, issue_id, revision, budget, *, min_cycles=1, max_cycles=None):
        if type(budget) is not int or not 1 <= budget <= 20:
            raise ValueError("Workflow budget must be between 1 and 20 implementation attempts")
        if type(min_cycles) is not int or not 1 <= min_cycles <= 100:
            raise ValueError("Minimum verification cycles must be between 1 and 100")
        if max_cycles is None:
            max_cycles = min(100, min_cycles + budget - 1)
        if type(max_cycles) is not int or not min_cycles <= max_cycles <= 100:
            raise ValueError("Maximum verification cycles must be at least the minimum and at most 100")
        if hasattr(self.execute, "can_run") and not self.execute.can_run(issue_id):
            raise ValueError("No local execution scope is configured for this issue")
        with self._connect() as db:
            previous_id = db.execute("SELECT MAX(id) FROM workflow_task WHERE issue_id = ?", (issue_id,)).fetchone()[0]
        issue = self.get_issue(issue_id)
        if issue is None or not issue.open or issue.revision != revision:
            raise ValueError("Select the current revision of an open source issue")
        with self._connect(write=True) as db:
            active = db.execute("""
                SELECT * FROM workflow_task WHERE issue_id = ? ORDER BY id DESC LIMIT 1
            """, (issue_id,)).fetchone()
            if (active["id"] if active else None) != previous_id:
                raise ValueError("Issue selection changed while reading the source. Inspect and select again.")
            if active and active["state"] not in TERMINAL:
                if active["revision"] == revision:
                    raise ValueError("This issue already has an active workflow")
                self._terminate(db, active, "stale", "Source issue revision changed")
            task_id = db.execute("""
                INSERT INTO workflow_task(issue_id, revision, title, state, phase, budget)
                VALUES (?, ?, ?, 'refinement', 'issue_write', ?)
            """, (issue_id, revision, issue.title, budget)).lastrowid
            db.execute("INSERT INTO workflow_verification_policy VALUES (?, ?, ?)",
                       (task_id, min_cycles, max_cycles))
            self._enqueue(db, self._task(db, task_id), "issue_write", ["issue_write"])
            return task_id

    def status(self):
        with self._connect() as db:
            return [dict(row) for row in db.execute("""
                SELECT id, issue_id, state, phase, version, candidate, note FROM workflow_task ORDER BY id
            """)]

    def inbox(self):
        return [row for row in self.status() if row["state"] in WAITING]

    def inspect(self, task_id):
        with self._connect() as db:
            result = dict(self._task(db, task_id))
            result["draft"] = json.loads(result["draft"]) if result["draft"] else None
            result["criteria"] = criteria_index(result["draft"]) if result["draft"] else {}
            result["clarifications"] = json.loads(result["clarifications"])
            result["verification"] = self._verification(db, result)
            if hasattr(self.execute, "scope"):
                result["scope"] = self.execute.scope(result["issue_id"])
            result["runs"] = [
                dict(row, result=json.loads(row["result"]) if row["result"] else None)
                for row in db.execute("SELECT * FROM workflow_run WHERE task_id = ? ORDER BY id", (task_id,))
            ]
            result["decisions"] = [
                dict(row) for row in db.execute(
                    """SELECT decision.*, target.criterion
                       FROM workflow_decision AS decision
                       LEFT JOIN workflow_decision_criterion AS target ON target.decision_id = decision.id
                       WHERE decision.task_id = ? ORDER BY decision.id""", (task_id,)
                )
            ]
            return result

    def review(self, task_id, sha, *, criterion=None, include_diff=False):
        if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise ValueError("Review requires a complete candidate SHA")
        with self._connect() as db:
            task = self._task(db, task_id)
            report = self._review(db, task, sha)
            if criterion is not None:
                if criterion not in report["criteria"]:
                    raise ValueError("Unknown criterion for this candidate")
                report["criteria"] = {criterion: report["criteria"][criterion]}
        if include_diff:
            report["diff"] = self.execute.candidate_diff(task["issue_id"], sha)
        return report

    @staticmethod
    def _review(db, task, sha):
        snapshot = db.execute("""
            SELECT * FROM workflow_review WHERE task_id = ? AND sha = ? ORDER BY batch DESC LIMIT 1
        """, (task["id"], sha)).fetchone()
        if snapshot is None:
            raise ValueError("No versioned review found for this task and candidate SHA")
        checks = {}
        qa = None
        for run in db.execute("""
            SELECT * FROM workflow_run WHERE task_id = ? AND sha = ? AND state = 'finished'
                AND (batch = ? OR (batch = ? AND role = 'qa')) ORDER BY id
        """, (task["id"], sha, snapshot["batch"], snapshot["batch"] + 1)):
            evidence = {"run_id": run["id"], "role": run["role"], "sha": sha, **json.loads(run["result"])}
            if run["role"] == "qa":
                qa = evidence
            else:
                checks[run["id"]] = evidence
        verdicts = {entry["id"]: entry for entry in (qa or {}).get("criteria", [])}
        criteria = {}
        for key, criterion in criteria_index(json.loads(snapshot["draft"])).items():
            verdict = verdicts.get(key, {})
            criteria[key] = {
                **criterion,
                "status": verdict.get("status", "unverified"),
                "note": verdict.get("note", "No criterion-specific QA evidence for this round"),
                "evidence": [checks[run_id] for run_id in verdict.get("evidence", []) if run_id in checks],
            }
        current = sha == task["candidate"]
        return {
            "task_id": task["id"], "sha": sha, "version": task["version"] if current else None,
            "current": current, "state": task["state"], "batch": snapshot["batch"],
            "revision": snapshot["revision"], "draft_digest": snapshot["draft_digest"],
            "criteria": criteria, "checks": list(checks.values()),
            "qa": {key: qa[key] for key in ("run_id", "outcome", "note")} if qa else None,
        }

    @staticmethod
    def _verification(db, task):
        policy = db.execute("SELECT min_cycles, max_cycles FROM workflow_verification_policy WHERE task_id = ?",
                            (task["id"],)).fetchone()
        started = db.execute("""
            SELECT COUNT(DISTINCT batch) FROM workflow_run WHERE task_id = ? AND role = 'test'
        """, (task["id"],)).fetchone()[0]
        verdicts = db.execute("""
            SELECT result FROM workflow_run
            WHERE task_id = ? AND role = 'qa' AND sha = ? AND state = 'finished'
                AND batch > (SELECT MAX(batch) FROM workflow_run WHERE task_id = ? AND role = 'implement')
        """, (task["id"], task["candidate"], task["id"]))
        return {
            "min_cycles": policy["min_cycles"] if policy else 1,
            "max_cycles": policy["max_cycles"] if policy else task["budget"],
            "cycles_started": started,
            "passing_cycles": sum(json.loads(row["result"])["outcome"] == "pass" for row in verdicts),
        }

    @staticmethod
    def _version(task, version):
        if type(version) is not int or task["version"] != version:
            raise ValueError("Decision is stale. Inspect the current task version.")

    @staticmethod
    def _state(db, task, state, note="", *, resume=None):
        db.execute("""
            UPDATE workflow_task SET state = ?, note = ?, resume_state = ?, version = version + 1
            WHERE id = ?
        """, (state, note, resume, task["id"]))

    def _terminate(self, db, task, state, note):
        self._state(db, task, state, note)
        db.execute("UPDATE workflow_run SET state = 'superseded' WHERE task_id = ? AND state IN ('queued','claimed','running')",
                   (task["id"],))

    @staticmethod
    def _record_decision(db, task, action, message, criterion=None):
        decision = db.execute("""
            INSERT INTO workflow_decision(task_id, version, action, message, revision, draft_digest, sha)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (task["id"], task["version"], action, message, task["revision"], _draft_digest(task),
              task["candidate"])).lastrowid
        if criterion is not None:
            db.execute("INSERT INTO workflow_decision_criterion VALUES (?, ?)", (decision, criterion))

    def respond(self, task_id, version, action, message="", *, sha=None, criterion=None):
        if not isinstance(message, str) or len(message) > 4000:
            raise ValueError("Decision message must be no longer than 4000 characters")
        message.encode("utf-8")
        snapshot = self.inspect(task_id)
        self._version(snapshot, version)
        if not self._current(self.get_issue(snapshot["issue_id"]), snapshot):
            raise ValueError("The source issue changed or is closed")
        with self._connect(write=True) as db:
            task = self._task(db, task_id)
            self._version(task, version)
            state = task["state"]
            review_decision = state == "needs_review" and action in ("complete", "revise")
            if (sha is not None or criterion is not None) and not review_decision:
                raise ValueError("Candidate and criterion apply only to review decisions")
            if review_decision:
                draft = json.loads(task["draft"])
                if (sha is not None or _joint_draft(draft)) and (not sha or sha != task["candidate"]):
                    raise ValueError("Decision requires the current candidate SHA")
                if criterion is not None and (action != "revise" or criterion not in criteria_index(draft)):
                    raise ValueError("Select an approved criterion for rework")
                if action == "complete" and _joint_draft(draft):
                    report = self._review(db, task, sha)
                    if (report["draft_digest"] != task["approved_draft"] or not report["qa"]
                        or report["qa"]["outcome"] != "pass"
                        or any(check["outcome"] != "pass" for check in report["checks"])
                        or any(entry["status"] != "pass" for entry in report["criteria"].values())):
                        raise ValueError("Candidate has failed or unverified acceptance criteria")
            if state == "needs_approval" and action == "approve":
                db.execute("UPDATE workflow_task SET approved_draft = ?, answer = '' WHERE id = ?",
                           (_draft_digest(task), task_id))
                self._state(db, task, "in_progress")
                roles = [f"{role}_plan" for role in self.reviews.get(task["issue_id"], [])]
                if roles:
                    self._enqueue(db, task, "plan", roles)
                else:
                    self._implement(db, task)
            elif state == "needs_approval" and action == "revise" and message.strip():
                self._refine(db, task, message)
            elif state == "needs_input" and action == "answer" and message.strip():
                self._answer(db, task, message)
            elif state in ("needs_input", "needs_review") and action == "refine" and message.strip():
                self._refine(db, task, message)
            elif state == "needs_review" and action == "complete":
                self._state(db, task, "done")
            elif state == "needs_review" and action == "revise" and message.strip():
                feedback = message
                if criterion is not None:
                    selected = criteria_index(json.loads(task["draft"]))[criterion]
                    title = selected["criterion"] if isinstance(selected, dict) else selected
                    feedback = f"{criterion} ({title}): {message}"
                db.execute("UPDATE workflow_task SET feedback = ?, previous = candidate, answer = '' WHERE id = ?",
                           (feedback, task_id))
                self._state(db, task, "in_progress")
                self._implement(db, task)
            else:
                raise ValueError("That decision is unavailable for the current task state")
            self._record_decision(db, task, action, message, criterion)

    def control(self, task_id, version, action):
        snapshot = self.inspect(task_id)
        self._version(snapshot, version)
        if action == "resume" and not self._current(self.get_issue(snapshot["issue_id"]), snapshot):
            raise ValueError("The source issue changed or is closed")
        with self._connect(write=True) as db:
            task = self._task(db, task_id)
            self._version(task, version)
            if action == "pause" and task["state"] not in (*TERMINAL, "paused"):
                db.execute("""
                    UPDATE workflow_task SET paused_from = state, state = 'paused', version = version + 1
                    WHERE id = ?
                """, (task_id,))
            elif action == "resume" and task["state"] == "paused":
                db.execute("""
                    UPDATE workflow_task SET state = paused_from, paused_from = NULL, version = version + 1
                    WHERE id = ?
                """, (task_id,))
                self._advance(db, self._task(db, task_id))
            elif action == "cancel" and task["state"] not in TERMINAL:
                self._terminate(db, task, "cancelled", "Cancelled by Director")
            else:
                raise ValueError("That control is unavailable for the current task state")
            self._record_decision(db, task, action, "")

    def _enqueue(self, db, task, phase, roles):
        batch = task["batch"] + 1
        db.execute("UPDATE workflow_task SET phase = ?, batch = ?, version = version + 1 WHERE id = ?",
                   (phase, batch, task["id"]))
        sha = task["candidate"] if phase in ("checks", "qa") else None
        db.executemany("INSERT INTO workflow_run(task_id, batch, role, sha) VALUES (?, ?, ?, ?)",
                       [(task["id"], batch, role, sha) for role in roles])

    def _refine(self, db, task, feedback):
        if task["refinements"] >= task["budget"]:
            self._state(db, task, "stopped", "Issue refinement budget exhausted")
            return
        db.execute("""
            UPDATE workflow_task SET feedback = ?, answer = '', refinements = refinements + 1,
                approved_draft = NULL, candidate = NULL, previous = NULL WHERE id = ?
        """, (feedback, task["id"]))
        self._state(db, task, "refinement")
        self._enqueue(db, task, "issue_write", ["issue_write"])

    def _implement(self, db, task):
        if task["attempts"] >= task["budget"]:
            self._state(db, task, "stopped", "Implementation budget exhausted")
            return
        if not self._has_verification_capacity(db, task):
            return
        db.execute("UPDATE workflow_task SET attempts = attempts + 1, candidate = NULL WHERE id = ?",
                   (task["id"],))
        self._enqueue(db, task, "implement", ["implement"])

    def _has_verification_capacity(self, db, task):
        progress = self._verification(db, task)
        if progress["cycles_started"] >= progress["max_cycles"]:
            self._state(db, task, "stopped", "Verification cycle limit reached before meeting the goal")
            return False
        return True

    def _checks(self, db, task):
        if self._has_verification_capacity(db, task):
            roles = ["test", "code_review", *[f"{role}_review" for role in self.reviews.get(task["issue_id"], [])]]
            if _joint_draft(json.loads(task["draft"])):
                db.execute("""
                    INSERT INTO workflow_review(task_id, batch, sha, revision, draft_digest, draft)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (task["id"], task["batch"] + 1, task["candidate"], task["revision"],
                      task["approved_draft"], task["draft"]))
            self._enqueue(db, task, "checks", roles)

    def _answer(self, db, task, message):
        runs = self._batch(db, task)
        blocked = [run for run in runs if json.loads(run["result"])["outcome"] == "ask"]
        for run in blocked:
            count = db.execute("""
                SELECT COUNT(*) FROM workflow_run WHERE task_id = ? AND batch = ? AND role = ?
            """, (task["id"], task["batch"], run["role"])).fetchone()[0]
            if count >= 3:
                self._state(db, task, "stopped", "Stage retry limit exhausted")
                return
        if any(run["role"] == "implement" for run in blocked):
            if task["attempts"] >= task["budget"]:
                self._state(db, task, "stopped", "Implementation budget exhausted")
                return
            db.execute("UPDATE workflow_task SET attempts = attempts + 1 WHERE id = ?", (task["id"],))
        if task["resume_state"] == "refinement":
            clarifications = json.loads(task["clarifications"])
            clarifications.append(message)
            if sum(map(len, clarifications)) > 16_000:
                raise ValueError("Issue clarifications exceed the limit. Use a shorter answer or revise the source.")
            db.execute("UPDATE workflow_task SET clarifications = ? WHERE id = ?",
                       (_json(clarifications), task["id"]))
        for run in blocked:
            db.execute("UPDATE workflow_run SET state = 'superseded' WHERE id = ?", (run["id"],))
            db.execute("INSERT INTO workflow_run(task_id, batch, role, sha) VALUES (?, ?, ?, ?)",
                       (task["id"], task["batch"], run["role"], run["sha"]))
        db.execute("UPDATE workflow_task SET answer = ? WHERE id = ?", (message, task["id"]))
        self._state(db, task, task["resume_state"])

    @staticmethod
    def _batch(db, task):
        return db.execute("""
            SELECT * FROM workflow_run WHERE task_id = ? AND batch = ? AND state != 'superseded' ORDER BY id
        """, (task["id"], task["batch"])).fetchall()

    def _advance(self, db, task):
        if task["state"] not in ("refinement", "in_progress"):
            return
        runs = self._batch(db, task)
        if not runs or any(run["state"] != "finished" for run in runs):
            return
        results = [(run["role"], json.loads(run["result"])) for run in runs]
        questions = [f"{role}: {result['note']}" for role, result in results if result["outcome"] == "ask"]
        phase = task["phase"]
        joint = phase in ("checks", "qa") and _joint_draft(json.loads(task["draft"]))
        if joint and phase == "qa" and results[0][1].get("criteria") and results[0][1]["outcome"] != "pass":
            self._state(db, task, "needs_review", "Review failed or unverified candidate evidence")
            return
        if questions:
            self._state(db, task, "needs_input", "\n".join(questions), resume=task["state"])
            return
        revisions = [f"{role}: {result['note']}" for role, result in results if result["outcome"] == "revise"]
        if phase == "issue_write":
            db.execute("UPDATE workflow_task SET draft = ?, answer = '' WHERE id = ?",
                       (_json(results[0][1]["draft"]), task["id"]))
            self._enqueue(db, task, "issue_review", ["issue_review"])
        elif phase == "issue_review":
            if revisions:
                self._refine(db, task, "\n".join(revisions))
            else:
                self._state(db, task, "needs_approval", "Confirm the reviewed issue draft and scope")
        elif phase == "plan":
            if revisions:
                self._refine(db, task, "\n".join(revisions))
            else:
                self._implement(db, task)
        elif phase == "implement":
            if revisions:
                db.execute("UPDATE workflow_task SET feedback = ? WHERE id = ?", ("\n".join(revisions), task["id"]))
                self._implement(db, task)
                return
            sha = results[0][1]["sha"]
            db.execute("UPDATE workflow_task SET candidate = ?, answer = '' WHERE id = ?", (sha, task["id"]))
            self._checks(db, self._task(db, task["id"]))
        elif phase == "checks" and joint:
            self._enqueue(db, task, "qa", ["qa"])
        elif revisions:
            test_passed = phase == "qa" or any(role == "test" and result["outcome"] == "pass"
                                               for role, result in results)
            db.execute("UPDATE workflow_task SET previous = ?, feedback = ?, answer = '' WHERE id = ?",
                       (task["candidate"] if test_passed else task["previous"], "\n".join(revisions), task["id"]))
            self._implement(db, task)
        elif phase == "checks":
            self._enqueue(db, task, "qa", ["qa"])
        elif phase == "qa":
            progress = self._verification(db, task)
            if progress["passing_cycles"] >= progress["min_cycles"]:
                self._state(db, task, "needs_review", "Review the candidate and QA evidence")
            else:
                db.execute("UPDATE workflow_task SET answer = '' WHERE id = ?", (task["id"],))
                self._checks(db, task)

    def _claim(self, issues, workers, latest_task):
        with self._connect(write=True) as db:
            for task in db.execute("SELECT * FROM workflow_task WHERE id <= ?", (latest_task,)).fetchall():
                if task["state"] in TERMINAL:
                    continue
                if not self._current(issues.get(task["issue_id"]), task):
                    self._terminate(db, task, "stale", "Source issue changed or closed")
                    continue
                db.execute("""
                    UPDATE workflow_run SET state = 'finished', result = ?
                    WHERE task_id = ? AND state = 'running'
                """, (_json({"outcome": "ask", "note": "Previous worker stopped before recording a result. Confirm retry."}),
                      task["id"]))
                db.execute("UPDATE workflow_run SET state = 'queued' WHERE task_id = ? AND state = 'claimed'",
                           (task["id"],))
                self._advance(db, task)
            runs = db.execute("""
                SELECT run.* FROM workflow_run AS run JOIN workflow_task AS task ON run.task_id = task.id
                WHERE run.state = 'queued' AND task.state IN ('refinement', 'in_progress')
                      AND task.id <= ?
                ORDER BY run.id LIMIT ?
            """, (latest_task, workers)).fetchall()
            db.executemany("UPDATE workflow_run SET state = 'claimed' WHERE id = ?", [(run["id"],) for run in runs])
            return runs

    def poll(self, workers):
        if type(workers) is not int or not 1 <= workers <= 32:
            raise ValueError("Workers must be between 1 and 32")
        with self.database.with_name(self.database.name + ".lock").open("ab") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError("Another scheduler owns the workflow ledger") from exc
            with self._connect() as db:
                latest_task = db.execute("SELECT COALESCE(MAX(id), 0) FROM workflow_task").fetchone()[0]
            runs = self._claim(self.read(), workers, latest_task)
            with ThreadPoolExecutor(max_workers=workers) as pool:
                list(pool.map(self._run, runs))
            return len(runs)

    def _work(self, db, run, task):
        evidence = []
        if run["role"] == "qa":
            evidence = [
                {"run_id": row["id"], "role": row["role"], "sha": row["sha"], **json.loads(row["result"])}
                for row in db.execute("""
                    SELECT * FROM workflow_run WHERE task_id = ? AND batch = ? AND sha = ?
                        AND state = 'finished' ORDER BY id
                """, (task["id"], task["batch"] - 1, run["sha"]))
            ]
        plans = []
        if run["role"] in ("implement", "architecture_review", "design_review", "qa"):
            plans = [
                {"role": row["role"], "note": json.loads(row["result"])["note"]}
                for row in db.execute("""
                    SELECT * FROM workflow_run WHERE task_id = ? AND state = 'finished'
                        AND role IN ('architecture_plan', 'design_plan') AND batch = (
                            SELECT MAX(batch) FROM workflow_run WHERE task_id = ?
                                AND role IN ('architecture_plan', 'design_plan')
                        ) ORDER BY id
                """, (task["id"], task["id"]))
                if json.loads(row["result"])["outcome"] == "pass"
            ]
        return {
            "task_id": task["id"], "run_id": run["id"], "issue_id": task["issue_id"], "revision": task["revision"],
            "title": task["title"], "draft": json.loads(task["draft"]) if task["draft"] else None,
            "sha": run["sha"], "previous": task["previous"], "feedback": task["feedback"],
            "answer": task["answer"], "evidence": evidence, "plans": plans,
            "clarifications": json.loads(task["clarifications"]),
        }

    @staticmethod
    def _validate(role, work, result, *, require_methods=False):
        if not isinstance(result, dict) or result.get("outcome") not in ("pass", "revise", "ask"):
            raise ValueError("Invalid stage outcome")
        note = result.get("note", "")
        if not isinstance(note, str) or len(note) > 4000 or (result["outcome"] != "pass" and not note.strip()):
            raise ValueError("Invalid stage note")
        clean = dict(outcome=result["outcome"], note=note)
        if role == "issue_write" and result["outcome"] != "ask":
            draft = result.get("draft")
            if (result["outcome"] != "pass" or not isinstance(draft, dict)
                or set(draft) != {"summary", "acceptance"} or not isinstance(draft["summary"], str)
                or not draft["summary"].strip() or len(draft["summary"]) > 4000
                or not isinstance(draft["acceptance"], list) or not 1 <= len(draft["acceptance"]) <= 10
                or not _valid_acceptance(draft["acceptance"])):
                raise ValueError("Invalid issue draft")
            if require_methods and not _joint_draft(draft):
                raise ValueError("Every criterion must specify a verification method")
            clean["draft"] = draft
        if role == "implement" and result["outcome"] == "pass":
            sha = result.get("sha")
            if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha):
                raise ValueError("Implementation must return a complete Git SHA")
            clean["sha"] = sha
        if role == "qa" and _joint_draft(work["draft"]) and ("criteria" in result or result["outcome"] != "ask"):
            _validate_joint_qa(work, result, clean)
        elif role == "qa" and ("criteria" in result or result["outcome"] == "pass"):
            verdicts = result.get("criteria")
            expected = criteria_index(work["draft"])
            if (not isinstance(verdicts, dict) or verdicts.keys() != expected.keys()
                or any(status not in ("pass", "fail", "unverified") for status in verdicts.values())):
                raise ValueError("QA must verify every listed criterion ID exactly once")
            criteria = [{"criterion": criterion, "status": verdicts[key]} for key, criterion in expected.items()]
            clean["criteria"] = criteria
            if result["outcome"] == "pass":
                for status, outcome in (("unverified", "ask"), ("fail", "revise")):
                    affected = [entry["criterion"][:160] for entry in criteria if entry["status"] == status]
                    if affected:
                        clean.update(outcome=outcome, note=f"QA {status}: " + "; ".join(affected))
                        break
        _json(clean).encode("utf-8")
        return clean

    def _prepare_run(self, run):
        with self._connect(write=True) as db:
            task = self._task(db, run["task_id"])
            current = db.execute("SELECT state FROM workflow_run WHERE id = ?", (run["id"],)).fetchone()
            if current["state"] != "claimed" or task["batch"] != run["batch"]:
                return None
            if task["state"] == "paused":
                db.execute("UPDATE workflow_run SET state = 'queued' WHERE id = ?", (run["id"],))
                return None
            db.execute("UPDATE workflow_run SET state = 'running' WHERE id = ?", (run["id"],))
            return task, self._work(db, run, task)

    def _run(self, run):
        with self._connect() as db:
            task = self._task(db, run["task_id"])
        try:
            if not self._current(self.get_issue(task["issue_id"]), task):
                result = None
            else:
                prepared = self._prepare_run(run)
                if prepared is None:
                    return
                task, work = prepared
                if task["state"] == "in_progress" and task["approved_draft"] != _draft_digest(task):
                    raise ValueError("Missing approval for draft")
                result = self._validate(
                    run["role"], work, self.execute(run["role"], work),
                    require_methods=getattr(self.execute, "requires_verification_methods", False),
                )
                if run["role"] == "implement" and result.get("sha") == task["previous"] and result["outcome"] == "pass":
                    result = {"outcome": "ask", "note": "Implementation returned the previous candidate SHA."}
                if not self._current(self.get_issue(task["issue_id"]), task):
                    result = None
        except (OSError, ValueError, RuntimeError):
            result = {"outcome": "ask", "note": "Stage or source verification failed. Inspect configuration before retry."}
        with self._connect(write=True) as db:
            latest = self._task(db, run["task_id"])
            row = db.execute("SELECT state FROM workflow_run WHERE id = ?", (run["id"],)).fetchone()
            if row["state"] not in ("claimed", "running") or latest["batch"] != run["batch"]:
                return
            if result is None:
                self._terminate(db, latest, "stale", "Source issue changed or closed")
                return
            db.execute("UPDATE workflow_run SET state = 'finished', result = ? WHERE id = ?",
                       (_json(result), run["id"]))
            self._advance(db, latest)
