"""Exercise one user-approved Proposal through the real Harness CLI."""

import json
from pathlib import Path

from test_build_batches import BatchedScenario
from test_proposal_auto import review_pass
from test_proposal_paths import proposal_review, replace
from test_unit_git import git


def ledger(case):
    return json.loads(case.state.read_text(encoding="utf-8"))


def approve_auto(case):
    replace(case.plan, "## 批准", "## 批准\n- execution_mode: auto")
    replace(case.tasks["T02"], "approval_status: pending", "approval_status: approved")
    git(case.root, "add", "specs")
    git(case.root, "commit", "--quiet", "-m", "approve complete auto proposal")

    for node in ("B01", "B02"):
        query = proposal_review(case.plan, node)
        assert query.returncode == 0, query.stderr
        target = json.loads(query.stdout)
        report = case.file(f".tmp/proposal-review-{node}.json", {
            "review_key": target["review_key"], "reviewer": f"independent-{node}",
            "verdict": "PASS", "blockers": [], "questions": [],
        })
        registered = proposal_review(case.plan, node, "--evidence", report)
        assert registered.returncode == 0, registered.stderr
        assert json.loads(registered.stdout)["next_action"] == "present_spec_gate"

    receipt = case.approval("B01", "T01", "T02", message_ref="user-approved-complete-proposal")
    value = json.loads(receipt.read_text(encoding="utf-8"))
    case.file(receipt, {**value, "execution_mode": "auto"})
    case.cli("init", "--build-plan", case.plan, "--evidence", receipt, spec_review_fixture=False)
    return receipt


def begin_runtime(case, node, task, *, verify_historical_receipt=None, **kwargs):
    case.build(node, task, initialize=False, **kwargs)
    assert "initialize_runtime" in ledger(case)["next_allowed_actions"]
    if verify_historical_receipt is not None:
        path = Path(verify_historical_receipt["path"])
        original = path.read_bytes()
        state = case.state.read_bytes()
        try:
            path.write_bytes(original + b"\n")
            case.cli("runtime-init", denied="fingerprint changed")
            assert case.state.read_bytes() == state
        finally:
            path.write_bytes(original)
    case.cli("runtime-init")
    record = ledger(case)["runtime"]["building_audit"]["binding"]
    assert record["decision_source"] == "proposal_authorization"
    assert record["user_message_ref"] == "user-approved-complete-proposal"
    assert record["accepted_limitations"] == case.building["limitations"]


def execute(case, step, *, route=None):
    run = ledger(case)["runtime"]
    if not any(step in entry["approval"]["steps"] for entry in run["authorizations"]):
        case.cli("runtime-authorize")
    return case.run_and_review(step, route=route)


def test_auto_build_runtime_audit_and_next_node(tmp_path):
    case = BatchedScenario(tmp_path)
    original = approve_auto(case)
    approval_bytes = original.read_bytes()
    begin_runtime(case, "B01", "T01", assessment="PASS_WITH_NOTES",
                  limitations=["Fixture Building limitation"])
    execute(case, "R01")
    initial = case.audit_scope("N01", assessment="PASS_WITH_NOTES",
                               limitations=["Fixture output limitation"])
    assert "accept_runtime_audit" in ledger(case)["next_allowed_actions"]
    case.cli("runtime-accept", "N01")
    accepted = ledger(case)["runtime"]["audits"]["N01"]["acceptance"]
    assert accepted["decision_source"] == "proposal_authorization"
    assert accepted["user_message_ref"] == "user-approved-complete-proposal"
    assert accepted["accepted_limitations"] == ["Fixture output limitation"]
    execute(case, "R02")
    case.audit_scope("N02")
    case.cli("runtime-accept", "N02")
    case.cli("runtime-next-batch")
    assert "rebind_authorized_node" in ledger(case)["next_allowed_actions"]

    # A changed later Task MD must require fresh user approval.
    before = ledger(case)
    task = case.tasks["T02"]
    content = task.read_bytes()
    replace(task, "## 上下游影响", "## 上下游影响\nChange the scientific scope.")
    denied = case.cli("proposal-rebind", "--build-plan", case.plan,
                      denied="auto Proposal authorization", spec_review_fixture=False)
    assert denied.returncode
    assert ledger(case) == before
    task.write_bytes(content)

    case.cli("proposal-rebind", "--build-plan", case.plan, spec_review_fixture=False)
    assert ledger(case)["spec_approval"]["batch_id"] == "B02"
    begin_runtime(case, "B02", "T02")
    execute(case, "R03")
    case.audit_scope("N03")
    case.cli("runtime-accept", "N03")
    report = case.file("reports/auto-finish.md",
                       "## 阶段性结果\nAll approved nodes delivered.\n\n## 结果局限\nFixture output limitation.\n")
    delivered = case.cli("runtime-finish", "--artifact", report)
    assert delivered["status"] == "runtime_finished"
    assert set(delivered["result_manifest"]) == {"R01", "R02", "R03"}
    assert delivered["limitations"]["N01"] == ["Fixture output limitation"]
    assert ["Fixture Building limitation"] in delivered["building_limitations"].values()
    assert ledger(case)["runtime_history"][0]["audits"]["N01"]["audit_id"] == initial["audit_id"]
    published = delivered["result_manifest"]["R03"]["results/data/third.csv"]
    assert Path(published["path"]).read_text(encoding="utf-8") == "synthetic!!!"
    assert original.read_bytes() == approval_bytes


def test_manual_to_auto_requires_fresh_approval_at_batch_handoff(tmp_path):
    case = BatchedScenario(tmp_path)
    case.cli("init", "--build-plan", case.plan, "--evidence", case.approval("B01", "T01"))
    case.build("B01", "T01")
    case.authorize_steps("R01")
    case.run_and_review("R01")
    case.accept_scope("N01", case.audit_scope("N01"))
    case.authorize_steps("R02")
    case.run_and_review("R02")
    case.accept_scope("N02", case.audit_scope("N02"))
    case.cli("runtime-next-batch")

    replace(case.plan, "## 批准", "## 批准\n- execution_mode: auto")
    replace(case.tasks["T02"], "approval_status: pending", "approval_status: approved")
    original = case.state.read_bytes()
    case.cli("proposal-rebind", "--build-plan", case.plan, spec_review_fixture=False,
             denied="fresh Spec approval evidence")
    assert case.state.read_bytes() == original
    for scope in ("B01", "B02"):
        review_pass(case.plan, scope, case.root / ".tmp")
    receipt = case.approval("B02", "T01", "T02", message_ref="user-approved-complete-proposal")
    value = json.loads(receipt.read_text(encoding="utf-8"))
    case.file(receipt, {**value, "execution_mode": "auto"})
    case.cli("proposal-rebind", "--build-plan", case.plan, "--evidence", receipt, spec_review_fixture=False)
    state = ledger(case)
    assert state["spec_approval"]["batch_id"] == "B02"
    assert state["proposal_authorization"]["approval"]["user_message_ref"] == "user-approved-complete-proposal"
    git(case.root, "add", "specs")
    git(case.root, "commit", "--quiet", "-m", "approve automatic continuation")
    begin_runtime(case, "B02", "T02")
    execute(case, "R03")
    case.audit_scope("N03")
    case.cli("runtime-accept", "N03")
    assert ledger(case)["status"] == "runtime_finish_pending"


def test_auto_technical_return_to_building_and_scope_change_gate(tmp_path):
    case = BatchedScenario(tmp_path)
    original = approve_auto(case)
    begin_runtime(case, "B01", "T01")
    attempt = execute(case, "R01", route="Building")
    assert "return_building" in ledger(case)["next_allowed_actions"]
    decision = {
        "decision_source": "proposal_authorization", "route": "Building",
        "reason": "Independent review found an implementation defect.",
        "step_run_hash": attempt["step_run_hash"],
    }
    path = case.attachment("auto-return", {**decision, "route": "Proposal"})
    result = case.cli("runtime-return", "R01", "--evidence", path, denied="open technical repair")
    assert result.returncode
    before = case.state.read_bytes()
    injected = case.attachment("auto-return-injected-direction", {
        **decision, "direction_ref": {"path": str(path), "sha256": "0" * 64},
    })
    case.cli("runtime-return", "R01", "--evidence", injected,
             denied="must not supply machine or human approval fields")
    assert case.state.read_bytes() == before
    path = case.attachment("auto-return", decision)
    case.cli("runtime-return", "R01", "--evidence", path)
    state = ledger(case)
    assert state["status"] == "building_incomplete"
    assert state["runtime_history"][-1]["return_decisions"][-1]["decision"]["decision_source"] == "proposal_authorization"

    prior_decision = state["runtime_history"][-1]["return_decisions"][-1]
    begin_runtime(case, "B01", "T01", audit_suffix="-repair",
                  verify_historical_receipt=prior_decision["receipt"])
    execute(case, "R01")
    case.audit_scope("N01")
    case.cli("runtime-accept", "N01")
    execute(case, "R02")
    case.audit_scope("N02")
    case.cli("runtime-accept", "N02")
    case.cli("runtime-next-batch")
    case.cli("proposal-rebind", "--build-plan", case.plan, spec_review_fixture=False)
    assert ledger(case)["spec_approval"]["batch_id"] == "B02"
    assert json.loads(original.read_text(encoding="utf-8"))["user_message_ref"] == "user-approved-complete-proposal"


def test_auto_formal_runtime_audit_repair(tmp_path):
    case = BatchedScenario(tmp_path)
    approve_auto(case)
    begin_runtime(case, "B01", "T01")
    execute(case, "R01")
    rejected = case.audit_scope("N01", assessment="CHANGES_REQUIRED", route="Runtime")
    assert "return_runtime" in ledger(case)["next_allowed_actions"]
    case.cli("runtime-accept", "N01", denied="return")
    request = {
        "decision_source": "proposal_authorization", "audit_id": rejected["audit_id"],
        "scope_hash": rejected["scope_hash"], "route": "Runtime",
        "reason": "Independent audit requires rerunning the approved calculation.",
        "steps": ["R01"], "changes": ["state"],
    }
    before = case.state.read_bytes()
    evidence_dir = case.root / case.runtime_dir / "evidence"
    machine_receipts = set(evidence_dir.glob("auto-*.json"))
    case.cli("runtime-return", "N01", "--evidence",
             case.attachment("invalid-rerun", {**request, "steps": ["R03"]}), denied="exceed")
    assert case.state.read_bytes() == before
    assert set(evidence_dir.glob("auto-*.json")) == machine_receipts
    case.cli("runtime-return", "N01", "--evidence", case.attachment("auto-rerun", request))
    run = ledger(case)["runtime"]
    assert run["return_decisions"][-1]["decision"]["decision_source"] == "proposal_authorization"
    assert len(run["archived_audits"]) == 1
    case.cli("runtime-authorize")
    case.run_and_review("R01")
    repaired = case.audit_scope("N01", report_suffix="-repair")
    case.cli("runtime-accept", "N01")
    assert repaired["scope_hash"] != rejected["scope_hash"]
    execute(case, "R02")
    case.audit_scope("N02")
    case.cli("runtime-accept", "N02")
    assert ledger(case)["status"] == "batch_complete_pending"


def test_auto_formal_building_audit_implementation_repair(tmp_path):
    case = BatchedScenario(tmp_path)
    approve_auto(case)
    case.build("B01", "T01", assessment="CHANGES_REQUIRED", return_stage="Building",
               register_gate=False, initialize=False)
    failed = ledger(case)
    assert "repair_building_audit" in failed["next_allowed_actions"]
    report = failed["evidence"]["building_audit"][0]
    decision = {
        "decision_source": "proposal_authorization", "route": "Building",
        "build_plan_sha256": failed["refs"]["build_plan"]["sha256"],
        "report_sha256": report["sha256"], "reason": "Formal auditor found an implementation defect.",
    }
    case.cli("building-return", "--evidence", case.file(case.state.parent / "formal-building-repair.json", decision))
    state = ledger(case)
    assert state["status"] == "building_incomplete"
    assert state["building_history"][-1]["evidence"]["building_audit"] == [report]
    assert state["spec_approval"] == failed["spec_approval"]
    prior_repair = state["building_history"][-1]["building_repair"]
    begin_runtime(case, "B01", "T01", audit_suffix="-formal-repair",
                  verify_historical_receipt=prior_repair["receipt"])
    execute(case, "R01")
    case.audit_scope("N01")
    case.cli("runtime-accept", "N01")
    execute(case, "R02")
    case.audit_scope("N02")
    case.cli("runtime-accept", "N02")
    case.cli("runtime-next-batch")
    case.cli("proposal-rebind", "--build-plan", case.plan, spec_review_fixture=False)
    assert ledger(case)["spec_approval"]["batch_id"] == "B02"


def test_auto_failed_overall_review_requires_user_decision(tmp_path):
    case = BatchedScenario(tmp_path)
    approve_auto(case)
    case.build("B01", "T01", assessment="CHANGES_REQUIRED", return_stage="Building",
               register_gate=False, initialize=False, overall_verdict="CHANGES_REQUIRED")
    state = ledger(case)
    assert "wait_for_user_decision" in state["next_allowed_actions"]
    assert "repair_building_audit" not in state["next_allowed_actions"]
    report = state["evidence"]["building_audit"][0]
    decision = {
        "decision_source": "proposal_authorization", "route": "Building",
        "build_plan_sha256": state["refs"]["build_plan"]["sha256"],
        "report_sha256": report["sha256"], "reason": "Cannot reopen an exhausted Overall Review.",
    }
    evidence = case.file(case.state.parent / "exhausted-repair.json", decision)
    before = case.state.read_bytes()
    case.cli("building-return", "--evidence", evidence, denied="Overall Review PASS")
    assert case.state.read_bytes() == before
