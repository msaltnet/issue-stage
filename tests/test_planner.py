from copy import deepcopy
from pathlib import Path
import unittest

from issue_stage.planner import plan
from issue_stage.snapshot import InvalidSnapshot, load_json


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
ATLAS = "example/atlas"
BEACON = "example/beacon"
CANOPY = "example/canopy"


class PortfolioTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = load_json(FIXTURES / "portfolio.json")
        self.policy = load_json(FIXTURES / "allowlist.json")

    def issue(self, repo, number=1):
        return self.snapshot["projects"][repo]["issues"][number - 1]

    def result(self):
        return plan(self.snapshot, self.policy)

    def decision(self, repo, number=1):
        decision = next(item for item in self.result()["decisions"] if item["issue"] == f"{repo}#{number}")
        return decision["decision"], decision["rationale"]

    def test_fixture_selects_three_repositories_with_head_bound_plans(self):
        result = self.result()
        expected = [(BEACON, "VERIFY"), (ATLAS, "REVIEW"), (CANOPY, "IMPLEMENT")]
        self.assertEqual([(item["issue"], item["decision"]) for item in result["run_plans"]],
                         [(f"{repo}#1", decision) for repo, decision in expected])
        for proposal, (repo, _) in zip(result["run_plans"], expected):
            issue = self.issue(repo)
            self.assertEqual(proposal["snapshot_digest"], result["snapshot_digest"])
            self.assertEqual(proposal["approved_revision"], issue["approval"]["contract"]["revision"])
            self.assertEqual(proposal["expected_head"], issue["pr"]["head"] if issue["pr"] else None)
        self.assertEqual(self.decision(ATLAS, 2), ("WAIT", "path_conflict"))
        self.assertEqual(self.decision(CANOPY, 2), ("WAIT", "dependency_incomplete"))

    def test_unlisted_project_records_are_ignored_without_disclosing_data(self):
        original = self.result()
        self.snapshot["projects"]["example/unlisted"] = {"unexpected": "PRIVATE_MARKER"}
        self.snapshot["projects"]["Example/Atlas"] = self.snapshot["projects"][ATLAS]
        self.assertEqual(self.result(), original)
        self.policy["repos"].append("Example/Atlas")
        with self.assertRaises(InvalidSnapshot):
            self.result()

    def test_changes_to_approved_contract_require_input(self):
        issue = self.issue(ATLAS)
        for field, changed in (
            ("revision", "rev-new"), ("objective", "New goal"), ("docs_version", "changed-docs"),
            ("scope", {"branch": "other", "base": "main", "paths": ["src"]}),
            ("budget", {"max_attempts": 999, "max_minutes": 45}),
            ("acceptance", [{"id": "AC-1", "text": "Changed test", "check": "ut"}]),
        ):
            with self.subTest(field=field):
                current = issue["current"]
                issue["current"] = {**current, field: changed}
                self.assertEqual(self.decision(ATLAS), ("NEEDS_INPUT", "approval_contract_changed"))
                issue["current"] = current
        self.snapshot["projects"][ATLAS]["docs_version"] = "changed-docs"
        self.assertEqual(self.decision(ATLAS), ("NEEDS_INPUT", "docs_version_changed"))
        issue["approval"] = None
        self.assertEqual(self.decision(ATLAS), ("NEEDS_INPUT", "missing_approval"))

    def test_stale_head_or_base_prevents_a_run(self):
        pr = self.issue(ATLAS)["pr"]
        pr["head"] = "c" * 40
        self.assertEqual(self.decision(ATLAS), ("WAIT", "check_evidence_stale"))
        pr["base_sha"] = "d" * 40
        self.assertEqual(self.decision(ATLAS), ("WAIT", "pull_request_base_sha_stale"))
        pr["issue"] = f"{ATLAS}#2"
        self.assertEqual(self.decision(ATLAS), ("NEEDS_INPUT", "pull_request_link_or_branch_mismatch"))

    def test_closed_issue_cannot_run_with_a_ready_stage(self):
        self.issue(CANOPY)["open"] = False
        self.assertEqual(self.decision(CANOPY), ("STOP", "issue_closed"))

    def test_declared_done_requires_positive_merge_evidence(self):
        blocker = self.issue(BEACON, 2)
        blocker["open"] = True
        self.assertEqual(self.decision(CANOPY), ("WAIT", "dependency_incomplete"))
        blocker["open"] = False
        blocker["pr"]["merge"]["approved_head"] = "f" * 40
        self.assertEqual(self.decision(BEACON, 2), ("NEEDS_INPUT", "completion_evidence_missing"))
        self.assertEqual(self.decision(CANOPY), ("WAIT", "dependency_incomplete"))
        self.policy["repos"].remove(BEACON)
        self.assertEqual(self.decision(CANOPY), ("NEEDS_INPUT", "dependency_not_in_admitted_snapshot"))

    def test_dependency_changes_require_new_approval_and_valid_refs(self):
        self.snapshot["capacity"]["global"] = 10
        self.snapshot["capacity"]["models"]["example-local"] = 10
        issue = self.issue(CANOPY, 2)
        self.assertEqual(self.decision(CANOPY, 2), ("WAIT", "dependency_incomplete"))
        issue["current"]["dependencies"] = []
        self.assertEqual(self.decision(CANOPY, 2), ("NEEDS_INPUT", "approval_contract_changed"))
        for refs in (["Example/atlas#2"], [f"{CANOPY}#2"], [f"{ATLAS}#2", f"{ATLAS}#2"]):
            with self.subTest(refs=refs):
                issue["current"]["dependencies"] = refs
                with self.assertRaises(InvalidSnapshot):
                    self.result()

    def test_project_required_check_gates_new_work_and_dependency_completion(self):
        project = self.snapshot["projects"][BEACON]
        active = self.issue(BEACON)
        active_pr = active["pr"]
        required = project["required_checks"][0]
        active_pr["checks"][required]["status"] = "FAIL"
        self.assertEqual(self.decision(BEACON), ("FIX", "required_check_failed_on_current_head"))
        active_pr["checks"][required]["head"] = "f" * 40
        self.assertEqual(self.decision(BEACON), ("WAIT", "check_evidence_stale"))
        project["required_checks"].append("new-policy-check")
        self.assertEqual(self.decision(BEACON), ("NEEDS_INPUT", "project_required_checks_changed"))
        self.assertEqual(self.decision(CANOPY)[0], "IMPLEMENT")
        self.issue(BEACON, 2)["pr"]["checks"].pop(required)
        self.assertEqual(self.decision(CANOPY), ("WAIT", "dependency_incomplete"))

    def test_historical_dependencies_survive_project_docs_and_base_changes(self):
        project = self.snapshot["projects"][BEACON]
        project.update(docs_version="docs-after-merge", bases={"next": "d" * 40})
        self.assertEqual(self.decision(BEACON), ("NEEDS_INPUT", "docs_version_changed"))
        self.assertEqual(self.decision(BEACON, 2), ("STOP", "issue_already_completed"))
        self.assertEqual(self.decision(CANOPY)[0], "IMPLEMENT")

    def test_pr_must_be_open_to_work_and_closed_to_satisfy_dependency(self):
        self.issue(ATLAS)["pr"]["open"] = False
        self.assertEqual(self.decision(ATLAS), ("NEEDS_INPUT", "open_draft_pull_request_required"))
        self.issue(BEACON, 2)["pr"]["open"] = True
        self.assertEqual(self.decision(CANOPY), ("WAIT", "dependency_incomplete"))

    def test_same_head_evidence_cannot_be_reused_for_a_new_issue_revision(self):
        issue = self.issue(ATLAS)
        pr = issue["pr"]
        revision = issue["current"]["revision"]
        for name in ("ci", "review", "ut", "e2e", "docs"):
            pr["checks"][name] = {"status": "PASS", "head": pr["head"], "revision": revision}
        pr.update(reported_head=pr["head"], reported_revision=revision)
        self.assertEqual(self.decision(ATLAS)[0], "NEEDS_REVIEW")
        issue["current"]["revision"] = "atlas-1-r2"
        issue["approval"]["contract"]["revision"] = "atlas-1-r2"
        self.assertEqual(self.decision(ATLAS), ("WAIT", "check_evidence_issue_revision_stale"))
        for check in pr["checks"].values():
            check["revision"] = "atlas-1-r2"
        self.assertEqual(self.decision(ATLAS), ("REPORT", "report_missing_on_current_head"))
        pr["reported_revision"] = "atlas-1-r2"
        self.assertEqual(self.decision(ATLAS)[0], "NEEDS_REVIEW")

    def test_required_checks_and_report_use_current_head(self):
        issue = self.issue(ATLAS)
        pr = issue["pr"]
        revision = issue["current"]["revision"]
        pr["checks"]["ci"]["status"] = "FAIL"
        self.assertEqual(self.decision(ATLAS), ("FIX", "required_check_failed_on_current_head"))
        for name in ("ci", "review", "ut", "e2e", "docs"):
            pr["checks"][name] = {"status": "PASS", "head": pr["head"], "revision": revision}
        self.assertEqual(self.decision(ATLAS), ("REPORT", "report_missing_on_current_head"))
        pr["reported_head"] = pr["head"]
        pr["reported_revision"] = revision
        self.assertEqual(self.decision(ATLAS), ("NEEDS_REVIEW", "required_checks_and_report_match_current_head"))
        pr["checks"]["docs"]["status"] = "SKIPPED"
        self.assertEqual(self.decision(ATLAS), ("NEEDS_INPUT", "required_check_unavailable"))
        pr["changed_paths"] = ["src/indexing/example.txt"]
        self.assertEqual(self.decision(ATLAS), ("STOP", "pull_request_out_of_scope"))

    def test_work_branch_cannot_conflict_with_any_project_base(self):
        project = self.snapshot["projects"][CANOPY]
        project["bases"]["release"] = "e" * 40
        issue = self.issue(CANOPY)
        for branch in ("release", "main/issue-1"):
            with self.subTest(branch=branch):
                issue["current"]["scope"]["branch"] = branch
                issue["approval"]["contract"]["scope"]["branch"] = branch
                self.assertEqual(self.decision(CANOPY),
                                 ("NEEDS_INPUT", "work_branch_conflicts_with_project_base"))

    def test_open_pr_branch_reserves_ref_even_when_its_owner_is_blocked(self):
        owner = self.issue(ATLAS)
        owner["blocked"] = True
        contender = self.issue(ATLAS, 2)
        for branch, draft in (("issue/1", True), ("issue/1/nested", False)):
            with self.subTest(branch=branch, draft=draft):
                owner["pr"]["draft"] = draft
                contender["current"]["scope"]["branch"] = branch
                contender["approval"]["contract"]["scope"]["branch"] = branch
                self.assertEqual(self.decision(ATLAS, 2), ("WAIT", "open_pull_request_branch_conflict"))
        owner["pr"]["open"] = False
        self.assertEqual(self.decision(ATLAS, 2)[0], "IMPLEMENT")

    def test_active_runs_and_branch_path_locks(self):
        self.snapshot["capacity"]["global"] = 10
        self.snapshot["capacity"]["models"]["example-local"] = 10
        run = {"issue": f"{ATLAS}#1", "model": "example-local", "branch": "issue/1", "paths": ["src"]}
        self.snapshot["active_runs"].append(run)
        self.assertEqual(self.decision(ATLAS), ("WAIT", "issue_already_active"))
        self.assertEqual(self.decision(ATLAS, 2), ("WAIT", "path_conflict"))
        run.update(branch="issue/2/nested", paths=["sibling"])
        self.assertEqual(self.decision(ATLAS, 2), ("WAIT", "branch_conflict"))
        self.assertEqual(self.decision(BEACON)[0], "VERIFY")

    def test_independent_global_model_and_project_caps(self):
        baseline = deepcopy(self.snapshot)
        for field, reason in (("global", "global_capacity_exhausted"), ("models", "model_capacity_exhausted")):
            with self.subTest(field=field):
                self.snapshot = deepcopy(baseline)
                self.snapshot["capacity"][field] = 1 if field == "global" else {"example-local": 1}
                self.assertEqual(self.decision(ATLAS), ("WAIT", reason))
        self.snapshot = baseline
        self.snapshot["projects"][ATLAS]["capacity"] = 0
        self.assertEqual(self.decision(ATLAS), ("WAIT", "project_capacity_exhausted"))
        self.snapshot["capacity"]["global"] = 3
        self.snapshot["active_runs"] = [
            {"issue": f"{ATLAS}#99", "model": "example-local", "branch": "reserved", "paths": ["other"]}
        ]
        self.snapshot["projects"][ATLAS]["capacity"] = 2
        self.assertEqual(self.decision(CANOPY), ("WAIT", "global_capacity_exhausted"))

    def test_priority_then_impact_then_proximity_then_wait_age(self):
        self.snapshot["capacity"]["global"] = 1
        self.assertEqual(self.result()["run_plans"][0]["issue"], f"{BEACON}#1")
        target = self.issue(CANOPY)
        target["wait_age"] = 500
        self.assertEqual(self.result()["run_plans"][0]["issue"], f"{BEACON}#1")
        target["impact"] += 1
        self.assertEqual(self.result()["run_plans"][0]["issue"], f"{CANOPY}#1")
        self.issue(ATLAS)["priority"] += 1
        self.assertEqual(self.result()["run_plans"][0]["issue"], f"{ATLAS}#1")

    def test_budget_emergency_stop_duplicate_and_stale(self):
        issue = self.issue(ATLAS)
        issue["minutes_used"] = 20
        atlas_plan = next(item for item in self.result()["run_plans"] if item["issue"] == f"{ATLAS}#1")
        self.assertEqual(atlas_plan["max_minutes"], 25)
        issue["attempts_used"] = 3
        self.assertEqual(self.decision(ATLAS), ("STOP", "budget_exhausted"))
        self.snapshot["emergency_stop"] = True
        self.assertEqual(self.result()["run_plans"], [])
        self.assertEqual(self.decision(BEACON), ("STOP", "emergency_stop"))
        self.snapshot["projects"][ATLAS]["issues"].append(issue)
        with self.assertRaisesRegex(InvalidSnapshot, "unique issue id"):
            self.result()
        self.snapshot["evaluation_time"] = "2026-12-16T01:00:00Z"
        with self.assertRaisesRegex(InvalidSnapshot, "freshness"):
            self.result()
