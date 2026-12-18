"""Regression coverage for the Proposal-level authorization boundary."""

import json

import pytest

from test_build_batches import BatchedScenario, now
from test_proposal_paths import proposal_review, replace
from test_unit_git import git, hash_file


def test_new_plan_defaults_to_auto_and_legacy_plan_stays_manual(monkeypatch):
    from test_sdd_harness import SCRIPT

    monkeypatch.syspath_prepend(str(SCRIPT.parent))
    from sdd_auto import execution_mode

    template = SCRIPT.parents[3] / "templates" / "build-plan.md"
    content = template.read_text(encoding="utf-8")
    assert execution_mode(content) == "auto"
    assert execution_mode(content.replace("execution_mode: auto", "execution_mode: manual")) == "manual"
    assert execution_mode(content.replace("- execution_mode: auto", "")) == "manual"


def review_pass(plan, scope, output):
    query = proposal_review(plan, scope)
    assert query.returncode == 0, query.stderr
    target = json.loads(query.stdout)
    receipt = output / (scope + "-review.json")
    receipt.parent.mkdir(parents=True, exist_ok=True)
    receipt.write_text(json.dumps({
        "review_key": target["review_key"], "reviewer": "independent-spec-reviewer",
        "verdict": "PASS", "blockers": [], "questions": [],
    }), encoding="utf-8")
    result = proposal_review(plan, scope, "--evidence", receipt)
    assert result.returncode == 0, result.stderr
    return target["review_key"]


def test_auto_proposal_requires_complete_reviews_and_immutable_full_authorization(tmp_path, monkeypatch):
    case = BatchedScenario(tmp_path)
    # Review before choosing mode or filling the approval metadata.
    replace(case.plan, "decision: approved", "decision: pending")
    replace(case.tasks["T01"], "approval_status: approved", "approval_status: pending")
    keys = {scope: review_pass(case.plan, scope, tmp_path / ".tmp")
            for scope in ("B01", "B02")}
    replace(case.plan, "decision: pending",
            "decision: approved\n- execution_mode: auto\n- approved_by: user")
    for task in case.tasks.values():
        replace(task, "approval_status: pending",
                "approval_status: approved\n- approved_by：user")

    for scope, expected in keys.items():
        current = proposal_review(case.plan, scope)
        assert current.returncode == 0, current.stderr
        assert json.loads(current.stdout)["review_key"] == expected

    approval = {
        "execution_mode": "auto", "build_plan_sha256": hash_file(case.plan),
        "task_specs": {task: hash_file(path) for task, path in case.tasks.items()},
        "approved_at": now(), "user_message_ref": "actual-user-proposal-approval",
    }
    full_receipt = case.file(".tmp/auto-approval.json", approval)
    partial_receipt = case.file(".tmp/partial-approval.json", {
        **approval, "task_specs": {"T01": approval["task_specs"]["T01"]},
    })
    arguments = ["--build-plan", case.plan]
    case.cli("init", *arguments, "--evidence", partial_receipt,
             spec_review_fixture=False, denied="all indexed Task MD fingerprints")
    missing_mode = case.file(".tmp/no-mode-approval.json", {
        key: value for key, value in approval.items() if key != "execution_mode"
    })
    case.cli("init", *arguments, "--evidence", missing_mode,
             spec_review_fixture=False, denied="execution_mode must match")
    manual_receipt = case.file(".tmp/manual-approval.json", {**approval, "execution_mode": "manual"})
    case.cli("init", *arguments, "--evidence", manual_receipt,
             spec_review_fixture=False, denied="execution_mode must match")
    review_path = tmp_path / ".tmp/sdd/proposal-reviews/build_plan" / (keys["B02"] + ".json")
    review_bytes = review_path.read_bytes()
    review_path.unlink()
    case.cli("init", *arguments, "--evidence", full_receipt,
             spec_review_fixture=False, denied="passing review of every scope")
    assert not case.state.exists()
    review_path.write_bytes(review_bytes)

    case.cli("init", *arguments, "--evidence", full_receipt, spec_review_fixture=False)
    content = case.state.read_bytes()
    state = json.loads(content)
    assert state["proposal_authorization"]["approval"] == approval
    assert state["proposal_authorization"]["receipt"] == state["refs"]["spec_approval"]
    assert len(state["proposal_authorization"]["reviews"]) == 2
    assert state["spec_approval"]["task_specs"] == {"T01": approval["task_specs"]["T01"]}
    assert state["spec_approval"]["batch_id"] == "B01"
    assert state["spec_approval"]["user_message_ref"] == approval["user_message_ref"]
    assert state["spec_approval"]["decision_source"] == "proposal_authorization"

    future = case.tasks["T02"]
    original = future.read_bytes()
    future.write_bytes(original + b"\nUnexpected change after approval.\n")
    case.cli("status", denied="all indexed Task MD fingerprints")
    assert case.state.read_bytes() == content
    future.write_bytes(original)
    review_path.write_bytes(review_bytes + b"\n")
    case.cli("status", denied="bound independent reviews changed")
    review_path.write_bytes(review_bytes)
    case.cli("status")

    decision = case.file(case.state.parent / "return-to-proposal.json", {
        "route": "Proposal", "build_plan_sha256": approval["build_plan_sha256"],
        "report_sha256": None, "reason": "User requests a new scientific design.",
        "user_message_ref": "explicit-scientific-return", "decided_at": now(),
    })
    case.cli("building-return", "--evidence", decision)
    case.cli("proposal-rebind", "--build-plan", case.plan, spec_review_fixture=False,
             denied="fresh Spec approval evidence")
    replace(case.plan, "execution_mode: auto", "execution_mode: manual")
    # Old auto authority remains in history while the user changes the new version.
    case.tasks["T01"].write_bytes(case.tasks["T01"].read_bytes() + b"\nRevised specification.\n")
    review_pass(case.plan, "B01", tmp_path / ".tmp")
    manual = case.file(".tmp/new-user-approval.json", {
        "execution_mode": "manual", "build_plan_sha256": hash_file(case.plan),
        "task_specs": {"T01": hash_file(case.tasks["T01"])},
        "batch_id": "B01", "approved_at": now(), "user_message_ref": "new-human-approval",
    })
    prior_receipt = full_receipt.read_bytes()
    before = case.state.read_bytes()
    full_receipt.write_bytes(prior_receipt + b"\n")
    case.cli("proposal-rebind", "--build-plan", case.plan, "--evidence", manual,
             spec_review_fixture=False, denied="evidence fingerprint changed")
    assert case.state.read_bytes() == before
    full_receipt.write_bytes(prior_receipt)
    case.cli("proposal-rebind", "--build-plan", case.plan, "--evidence", manual, spec_review_fixture=False)
    new_state = json.loads(case.state.read_bytes())
    assert "proposal_authorization" not in new_state
    assert new_state["spec_approval"]["user_message_ref"] == "new-human-approval"
    assert new_state["building_history"][-1]["proposal_authorization"]["approval"] == approval
    from test_sdd_harness import SCRIPT

    monkeypatch.syspath_prepend(str(SCRIPT.parent))
    from runtime_harness import require_fresh_batch_message_ref

    with pytest.raises(SystemExit, match="already used by an earlier batch or Runtime cycle"):
        require_fresh_batch_message_ref(new_state, "B01", "explicit-scientific-return", "Runtime authorization")
    with pytest.raises(SystemExit, match="already used by an earlier batch or Runtime cycle"):
        require_fresh_batch_message_ref(new_state, "B01", approval["user_message_ref"], "Building Audit acceptance")
    require_fresh_batch_message_ref(new_state, "B01", "fresh-manual-decision", "Runtime authorization")
    with pytest.raises(SystemExit, match="already used by an earlier batch or Runtime cycle"):
        require_fresh_batch_message_ref(new_state, None, "explicit-scientific-return", "Runtime authorization")


def test_auto_action_projection_preserves_registration_and_review_boundaries(tmp_path, monkeypatch):
    from test_sdd_harness import harness, SCRIPT

    monkeypatch.syspath_prepend(str(SCRIPT.parent))
    report = tmp_path / "building-audit.md"
    report.write_text("assessment: PASS_WITH_NOTES\n", encoding="utf-8")
    report_record = {"path": str(report), "sha256": hash_file(report)}
    plan = {"sha256": "plan"}
    contract = {"sha256": "contract"}
    parent = {"path": "approval", "sha256": "parent"}
    state = {
        "proposal_authorization": {"receipt": parent},
        "refs": {"build_plan": plan},
        "tasks": {"T01": {"task_spec_sha256": "task"}},
        "evidence": {"building_audit": [report_record]},
        "building_runtime_contract": contract,
    }
    actions = harness.controller_actions
    assert actions(state, "building_audit_gate")[0] == "register_building_gate"
    state["building_gate"] = {"audit": [report_record], "build_plan": plan, "task_specs": {"T01": "task"},
                              "audit_binding": {"report_sha256": report_record["sha256"],
                                                "contract_sha256": "stale-contract"}}
    assert actions(state, "building_audit_gate")[0] == "register_building_gate"
    state["building_gate"]["audit_binding"]["contract_sha256"] = contract["sha256"]
    assert actions(state, "building_audit_gate")[0] == "initialize_runtime"
    report.write_text("assessment: CHANGES_REQUIRED\nreturn_stage: Building\n", encoding="utf-8")
    report_record["sha256"] = hash_file(report)
    git(tmp_path, "init", "--quiet")
    git(tmp_path, "commit", "--allow-empty", "--quiet", "-m", "overall review baseline")
    commit = git(tmp_path, "rev-parse", "HEAD").stdout.strip()
    state["git"] = {"worktree": str(tmp_path)}
    overall = tmp_path / "overall-review.md"
    overall.write_text(f"# Overall Review\nHEAD: {commit}\nVerdict: CHANGES_REQUIRED\n", encoding="utf-8")
    review_record = {"path": str(overall), "sha256": hash_file(overall)}
    state["evidence"]["building_audit_pending"] = [review_record]
    assert actions(state, "building_audit_gate")[0] == "wait_for_user_decision"
    import runtime_harness
    from runtime_harness import verify_overall_review
    # Projection fixtures below deliberately model counts without real history files.
    # The end-to-end auto tests verify historical receipts through the real CLI.
    monkeypatch.setattr(runtime_harness, "verify_automatic_return_history", lambda state: None)
    with pytest.raises(SystemExit, match="requires Overall Review PASS"):
        verify_overall_review(state, [review_record], commit, audit=[report_record], require_pass=True)
    overall.write_text(f"# Overall Review\nHEAD: {commit}\nVerdict: PASS\n", encoding="utf-8")
    review_record["sha256"] = hash_file(overall)
    assert actions(state, "building_audit_gate")[0] == "repair_building_audit"
    state["building_history"] = [{"spec_approval": {}, "building_repair": {
        "decision": {"decision_source": "proposal_authorization", "proposal_authorization_ref": parent},
    }}]
    assert actions(state, "building_audit_gate")[0] == "wait_for_user_decision"
    state.pop("building_history")

    data = {"batch_id": "B01", "audits": {"N01": {"assessment": "PASS_WITH_NOTES"}},
            "steps": {"R01": [{"facts": {}, "review": {"verdict": "CHANGES_REQUIRED", "route": "Building"}}]},
            "contract": {"steps": {"R01": {"node": "N01", "needs": []}}}, "step_order": ["R01"],
            "return_decisions": []}
    state["runtime"] = data
    assert actions(state, "milestone_audit_gate") == ["accept_runtime_audit"]
    data["audits"]["N01"].update(assessment="CHANGES_REQUIRED", route="Runtime")
    assert actions(state, "milestone_audit_gate") == ["return_runtime"]
    original_attempts = data["steps"]["R01"]
    data["steps"]["R01"] = original_attempts * 6
    assert actions(state, "milestone_audit_gate") == ["wait_for_user_decision"]
    data["steps"]["R01"] = original_attempts
    # A downstream exhausted step prevents an otherwise eligible upstream rerun.
    data["steps"]["R02"] = original_attempts * 6
    data["contract"]["steps"]["R02"] = {"node": "N01", "needs": ["R01"]}
    data["step_order"].append("R02")
    assert actions(state, "milestone_audit_gate") == ["wait_for_user_decision"]
    del data["steps"]["R02"], data["contract"]["steps"]["R02"]
    data["step_order"].remove("R02")
    data["audits"]["N01"]["route"] = "Building"
    assert actions(state, "milestone_audit_gate") == ["return_building"]
    assert actions(state, "runtime_fix_pending") == ["return_building"]
    data["steps"]["R01"][-1]["review"]["route"] = "Runtime"
    assert actions(state, "runtime_fix_pending") == ["retry_runtime_step"]
    data["steps"]["R01"] += data["steps"]["R01"] * 5
    assert actions(state, "runtime_fix_pending") == ["wait_for_user_decision"]
    data["steps"]["R01"][-1]["review"]["route"] = "Building"
    data["return_decisions"] = [{"decision": {"decision_source": "proposal_authorization",
                                               "proposal_authorization_ref": parent}}] * 5
    assert actions(state, "milestone_audit_gate") == ["wait_for_user_decision"]
    assert actions(state, "runtime_fix_pending") == ["wait_for_user_decision"]
    data["return_decisions"] = []
    data["audits"]["N01"]["route"] = "Proposal"
    assert actions(state, "milestone_audit_gate") == ["wait_for_user_decision"]
    data["steps"]["R01"][-1]["review"]["route"] = "Proposal"
    assert actions(state, "runtime_fix_pending") == ["wait_for_user_decision"]

    # Manual mode retains the existing stage gate.
    state.pop("proposal_authorization")
    assert actions(state, "milestone_audit_gate") == ["wait_for_user_decision"]
