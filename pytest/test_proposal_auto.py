"""Regression coverage for the Proposal-level authorization boundary."""

import json

import pytest

from test_build_batches import BatchedScenario, now
from test_proposal_paths import proposal_review, replace, upgrade_draft_flowchart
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
    upgrade_draft_flowchart(case.plan)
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

@pytest.mark.parametrize("return_from,mode", [("Runtime", "auto"), ("Building", "manual")])
def test_joint_return_and_rebind_reuses_one_reviewed_user_approval(tmp_path, return_from, mode):
    from test_auto_workflow import approve_auto, begin_runtime
    from pathlib import Path

    case = BatchedScenario(tmp_path)
    if mode == "auto":
        approve_auto(case)
        begin_runtime(case, "B01", "T01")
        case.cli("runtime-authorize")
    else:
        case.cli("init", "--build-plan", case.plan, "--evidence", case.approval("B01", "T01"))
        case.build("B01", "T01", initialize=False)
    if return_from == "Runtime":
        attempt = case.run_and_review("R01", route="Building")
        active = json.loads(case.state.read_bytes())
        decision = {"decision_type": "user_spec_change", "route": "Proposal",
                    "step_run_hash": attempt["step_run_hash"],
                    "review_sha256": active["runtime"]["steps"]["R01"][-1]["review"]["receipt"]["sha256"]}
        command = ("runtime-return", "R01")
    else:
        active = json.loads(case.state.read_bytes())
        decision = {"route": "Proposal", "build_plan_sha256": hash_file(case.plan),
                    "report_sha256": active["evidence"]["building_audit"][0]["sha256"]}
        command = ("building-return",)

    draft = tmp_path / ".tmp/replacement-draft"
    candidate = draft / case.plan.name
    text = case.plan.read_text(encoding="utf-8").replace(
        "| T01 | scripts/build/main.py | 新增 |", "| T01 | scripts/build/main.py | 既有 |").replace(
        "## 源数据、算法与输出", "## 源数据、算法与输出\nA revised scientific method.")
    if mode == "manual":
        text = text.replace("## 批准", "## 批准\n- execution_mode: manual")
    case.file(candidate, text)
    candidate_tasks = {}
    for task_id, path in case.tasks.items():
        candidate_tasks[task_id] = case.file(draft / path.relative_to(case.plan.parent),
                                            path.read_text(encoding="utf-8"))
    replace(candidate, "decision: approved", "decision: pending")
    upgrade_draft_flowchart(candidate)
    replace(candidate, "decision: pending", "decision: approved")
    task_ids = list(candidate_tasks) if mode == "auto" else ["T01"]
    approval = {"build_plan_sha256": hash_file(candidate), "execution_mode": mode, "batch_id": "B01",
                "task_specs": {key: hash_file(candidate_tasks[key]) for key in task_ids},
                "user_message_ref": "joint-user-approval", "approved_at": now()}
    receipt = case.file(".tmp/joint-spec-approval.json", approval)
    if return_from == "Runtime":
        return_path = case.runtime_dir / "evidence" / "joint-return.json"
    else:
        return_path = case.state.parent / "joint-return.json"

    def return_receipt():
        return case.file(return_path, {**decision, "reason": "User explicitly approves the reviewed replacement",
                                     "user_message_ref": approval["user_message_ref"],
                                     "decided_at": approval["approved_at"],
                                     "combined_spec_approval": {
                                         "draft_plan": str(candidate),
                                         "approval_receipt": {"path": str(receipt), "sha256": hash_file(receipt)}
                                     }})

    before = case.state.read_bytes()
    case.cli(*command, "--evidence", return_receipt(), denied="passing")
    assert case.state.read_bytes() == before
    for scope in (["B01", "B02"] if mode == "auto" else ["B01"]):
        review_pass(candidate, scope, draft)
    # Registering the reviews after a user message cannot retroactively authorize
    # this combined return.
    case.cli(*command, "--evidence", return_receipt(), denied="must follow the independent Proposal review")
    assert case.state.read_bytes() == before
    approval["approved_at"] = now()
    approval["user_message_ref"] = "joint-reviewed-version-approval"
    case.file(receipt, approval)
    case.cli(*command, "--evidence", return_receipt())

    returned = json.loads(case.state.read_bytes())
    assert returned["status"] == "proposal"
    assert returned["next_allowed_actions"] == ["rebind_combined_proposal"]
    allowed = json.loads(case.cli("allowed", "rebind_combined_proposal").stdout)
    assert allowed["approval_receipt"] == str(receipt)
    assert allowed["draft_plan"] == str(candidate)
    entry = (returned["runtime_history"][-1]["return_decisions"][-1] if return_from == "Runtime"
             else returned["building_history"][-1]["proposal_return"])
    assert entry["combined_spec_approval"]["approval_receipt"]["sha256"] == hash_file(receipt)
    for key, snapshot in returned["building_history"][-1]["spec_snapshots"].items():
        assert hash_file(Path(snapshot["path"])) == snapshot["sha256"]

    # Relocate identical reviewed specification bytes to the canonical paths.
    case.plan.write_bytes(candidate.read_bytes())
    for task_id, path in case.tasks.items():
        path.write_bytes(candidate_tasks[task_id].read_bytes())
    before = case.state.read_bytes()
    source_review = Path(entry["combined_spec_approval"]["reviews"][0]["receipt"]["path"])
    review_bytes = source_review.read_bytes()
    source_review.write_bytes(review_bytes + b"\n")
    case.cli("proposal-rebind", "--build-plan", case.plan, "--evidence", receipt,
             spec_review_fixture=False, denied="combined Spec approval evidence differs")
    assert case.state.read_bytes() == before
    source_review.write_bytes(review_bytes)
    # A different receipt with the same user message cannot replace the bound one.
    forged = case.file(".tmp/other-joint-approval.json", approval)
    case.cli("proposal-rebind", "--build-plan", case.plan, "--evidence", forged,
             spec_review_fixture=False, denied="combined Spec approval evidence differs")
    assert case.state.read_bytes() == before
    old = case.plan.read_bytes()
    case.plan.write_bytes(old + b"\nUnapproved change.\n")
    case.cli("proposal-rebind", "--build-plan", case.plan, "--evidence", receipt,
             spec_review_fixture=False, denied="exact reviewed replacement Plan")
    assert case.state.read_bytes() == before
    case.plan.write_bytes(old)
    # Canonical-path review receipts are derived only from the exact registered
    # independent draft reviews. No user reapproval or second reviewer is needed.
    case.cli("proposal-rebind", "--build-plan", case.plan, "--evidence", receipt, spec_review_fixture=False)
    rebound = json.loads(case.state.read_bytes())
    assert rebound["status"] == "building_incomplete"
    assert rebound["spec_approval"]["user_message_ref"] == approval["user_message_ref"]
    assert rebound["spec_approval"]["approved_at"] == approval["approved_at"]
    assert rebound["spec_approval"]["execution_mode"] == mode
    assert rebound["refs"]["spec_approval"]["sha256"] == hash_file(receipt)
    if mode == "auto":
        assert rebound["proposal_authorization"]["approval"] == approval
    case.cli("status")
