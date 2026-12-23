"""Exercise two independent Building gates and their shared final Runtime Audit."""

from datetime import datetime, timezone
import json
import sys
from pathlib import Path

import pytest

from test_proposal_paths import AUDIT_ROW, ENTRY, OUTPUT, proposal_review, replace, seed_legacy_review, write_proposal
from test_runtime_harness import AUDIT_TEMPLATE, Scenario, TEMPLATES, fingerprint
from test_unit_git import git, state_path


def now():
    return datetime.now(timezone.utc).isoformat()


class BatchedScenario(Scenario):
    def __init__(self, root, *, shared_entry=False):
        self.shared_entry = shared_entry
        self.root = self.unit = root
        self.state = state_path(root)
        self.plan, first = write_proposal(root)
        self.tasks = {"T01": first}
        self.tasks["T02"] = self.file(
            "specs/tasks/task-02/task-02.md",
            first.read_text(encoding="utf-8").replace("T01", "T02").replace(
                "main.py", "main.py" if shared_entry else "next.py"),
        )
        replace(first, "approval_status: pending", "approval_status: approved")
        replace(self.plan, "decision: pending", "decision: approved")
        replace(self.plan, OUTPUT, OUTPUT + (
            "\n| O04 | First review | results/data/second.csv | Data | Runtime | T01-AC01 |"
            "\n| O05 | Later batch | results/data/third.csv | Data | Runtime | T02-AC01 |"
        ))
        second_entry = "main.py | 既有" if shared_entry else "next.py | 新增"
        replace(self.plan, ENTRY, ENTRY + f"\n| T02 | scripts/build/{second_entry} |")
        replace(self.plan, "| Count | 无 | T01-AC01 |",
                "| Count | 无 | T01-AC01 |\n"
                "| T02 | [Task MD](tasks/task-02/task-02.md) | Count | T01 | T02-AC01 |")
        replace(self.plan, "| R01 | T01 | 无 | Count | 无 | Smoke |",
                "| R01 | T01 | 无 | Count | 无 | Smoke |\n"
                "| R02 | T01 | R01、N01 | Count | 无 | Smoke |\n"
                "| R03 | T02 | R02、N02 | Count | 无 | Smoke |")
        replace(self.plan,
                "| 节点 ID | 节点目的 | 包含的运行步骤 | 前置节点 | 阶段性成果与验收条件 | 用户授权范围 |\n"
                "|---|---|---|---|---|---|\n| N01 | Count | R01 | 无 | Outputs | All |",
                "| 节点 ID | 节点目的 | 建设批次 | 前置建设要求 | 包含的运行步骤 | Runtime 前置节点 | 阶段性成果与验收条件 |\n"
                "|---|---|---|---|---|---|---|\n"
                "| N01 | Count | B01 | 无 | R01 | 无 | Outputs |\n"
                "| N02 | Count | B01 | 无 | R02 | N01 | Outputs |\n"
                "| N03 | Count | B02 | N01、N02 已验收 | R03 | N02 | Outputs |")
        git(root, "init", "--quiet")
        self.source = self.file("input.txt", "synthetic")
        git(root, "add", "specs", "input.txt")
        git(root, "commit", "--quiet", "-m", "proposal")

    def approval(self, batch, *task_ids, approved_at=None, message_ref=None):
        return self.file(f".tmp/{batch}-approval.json", {
            "batch_id": batch, "build_plan_sha256": fingerprint(self.plan),
            "task_specs": {task: fingerprint(self.tasks[task]) for task in task_ids},
            "approved_at": approved_at or now(), "user_message_ref": message_ref or f"user-spec-{batch}",
        })

    def build(self, batch, task_id, *, denied_message_ref=None, initialize=True, audit_suffix="",
              reject_worktree_report=False, legacy_report=False, spec_approval_ref=None, audit_denied=None,
              assessment="PASS", limitations=None, return_stage=None, register_gate=True, overall_verdict="PASS"):
        self.batch = batch
        self.directory = self.state.parent.relative_to(self.root) / "building" / (batch + audit_suffix)
        self.runtime_dir = self.state.parent.relative_to(self.root) / "runtime" / (batch + audit_suffix)
        spec = self.tasks[task_id]
        self.cli("register-task", task_id, "--action", "resume_or_redispatch_implementer", "--evidence", spec)
        base = git(self.root, "rev-parse", "HEAD").stdout.strip()
        script = self.file("scripts/build/" + ("main.py" if batch == "B01" or self.shared_entry else "next.py"),
                           "import pathlib, sys\nsource, target = map(pathlib.Path, sys.argv[1:])\n"
                           "target.write_text(source.read_text() + '!')\n"
                           f"# Building batch {batch}{audit_suffix}\n")
        git(self.root, "add", script)
        git(self.root, "commit", "--quiet", "-m", f"build {batch}")
        head = git(self.root, "rev-parse", "HEAD").stdout.strip()
        for status, content in (
            ("task_review_pending", f"Task {task_id}\nStatus: DONE\nCommit: {head}\nTDD Evidence"),
            ("task_complete", f"Task {task_id}\nReviewed HEAD: {head}\nVerdict: PASS"),
            ("final_review_pending", None),
            ("building_audit_pending", f"Overall Review\nHEAD: {head}\nVerdict: {overall_verdict}"),
        ):
            evidence = ["--evidence", self.file(self.directory / (status + ".md"), content)] if content else []
            self.cli("transition", "--to", status, *evidence)
        self.contract = {
            "run_id": batch + audit_suffix, "code_root": str(self.root), "code_commit": head,
            "build_plan_sha256": fingerprint(self.plan), "task_specs": {task_id: fingerprint(spec)},
            "inputs": {"source": {"path": "input.txt", "sha256": fingerprint(self.source),
                                  "identity": "synthetic fixture", "qualification": "test fixture"}},
            "nodes": {"N01": {"needs": []}, "N02": {"needs": ["N01"]}} if batch == "B01"
            else {"N03": {"needs": ["N02"]}},
            "steps": {},
        }
        paths = ["results/data/region/status.csv", "results/data/second.csv", "results/data/third.csv"]
        for i in ([1, 2] if batch == "B01" else [3]):
            source = "{input:source}" if i == 1 else "{upstream:R" + f"{i-1:02d}:" + paths[i-2] + "}"
            self.contract["steps"][f"R{i:02d}"] = {
                "node": f"N{i:02d}", "task_id": task_id, "acs": [task_id + "-AC01"],
                "needs": [f"R{i-1:02d}"] if i > 1 else [], "inputs": ["source"] if i == 1 else [],
                "outputs": [paths[i-1]], "executable_sha256": fingerprint(Path(sys.executable)),
                "resources": {"timeout_seconds": 15},
                "command": [sys.executable, script.relative_to(self.root).as_posix(), source,
                            "{output:" + paths[i-1] + "}"],
            }
            if self.shared_entry:
                step = self.contract["steps"][f"R{i:02d}"]
                step["code_inputs"] = {"runner": {"path": str(script), "sha256": fingerprint(script)}}
                step["command"][1] = "{code:runner}"
        report = (TEMPLATES / "building-audit-report.md").read_text(encoding="utf-8")
        report = report.replace("<当前审计 ID>", "building-" + batch + audit_suffix).replace(
            "assessment: PASS | PASS_WITH_NOTES | CHANGES_REQUIRED | BLOCKED", f"assessment: {assessment}")
        limitations = limitations or []
        report = report.replace("`limitations: []`（填写用户需接受的限制，使用 JSON 字符串数组）",
                                f"`limitations: {json.dumps(limitations, ensure_ascii=False)}`")
        report = report.replace("| | | | | |\n\n## 审计门禁记录", f"{AUDIT_ROW.replace('T01', task_id)}\n\n## 审计门禁记录")
        if return_stage is not None:
            report += f"\n- `return_stage: {return_stage}`\n"
        contract_path = self.attachment("contract", self.contract)
        relative_report = Path(f"audits/building/{batch}{audit_suffix}.md")
        if reject_worktree_report:
            for invalid in (self.root / relative_report, self.unit / relative_report.parent / "nested" / relative_report.name):
                misplaced = self.file(invalid, report)
                before = self.state.read_bytes()
                self.cli("transition", "--to", "building_audit_gate", "--evidence", misplaced,
                         denied="formal Building Audit")
                assert self.state.read_bytes() == before
        if legacy_report:
            report_path = self.file(relative_report, report +
                                    f"\n- `contract_sha256: {fingerprint(contract_path)}`\n")
            state = json.loads(self.state.read_text(encoding="utf-8"))
            state.update(status="building_audit_gate", phase="building_audit",
                         next_allowed_actions=["wait_for_user_decision"])
            state["evidence"]["building_audit"] = [{"path": str(report_path), "sha256": fingerprint(report_path)}]
            self.file(self.state, state)
        else:
            report_path = self.file(self.unit / relative_report, report)
            before = self.state.read_bytes()
            self.cli("transition", "--to", "building_audit_gate", "--evidence", report_path,
                     "--artifact", contract_path, denied=audit_denied)
            if audit_denied:
                assert self.state.read_bytes() == before
                return
        if not register_gate:
            return
        gate = self.file(self.directory / "gate.json", {
            "ledger": str(self.file(self.directory / "progress.md",
                                    f"Task {task_id}: complete (commits {base}..{head}, review clean) · {fingerprint(spec)}")),
            "tasks": {task_id: {"brief": str(self.file(self.directory / "brief.md", spec.read_text(encoding="utf-8")))}},
            "audit_binding": {"report_sha256": fingerprint(report_path), "contract_sha256": fingerprint(contract_path)},
        })
        self.cli("gate", "--evidence", gate)
        self.building = {
            "audit_id": "building-" + batch + audit_suffix, "report_sha256": fingerprint(report_path), "assessment": assessment,
            **{key: self.contract[key] for key in ("code_commit", "build_plan_sha256", "task_specs")},
            "contract_sha256": fingerprint(contract_path), "report_presented_at": now(),
            "accepted_at": now(), "acceptance_ref": f"user-building-{batch}{audit_suffix}",
            "spec_approval_ref": spec_approval_ref or ("user-revised-B02" if audit_suffix else f"user-spec-{batch}"),
            "audit_user_decision": "accepted", "accepted_audit_id": "building-" + batch + audit_suffix,
            "limitations": limitations, "accepted_limitations": limitations,
        }
        if denied_message_ref:
            stale = {**self.building, "acceptance_ref": denied_message_ref}
            self.cli("runtime-init", "--artifact", contract_path, "--evidence",
                     self.attachment("building-stale", stale), denied="already used")
        if initialize:
            self.cli("runtime-init", "--artifact", contract_path,
                     "--evidence", self.attachment("building", self.building))

    def attachment(self, name, data):
        return self.file(self.runtime_dir / "evidence" / (name + ".json"), data)

    def authorize_steps(self, *steps, denied=None, message_ref=None):
        evidence = self.attachment("auth-" + "-".join(steps), {
            "audit_id": self.building["audit_id"], "contract_sha256": self.building["contract_sha256"],
            "authorized_at": now(), "user_message_ref": message_ref or "user-runtime-" + "-".join(steps), "steps": list(steps),
        })
        self.cli("runtime-authorize", "--evidence", evidence, denied=denied)

    def run_and_review(self, step, actor="executor", *, route=None):
        attempt = self.cli("runtime-run", step, "--actor", actor)
        ac = self.contract["steps"][step]["acs"][0]
        verdict = "CHANGES_REQUIRED" if route else "PASS"
        ac_statuses = {ac: verdict}
        fields = {"step_run_hash": attempt["step_run_hash"], "verdict": verdict, "return_stage": route or "none",
                  "ac_statuses": json.dumps(ac_statuses)}
        tag = step if attempt["attempt"] == 1 else f"{step}-r{attempt['attempt']:02d}"
        report = self.file(self.runtime_dir / "reviews" / (tag + ".md"), "# Runtime Task Review\n" +
                           "\n".join(f"- `{key}: {value}`" for key, value in fields.items()))
        self.cli("runtime-review", step, "--evidence", self.attachment("review-" + tag, {
            "step_run_hash": attempt["step_run_hash"], "reviewer": "step-reviewer", "verdict": verdict,
            "acs": ac_statuses, "route": route, "report": str(report),
        }))
        return attempt

    def audit_scope(self, name, *, auditor="independent-auditor", denied=None, reject_worktree_report=False,
                    assessment="PASS", limitations=None, route=None, report_suffix=""):
        if name != "final_chain":
            self.cli("runtime-report", name)
        scope = self.cli("runtime-scope", name)
        rows = []
        for number in (range(1, 4) if name == "final_chain" else [int(name[1:])]):
            task = "T02" if number == 3 else "T01"
            rows.append(f"| {task}、R{number:02d}、N{number:02d} | Fixture | {task}-AC01 | PASS |")
        report = AUDIT_TEMPLATE.read_text(encoding="utf-8")
        report = report.replace("| | | | |\n\n## 审计门禁记录",
                                "\n".join(rows) + "\n\n## 审计门禁记录")
        report = report.replace("audit_scope: milestone | final_chain", f"audit_scope: {scope['audit_scope']}")
        report = report.replace("runtime_audit_id: <当前审计 ID>", f"runtime_audit_id: {scope['audit_id']}")
        report = report.replace("runtime_audit_status: PASS | PASS_WITH_NOTES | CHANGES_REQUIRED | BLOCKED",
                                f"runtime_audit_status: {assessment}")
        report = report.replace("return_stage: Proposal | Building | Runtime | none", f"return_stage: {route or 'none'}")
        limitations = limitations or []
        report = report.replace("`limitations: []`（将接受范围内的限制写为 JSON 字符串数组，单独成行）",
                                f"`limitations: {json.dumps(limitations, ensure_ascii=False)}`")
        relative_report = Path("audits/runtime") / (name + report_suffix + ".md")
        report_path = self.file(self.unit / relative_report, report)
        receipt = {
            "scope_hash": scope["scope_hash"], "auditor": auditor, "report": str(report_path),
            "report_sha256": fingerprint(report_path), "assessment": assessment, "limitations": limitations, "route": route,
        }
        if reject_worktree_report:
            misplaced = self.file(relative_report, report)
            before = self.state.read_bytes()
            self.cli("runtime-audit", name, "--evidence",
                     self.attachment("misplaced-" + name, {**receipt, "report": str(misplaced)}),
                     denied="formal Runtime Audit")
            assert self.state.read_bytes() == before
        return self.cli("runtime-audit", name, "--evidence", self.attachment("audit-" + name + report_suffix, receipt), denied=denied)

    def accept_scope(self, name, audit, *, denied=None, message_ref=None):
        self.cli("runtime-accept", name, "--evidence", self.attachment("accept-" + name, {
            "audit_id": audit["audit_id"], "scope_hash": audit["scope_hash"], "accepted_at": now(),
            "user_message_ref": message_ref or f"user-accept-{name}", "accepted_limitations": [],
        }), denied=denied)


def test_historical_code_rejects_mismatched_and_untracked_evidence(tmp_path, monkeypatch):
    scripts = Path(__file__).resolve().parents[1] / "skills/subagent-driven-development/scripts"
    monkeypatch.syspath_prepend(str(scripts))
    from runtime_harness import verify_completed_code

    git(tmp_path, "init", "--quiet")
    script = tmp_path / "runner.py"
    script.write_bytes(b"old\n")
    old = {"path": str(script), "sha256": fingerprint(script)}
    git(tmp_path, "add", script)
    git(tmp_path, "commit", "--quiet", "-m", "tracked runner")
    commit = git(tmp_path, "rev-parse", "HEAD").stdout.strip()
    script.write_bytes(b"new\n")
    verify_completed_code(old, tmp_path, commit)
    with pytest.raises(SystemExit, match="historical Git code fingerprint changed"):
        verify_completed_code({**old, "sha256": "0" * 64}, tmp_path, commit)
    untracked = tmp_path / "external.py"
    untracked.write_bytes(b"new\n")
    with pytest.raises(SystemExit, match="fingerprint changed"):
        verify_completed_code({**old, "path": str(untracked)}, tmp_path, commit)


def test_early_finish_cancels_later_batch_and_releases_worktree(tmp_path):
    case = BatchedScenario(tmp_path)
    case.cli("init", "--build-plan", case.plan, "--evidence", case.approval("B01", "T01"))
    case.build("B01", "T01")
    case.authorize_steps("R01", "R02")
    attempt = case.run_and_review("R01")
    decision = {
        "contract_sha256": case.building["contract_sha256"],
        "cancelled_steps": ["R02"], "cancelled_scopes": ["B02"],
        "passed_steps": {"R01": attempt["step_run_hash"]},
        "decided_at": now(), "user_message_ref": "user-close-node-plan", "reason": "The pilot suffices.",
    }
    case.cli("runtime-close-scope", "--evidence", case.attachment("close", {**decision, "cancelled_scopes": []}),
             denied="all later execution scopes")
    case.cli("runtime-close-scope", "--evidence", case.attachment("close", decision))
    scope = case.cli("runtime-scope", "N01")
    assert list(scope["steps"]) == ["R01"]
    assert case.cli("runtime-status")["early_finish"]["cancelled_nodes"] == ["N02"]
    case.accept_scope("N01", case.audit_scope("N01"))
    assert case.cli("runtime-status")["status"] == "runtime_finish_pending"
    case.cli("runtime-next-batch", denied="locks Runtime execution")
    finish = case.file("reports/finish-pilot.md", "## 阶段性结果\nR01 已验收。\n## 结果局限\nR02、N02 和 B02 已取消。\n")
    result = case.cli("runtime-finish", "--artifact", finish)
    assert list(result["result_manifest"]) == ["R01"]
    published = result["result_manifest"]["R01"]["results/data/region/status.csv"]
    assert Path(published["path"]).read_text(encoding="utf-8") == "synthetic!"
    next_plan, task = write_proposal(tmp_path, proposal_dir="specs/proposal-02-next", plan_name="build_plan_p02.md")
    replace(next_plan, "decision: pending", "decision: approved")
    replace(task, "approval_status: pending", "approval_status: approved")
    approval = case.file(".tmp/approval-next.json", {
        "build_plan_sha256": fingerprint(next_plan), "task_specs": {"T01": fingerprint(task)},
        "approved_at": now(), "user_message_ref": "user-spec-next",
    })
    scenario = Scenario.__new__(Scenario)
    scenario.state = tmp_path / ".tmp/sdd/build_plan_p02/state.json"
    scenario.cli("init", "--build-plan", next_plan, "--evidence", approval)
    assert scenario.state.is_file()


@pytest.mark.parametrize("shared_entry", [False, True], ids=["separate-entries", "explicit-shared-entry"])
def test_two_batches_use_separate_gates_and_finalize_all_accepted_results(tmp_path, shared_entry):
    case = BatchedScenario(tmp_path, shared_entry=shared_entry)
    for scope in ("B01", "B02"):
        seed_legacy_review(case.plan, scope)
    first_review = json.loads(proposal_review(case.plan, "B01").stdout)
    later_review = json.loads(proposal_review(case.plan, "B02").stdout)
    assert list(first_review["target"]["tasks"]) == ["T01"]
    assert list(later_review["target"]["tasks"]) == ["T02"]
    assert first_review["review_key"] != later_review["review_key"]
    premature = case.approval("B02", "T02")
    case.cli("init", "--build-plan", case.plan, "--evidence", premature, denied="eligible batch_id B01")
    case.cli("init", "--build-plan", case.plan, "--evidence", case.approval("B01", "T01", "T02"),
             denied="exactly the eligible Task")
    case.cli("init", "--build-plan", case.plan, "--evidence", case.approval("B01", "T01"))
    case.cli("register-task", "T02", "--action", "resume_or_redispatch_implementer", "--evidence",
             case.tasks["T02"], denied="differs from fresh Spec approval")
    case.build("B01", "T01", denied_message_ref="user-spec-B01")
    case.authorize_steps("R03", denied="unknown step")
    case.cli("runtime-scope", "final_chain", denied="requires all Building batches")
    case.cli("runtime-next-batch", denied="accept every current batch milestone")
    case.authorize_steps("R01", "R02", message_ref="user-spec-B01", denied="already used")
    case.authorize_steps("R01", message_ref="user-building-B01")
    case.authorize_steps("R02")
    case.run_and_review("R01", actor="first-batch-executor")
    first_audit = case.audit_scope("N01")
    case.accept_scope("N01", first_audit, message_ref="user-building-B01", denied="already used")
    case.accept_scope("N01", first_audit)
    case.cli("runtime-next-batch", denied="accept every current batch milestone")
    case.run_and_review("R02")
    case.accept_scope("N02", case.audit_scope("N02"))
    assert case.cli("runtime-next-batch")["next_batch"] == "B02"
    replace(case.tasks["T02"], "approval_status: pending", "approval_status: approved")
    stale = case.approval("B02", "T02", approved_at="2020-01-01T00:00:00+00:00")
    case.cli("proposal-rebind", "--build-plan", case.plan, "--evidence", stale, denied="fresh Spec approval")
    reused = case.approval("B02", "T02", message_ref="user-runtime-R02")
    case.cli("proposal-rebind", "--build-plan", case.plan, "--evidence", reused, denied="fresh Spec approval")
    replace(case.plan, "| N01 | Count |", "| N01 | Changed |")
    case.cli("proposal-rebind", "--build-plan", case.plan, "--evidence", case.approval("B02", "T02"),
             denied="completed Building batch plan rows changed")
    replace(case.plan, "| N01 | Changed |", "| N01 | Count |")
    if shared_entry:
        replace(case.plan, ENTRY, ENTRY.replace("新增", "既有"))
        case.cli("proposal-rebind", "--build-plan", case.plan, "--evidence", case.approval("B02", "T02"),
                 denied="completed Building batch plan rows changed")
        replace(case.plan, ENTRY.replace("新增", "既有"), ENTRY)
        downstream = "| T02 | scripts/build/main.py | 既有 |"
        replace(case.plan, downstream, downstream.replace("既有", "新增"))
        state_before = case.state.read_bytes()
        events = case.state.parent / "events.jsonl"
        events_before = events.read_bytes()
        case.cli("proposal-rebind", "--build-plan", case.plan, "--evidence", case.approval("B02", "T02"),
                 denied="declared 新增, expected 既有")
        assert case.state.read_bytes() == state_before
        assert events.read_bytes() == events_before
        replace(case.plan, downstream.replace("既有", "新增"), downstream)
    case.cli("proposal-rebind", "--build-plan", case.plan, "--evidence", case.approval("B02", "T02"))
    git(tmp_path, "add", "specs")
    git(tmp_path, "commit", "--quiet", "-m", "approve later task")
    case.build("B02", "T02", denied_message_ref="user-spec-B01")
    case.cli("runtime-run", "R03", "--actor", "executor", denied="not authorized")
    case.authorize_steps("R03", message_ref="user-building-B01", denied="already used by an earlier batch")
    case.authorize_steps("R03")
    result = case.run_and_review("R03")
    assert Path(result["outputs"]["results/data/third.csv"]["path"]).read_text(encoding="utf-8") == "synthetic!!!"
    audit = case.audit_scope("N03")
    stale_return = case.attachment("return-N03-stale", {
        "route": "Building", "reason": "synthetic review decision", "decided_at": now(),
        "user_message_ref": "user-spec-B01", "audit_id": audit["audit_id"], "scope_hash": audit["scope_hash"],
    })
    case.cli("runtime-return", "N03", "--evidence", stale_return, denied="already used by an earlier batch")
    current_return = case.attachment("return-N03-current", {
        **json.loads(stale_return.read_text(encoding="utf-8")), "user_message_ref": "user-runtime-R03",
    })
    case.cli("runtime-return", "N03", "--evidence", current_return, denied="already used")
    case.accept_scope("N03", audit, message_ref="user-building-B01", denied="already used by an earlier batch")
    case.accept_scope("N03", audit)
    scope = case.cli("runtime-scope", "final_chain")
    assert [item["node_id"] for item in scope["nodes"]] == ["N01", "N02", "N03"]
    previous_output = Path(scope["outputs"]["R01"]["results/data/region/status.csv"]["path"])
    contents = previous_output.read_bytes()
    previous_output.write_bytes(b"tampered")
    state_before = case.state.read_bytes()
    blocked = case.file("reports/blocked-finish.md", "## 阶段性结果\nFixture\n\n## 结果局限\nSynthetic")
    case.cli("runtime-finish", "--artifact", blocked, denied="fingerprint changed")
    assert case.state.read_bytes() == state_before
    previous_output.write_bytes(contents)
    finish = case.file("reports/finish.md", "# Synthetic\n\n## 阶段性结果\n\nFixture\n\n## 结果局限\n\nSynthetic")
    delivery = case.cli("runtime-finish", "--artifact", finish)
    assert set(delivery["result_manifest"]) == {"R01", "R02", "R03"}


def test_building_audit_preflight_rejects_entry_mislabeled_at_legacy_init(tmp_path):
    case = BatchedScenario(tmp_path)
    script = case.file("scripts/build/main.py", "# already committed\n")
    git(tmp_path, "add", script)
    git(tmp_path, "commit", "--quiet", "-m", "existing main entry")
    case.cli("init", "--build-plan", case.plan, "--evidence", case.approval("B01", "T01"))
    case.build("B01", "T01", audit_denied="declared 新增, expected 既有")


def test_current_build_does_not_change_another_batch_main_entry(tmp_path, monkeypatch):
    scripts = Path(__file__).resolve().parents[1] / 'skills/subagent-driven-development/scripts'
    monkeypatch.syspath_prepend(str(scripts))
    from sdd_layout import verify_building_paths

    scenario = BatchedScenario(tmp_path)
    baseline = git(tmp_path, "rev-parse", "HEAD").stdout.strip()
    main = scenario.file("scripts/build/main.py", "print('first')\n")
    git(tmp_path, "add", main)
    git(tmp_path, "commit", "--quiet", "-m", "first batch")
    first = git(tmp_path, "rev-parse", "HEAD").stdout.strip()
    verify_building_paths(tmp_path, scenario.plan, baseline, first, task_ids={"T01"})

    other = scenario.file("scripts/build/next.py", "print('later')\n")
    git(tmp_path, "add", other)
    git(tmp_path, "commit", "--quiet", "-m", "out of scope")
    out_of_scope = git(tmp_path, "rev-parse", "HEAD").stdout.strip()
    with pytest.raises(ValueError, match="main entry changed outside the current Building batch"):
        verify_building_paths(tmp_path, scenario.plan, baseline, out_of_scope, task_ids={"T01"})


def linked_case(tmp_path):
    case = BatchedScenario(tmp_path)
    linked = tmp_path / ".tmp/worktrees/linked"
    linked.parent.mkdir(parents=True)
    git(tmp_path, "worktree", "add", "--detach", str(linked))
    approval = case.approval("B01", "T01")
    case.file(approval, {**json.loads(approval.read_text(encoding="utf-8")), "worktree_path": str(linked)})
    case.root, case.state = linked, state_path(linked)
    case.cli("init", "--build-plan", case.plan, "--evidence", approval)
    return case


def test_linked_worktree_registers_formal_audits_only_at_functional_unit_root(tmp_path):
    case = linked_case(tmp_path)
    case.build("B01", "T01", reject_worktree_report=True)
    case.authorize_steps("R01")
    case.run_and_review("R01")
    audit = case.audit_scope("N01", reject_worktree_report=True)
    case.accept_scope("N01", audit)
    state = json.loads(case.state.read_text(encoding="utf-8"))
    assert Path(state["evidence"]["building_audit"][0]["path"]) == tmp_path / "audits/building/B01.md"
    assert Path(state["runtime"]["audits"]["N01"]["report"]["path"]) == tmp_path / "audits/runtime/N01.md"
    assert Path(state["runtime"]["audits"]["N01"]["summary"]["path"]).is_relative_to(case.state.parent)


def test_linked_worktree_keeps_registered_legacy_report_paths(tmp_path):
    case = linked_case(tmp_path)
    case.build("B01", "T01", legacy_report=True)
    building = case.root / "audits/building/B01.md"
    state = json.loads(case.state.read_text(encoding="utf-8"))
    assert Path(state["runtime"]["building_audit"]["report"]["path"]) == building
    assert state["runtime"]["building_audit"]["report"]["sha256"] == fingerprint(building)

    case.authorize_steps("R01")
    case.run_and_review("R01")
    audit = case.audit_scope("N01")
    # Reconstruct the already registered report and matching receipt from the old layout.
    formal = Path(audit["report"]["path"])
    legacy = case.root / "audits/runtime/N01.md"
    legacy.parent.mkdir(parents=True, exist_ok=True)
    formal.rename(legacy)
    state = json.loads(case.state.read_text(encoding="utf-8"))
    old_audit = state["runtime"]["audits"]["N01"]
    old_audit["report"]["path"] = str(legacy)
    receipt = Path(old_audit["receipt"]["path"])
    old_receipt = json.loads(receipt.read_text(encoding="utf-8"))
    case.file(receipt, {**old_receipt, "report": str(legacy)})
    old_audit["receipt"].update(sha256=fingerprint(receipt), bytes=receipt.stat().st_size)
    case.file(case.state, state)
    case.accept_scope("N01", audit)
    accepted = json.loads(case.state.read_text(encoding="utf-8"))["runtime"]["audits"]["N01"]
    assert accepted["report"] == old_audit["report"]
    assert accepted["report"]["sha256"] == fingerprint(legacy)


@pytest.mark.parametrize("auto", [False, True], ids=["manual", "auto"])
def test_runtime_environment_repair_reuses_building_review_at_same_head(tmp_path, auto):
    case = BatchedScenario(tmp_path)
    batch = "B01"
    if auto:
        from test_auto_workflow import approve_auto, begin_runtime

        approve_auto(case)
        begin_runtime(case, batch, "T01")
        case.cli("runtime-authorize")
    else:
        case.cli("init", "--build-plan", case.plan, "--evidence", case.approval(batch, "T01"))
        case.build(batch, "T01")
        case.authorize_steps("R01")
    attempt = case.run_and_review("R01", route="Building")
    authority = ({"decision_source": "proposal_authorization"} if auto else
                 {"user_message_ref": "user-environment-return", "decided_at": now()})
    decision = case.attachment("environment-return", {
        "route": "Building", "reason": "SSH environment requires correction",
        "step_run_hash": attempt["step_run_hash"], **authority,
    })
    case.cli("runtime-return", "R01", "--evidence", decision)
    returned = json.loads(case.state.read_text(encoding="utf-8"))
    original = returned["building_history"][-1]
    prior_runtime = returned["runtime_history"][-1]
    before = case.state.read_bytes()
    case.cli("allowed", "reuse_building_review")
    run_id = batch + "-env"
    case.runtime_dir = case.state.parent.relative_to(case.root) / "runtime" / run_id
    case.contract["run_id"] = run_id
    contract_path = case.attachment("contract", case.contract)
    case.cli("reuse-building-review", "--artifact", contract_path, denied="newly audited HEAD")
    assert case.state.read_bytes() == before
    step = case.contract["steps"]["R01"]
    step["environment"] = {"SSH_FIXTURE_MODE": "corrected"}
    step["resources"]["timeout_seconds"] = 16
    case.attachment("contract", case.contract)
    case.cli("reuse-building-review", "--artifact", contract_path, denied="newly audited HEAD")
    assert case.state.read_bytes() == before
    step["resources"]["timeout_seconds"] = 15
    step["environment"] = {"PYTHONPATH": "unbound"}
    case.attachment("contract", case.contract)
    case.cli("reuse-building-review", "--artifact", contract_path, denied="loader environment variable")
    assert case.state.read_bytes() == before
    step["environment"] = {"SSH_FIXTURE_MODE": "corrected"}
    case.attachment("contract", case.contract)

    case.cli("reuse-building-review", "--artifact", contract_path)
    state = json.loads(case.state.read_text(encoding="utf-8"))
    assert state["status"] == "building_audit_pending"
    assert state["tasks"] == original["tasks"]
    assert state["evidence"]["building_audit_pending"] == original["evidence"]["building_audit_pending"]
    assert "building_gate" not in state and "building_audit" not in state["evidence"]
    assert state["building_history"][-1] == original
    assert state["runtime_history"][-1] == prior_runtime
    parent_id = "building-" + batch
    audit_id = parent_id + "-env"
    original_report = Path(prior_runtime["building_audit"]["report"]["path"])
    report = original_report.read_text(encoding="utf-8").replace(parent_id, audit_id)
    report_path = case.file("audits/building/B01-env.md", report)
    before = case.state.read_bytes()
    case.cli("transition", "--to", "building_audit_gate", "--evidence", report_path,
             "--artifact", contract_path, denied="repair_scope")
    assert case.state.read_bytes() == before
    report_path.write_text(report.replace("parent_audit_id: <上一份审计 ID 或 null>",
                                          "parent_audit_id: " + parent_id)
                           + "\n- `repair_scope: runtime_environment`\n", encoding="utf-8")
    case.cli("transition", "--to", "building_audit_gate", "--evidence", report_path, "--artifact", contract_path)
    gate = json.loads(Path(original["building_gate"]["files"][0]["path"]).read_text(encoding="utf-8"))
    gate["audit_binding"] = {"report_sha256": fingerprint(report_path),
                             "contract_sha256": fingerprint(contract_path)}
    new_gate = case.file(case.directory / "environment-gate.json", gate)
    case.cli("gate", "--evidence", new_gate)
    # A revision of the environment repair report still uses the same code review,
    # and points to the immediate preceding audit in the revision chain.
    revision_id = audit_id + "-r2"
    revision_path = case.file("audits/building/B01-env-r2.md",
                              report_path.read_text(encoding="utf-8")
                              .replace("audit_id: " + audit_id, "audit_id: " + revision_id)
                              .replace("parent_audit_id: " + parent_id, "parent_audit_id: " + audit_id))
    case.cli("revise-building-audit", "--evidence", revision_path, "--artifact", contract_path)
    gate["audit_binding"]["report_sha256"] = fingerprint(revision_path)
    new_gate = case.file(case.directory / "environment-gate-r2.json", gate)
    case.cli("gate", "--evidence", new_gate)
    audit_id, report_path = revision_id, revision_path
    case.building.update(audit_id=audit_id, accepted_audit_id=audit_id,
                         report_sha256=fingerprint(report_path), contract_sha256=fingerprint(contract_path),
                         report_presented_at=now(), accepted_at=now(), acceptance_ref="user-env-audit")
    if auto:
        case.cli("runtime-init")
        case.cli("runtime-authorize")
    else:
        case.cli("runtime-init", "--artifact", contract_path, "--evidence", case.attachment("building", case.building))
        case.authorize_steps("R01", message_ref="user-env-runtime")
    case.run_and_review("R01")
    active = json.loads(case.state.read_text(encoding="utf-8"))
    assert active["runtime"]["contract"]["run_id"] == run_id
    assert active["runtime"]["contract"]["code_commit"] == prior_runtime["contract"]["code_commit"]
    assert active["runtime_history"][-1] == prior_runtime
    assert git(case.root, "rev-parse", "HEAD").stdout.strip() == prior_runtime["contract"]["code_commit"]
