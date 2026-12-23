import json
from pathlib import Path

from test_build_batches import BatchedScenario
from test_proposal_paths import replace
from test_unit_git import git


def test_parallel_assignments_are_bound_and_integrate(tmp_path, monkeypatch):
    case = BatchedScenario(tmp_path)
    # The first task has two independently implementable ACs.
    spec = case.tasks["T01"]
    replace(spec, "| T01-AC01 |", "| T01-AC02 | second | independent | pytest | Building | Pending |\n| T01-AC01 |")
    replace(case.plan, "| Count | 无 | T01-AC01 |", "| Count | 无 | T01-AC01、T01-AC02 |")
    git(case.root, "add", "specs")
    git(case.root, "commit", "-m", "parallel task ACs")
    case.cli("init", "--build-plan", case.plan, "--evidence", case.approval("B01", "T01"))
    ready = json.loads(case.cli("building-ready").stdout)
    assert ready["tasks"]["T01"]["actions"] == ["building-dispatch"]
    root = case.state.parent / "building" / "parallel-evidence"

    def receipt(name, data, directory=root):
        return case.file(Path(directory) / (name + ".json"), data)

    def test_log(name, phase, exit_code, directory=root):
        path = case.file(Path(directory) / (name + ".log"), f"pytest {phase} exit {exit_code}")
        from test_runtime_harness import fingerprint
        return {"phase": phase, "exit_code": exit_code, "command": "pytest",
                "log": {"path": str(path), "sha256": fingerprint(path)}}

    assignments = []
    for name, agent, ac, path in (
        ("A1", "agent-1", "T01-AC01", "scripts/build/main.py"),
        ("A2", "agent-2", "T01-AC02", "scripts/build/module.py"),
    ):
        request = receipt(name + "-dispatch", {"assignment_id": name, "agent": agent,
                                               "acs": [ac], "write_paths": [path]})
        result = json.loads(case.cli("building-dispatch", "T01", "--evidence", request).stdout)
        assignments.append(result)
    assert assignments[0]["worktree"] != assignments[1]["worktree"]
    assert assignments[0]["base"] == assignments[1]["base"]
    blocked = receipt("overlap", {"assignment_id": "A3", "agent": "agent-3", "acs": ["T01-AC02"],
                                 "write_paths": ["scripts/build/module.py"]})
    case.cli("building-dispatch", "T01", "--evidence", blocked, denied="write scope")
    case.cli("building-integrate", "T01", denied="review")

    for item in assignments:
        worktree = Path(item["worktree"])
        path = worktree / item["write_paths"][0]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("print(1)\n", encoding="utf-8")
        git(worktree, "add", item["write_paths"][0])
        git(worktree, "commit", "-m", item["assignment_id"])
        head = git(worktree, "rev-parse", "HEAD").stdout.strip()
        payload = {**{key: item[key] for key in ("assignment_id", "agent", "task_id", "spec_sha256",
                                                  "worktree", "base", "acs")},
                   "head": head, "tests": [test_log(item["assignment_id"]+"red", "red", 1, item["evidence_dir"]),
                                             test_log(item["assignment_id"]+"green", "green", 0, item["evidence_dir"])]}
        wrong = receipt(item["assignment_id"] + "-wrong", {**payload, "worktree": str(case.root)}, item["evidence_dir"])
        case.cli("building-collect", item["assignment_id"], "--evidence", wrong, denied="binding")
        wrong_agent = receipt(item["assignment_id"] + "-wrong-agent", {**payload, "agent": "other-agent"}, item["evidence_dir"])
        case.cli("building-collect", item["assignment_id"], "--evidence", wrong_agent, denied="binding")
        good = receipt(item["assignment_id"] + "-valid", payload, item["evidence_dir"])
        case.cli("building-collect", item["assignment_id"], "--evidence", good)
        case.cli("building-assignment-review", item["assignment_id"], "--evidence",
                 receipt(item["assignment_id"] + "-review", {"assignment_id": item["assignment_id"],
                     "task_id": item["task_id"], "spec_sha256": item["spec_sha256"], "head": head,
                     "reviewer": "review-" + item["agent"], "verdict": "PASS", "acs": item["acs"]}, item["evidence_dir"]))
    # A later assignment conflicting with main cannot partially integrate the first branch.
    approved_main = git(case.root, "rev-parse", "HEAD").stdout.strip()
    conflict = case.file("scripts/build/module.py", "print('conflict')\n")
    git(case.root, "add", str(conflict))
    git(case.root, "commit", "-m", "conflicting main edit")
    before = case.state.read_bytes()
    before_head = git(case.root, "rev-parse", "HEAD").stdout.strip()
    case.cli("building-integrate", "T01", denied="unbound main HEAD")
    assert case.state.read_bytes() == before
    assert git(case.root, "rev-parse", "HEAD").stdout.strip() == before_head
    assert not (case.root / "scripts/build/main.py").exists()
    git(case.root, "reset", "--keep", approved_main)
    # Simulate a process interruption after one worktree retirement. The durable intent
    # binds exact merge parents/trees and retry reconciles the already removed checkout.
    import pytest
    from test_unit_git import HARNESS
    monkeypatch.syspath_prepend(str(HARNESS.parent))
    import sdd_build_parallel as parallel
    saved = case.state.read_bytes()
    state = json.loads(saved)
    actual_remove = parallel.unit_git.remove_pristine_assignment_worktree
    def interrupted_remove(*args):
        actual_remove(*args)
        raise RuntimeError("simulated interruption after first retirement")
    with monkeypatch.context() as patch:
        patch.setattr(parallel.unit_git, "remove_pristine_assignment_worktree", interrupted_remove)
        with pytest.raises(RuntimeError, match="simulated interruption"):
            parallel.integrate(state, case.state, "T01")
    assert case.state.read_bytes() == saved
    intent = next((root / "integration-intents").glob("*.json"))
    prepared = json.loads(intent.read_bytes())
    assert git(case.root, "rev-parse", "HEAD").stdout.strip() == prepared["tip"]
    assert not Path(assignments[0]["worktree"]).exists()
    # A tampered intent pointing to an otherwise valid descendant cannot authorize extra changes.
    stray = case.file("scripts/build/stray.py", "print(9)\n")
    git(case.root, "add", str(stray))
    git(case.root, "commit", "-m", "stray commit")
    stray_head = git(case.root, "rev-parse", "HEAD").stdout.strip()
    original_intent = intent.read_bytes()
    intent.write_text(json.dumps({**prepared, "tip": stray_head}), encoding="utf-8")
    case.cli("building-integrate", "T01", denied="integration intent commit parents differ")
    assert case.state.read_bytes() == saved
    intent.write_bytes(original_intent)
    git(case.root, "reset", "--keep", prepared["tip"])
    result = json.loads(case.cli("building-integrate", "T01").stdout)
    for item in assignments:
        assert (case.root / item["write_paths"][0]).is_file()
        assert not Path(item["worktree"]).exists()
    state = json.loads(case.state.read_text(encoding="utf-8"))
    assert state["tasks"]["T01"]["status"] == "task_review_pending"
    case.cli("transition", "--to", "final_review_pending", denied="parallel")
    review = receipt("task-review", {"task_id": "T01", "spec_sha256": result["spec_sha256"], "head": result["head"],
                   "reviewer": "task-reviewer", "verdict": "PASS", "acs": ["T01-AC01", "T01-AC02"],
                   "tests": [test_log("integrated", "integration", 0, root / "tasks" / "T01")]}, root / "tasks" / "T01")
    case.cli("building-task-review", "T01", "--evidence", review)
    state = json.loads(case.state.read_text(encoding="utf-8"))
    assert state["tasks"]["T01"]["status"] == "task_complete"
    assert state["status"] == "task_complete"
    case.cli("transition", "--to", "final_review_pending")
    from test_runtime_harness import fingerprint
    finding = case.file(root / "overall-failed.md", f"Overall Review\nHEAD: {result['head']}\nVerdict: CHANGES_REQUIRED\nTask T01 requires a repair")
    case.cli("building-reopen", "--evidence", receipt("overall-repair",
             {"tasks": ["T01"], "overall_review": {"path": str(finding), "sha256": fingerprint(finding)}}))
    state = json.loads(case.state.read_bytes())
    assert state["tasks"]["T01"]["status"] == "fix_round_pending"
    assert state["tasks"]["T01"]["fix_round"] == 1
    assert state["parallel_building"]["overall_repair"]["review"]["sha256"] == fingerprint(finding)
    old_review = state["tasks"]["T01"]["building_chain"]["review"][0]
    request = receipt("A4-dispatch", {"assignment_id": "A4", "agent": "repair-agent",
                    "acs": ["T01-AC01"], "write_paths": ["scripts/build/main.py"]})
    repair = json.loads(case.cli("building-dispatch", "T01", "--evidence", request).stdout)
    worktree = Path(repair["worktree"])
    (worktree / "scripts/build/main.py").write_text("print(2)\n", encoding="utf-8")
    git(worktree, "add", "scripts/build/main.py")
    git(worktree, "commit", "-m", "overall repair")
    new_head = git(worktree, "rev-parse", "HEAD").stdout.strip()
    payload = {**{key: repair[key] for key in ("assignment_id", "agent", "task_id", "spec_sha256",
                                                "worktree", "base", "acs")},
               "head": new_head, "tests": [test_log("A4red", "red", 1, repair["evidence_dir"]),
                                         test_log("A4green", "green", 0, repair["evidence_dir"])]}
    case.cli("building-collect", "A4", "--evidence", receipt("A4-valid", payload, repair["evidence_dir"]))
    case.cli("building-assignment-review", "A4", "--evidence",
             receipt("A4-review", {"assignment_id": "A4", "task_id": "T01",
                      "spec_sha256": repair["spec_sha256"], "head": new_head,
                      "reviewer": "assignment-repair-reviewer", "verdict": "PASS",
                      "acs": repair["acs"]}, repair["evidence_dir"]))
    result = json.loads(case.cli("building-integrate", "T01").stdout)
    task_evidence = root / "tasks" / "T01"
    review = receipt("repaired-task-review", {"task_id": "T01", "spec_sha256": result["spec_sha256"], "head": result["head"],
                     "reviewer": "task-repair-reviewer", "verdict": "PASS", "acs": ["T01-AC01", "T01-AC02"],
                     "tests": [test_log("repaired-integration", "integration", 0, task_evidence)]}, task_evidence)
    case.cli("building-task-review", "T01", "--evidence", review)
    state = json.loads(case.state.read_bytes())
    current_review = state["tasks"]["T01"]["building_chain"]["review"][0]
    assert current_review["path"] != old_review["path"]
    assert fingerprint(Path(old_review["path"])) == old_review["sha256"]
    assert old_review in state["tasks"]["T01"]["building_chain"]["review"]
    history = state["tasks"]["T01"]["integrated_review_history"]
    assert len(history) == 2 and history[0]["head"] != history[1]["head"]
    assert history[0]["tests"][0]["sha256"] == history[1]["tests"][0]["sha256"]
    case.cli("transition", "--to", "final_review_pending")

    # The repaired integrated commit must pass the actual durable Building gate.
    import sys
    from test_build_batches import TEMPLATES, AUDIT_ROW
    head = result["head"]
    overall = case.file(root / "overall-fixed.md", f"Overall Review\nHEAD: {head}\nVerdict: PASS")
    case.cli("transition", "--to", "building_audit_pending", "--evidence", overall)
    paths = ["results/data/region/status.csv", "results/data/second.csv"]
    contract = {"run_id": "B01-repaired", "code_root": str(case.root), "code_commit": head,
                "build_plan_sha256": fingerprint(case.plan), "task_specs": {"T01": fingerprint(spec)},
                "inputs": {"source": {"path": "input.txt", "sha256": fingerprint(case.source),
                                      "identity": "fixture", "qualification": "fixture"}},
                "nodes": {"N01": {"needs": []}, "N02": {"needs": ["N01"]}}, "steps": {}}
    for index, output in enumerate(paths):
        step_id = f"R{index+1:02d}"
        source = "{input:source}" if index == 0 else "{upstream:R01:" + paths[0] + "}"
        contract["steps"][step_id] = {"node": f"N{index+1:02d}", "task_id": "T01",
            "acs": ["T01-AC01", "T01-AC02"], "needs": ["R01"] if index else [],
            "inputs": [] if index else ["source"], "outputs": [output],
            "executable_sha256": fingerprint(Path(sys.executable)), "resources": {"timeout_seconds": 15},
            "command": [sys.executable, "scripts/build/main.py", source, "{output:"+output+"}"]}
    contract_path = case.file(case.state.parent / "runtime/B01-repaired/evidence/contract.json", contract)
    report = (TEMPLATES / "building-audit-report.md").read_text(encoding="utf-8")
    report = report.replace("<当前审计 ID>", "building-B01-repaired").replace(
        "assessment: PASS | PASS_WITH_NOTES | CHANGES_REQUIRED | BLOCKED", "assessment: PASS")
    report = report.replace(chr(96) + "limitations: []" + chr(96) + "（填写用户需接受的限制，使用 JSON 字符串数组）",
                            chr(96) + "limitations: []" + chr(96))
    report = report.replace("| | | | | |\n\n## 审计门禁记录", AUDIT_ROW + "\n" +
                            AUDIT_ROW.replace("T01-AC01", "T01-AC02").replace("Outputs a count", "independent") + "\n\n## 审计门禁记录")
    report_path = case.file("audits/building/B01-repaired.md", report)
    case.cli("transition", "--to", "building_audit_gate", "--evidence", report_path, "--artifact", contract_path)
    gate = case.file(root / "gate.json", {
        "ledger": str(case.file(root / "progress.md", f"Task T01: fix round 1/5\nTask T01: complete (commits {result['base']}..{head}, review clean) · {fingerprint(spec)}")),
        "tasks": {"T01": {"brief": str(case.file(root / "brief.md", spec.read_text(encoding="utf-8")))}},
        "audit_binding": {"report_sha256": fingerprint(report_path), "contract_sha256": fingerprint(contract_path)}})
    old_log = Path(history[0]["tests"][0]["path"])
    old_bytes = old_log.read_bytes()
    bound_state = case.state.read_bytes()
    old_log.write_bytes(old_bytes + b"tampered")
    case.cli("gate", "--evidence", gate, denied="fingerprint changed")
    assert case.state.read_bytes() == bound_state
    old_log.write_bytes(old_bytes)
    case.cli("gate", "--evidence", gate)
    final_state = json.loads(case.state.read_bytes())
    assert final_state["building_gate"]["code_commit"] == head
    assert old_review in final_state["building_gate"]["files"]


def test_failed_assignment_does_not_block_independent_task_and_can_repair(tmp_path):
    from test_runtime_harness import fingerprint
    case = BatchedScenario(tmp_path)
    replace(case.plan, "| Count | T01 | T02-AC01 |", "| Count | 无 | T02-AC01 |")
    replace(case.plan, "| N03 | Count | B02 | N01、N02 已验收 | R03 | N02 | Outputs |",
            "| N03 | Count | B01 | 无 | R03 | N02 | Outputs |")
    replace(case.tasks["T02"], "approval_status: pending", "approval_status: approved")
    git(case.root, "add", "specs")
    git(case.root, "commit", "-m", "independent tasks")
    case.cli("init", "--build-plan", case.plan, "--evidence", case.approval("B01", "T01", "T02"))
    root = case.state.parent / "building" / "parallel-evidence"

    def dispatch(task, identifier, filename, repair_of=None):
        request = {"assignment_id": identifier, "agent": "agent-"+identifier, "acs": [task+"-AC01"],
                   "write_paths": ["scripts/build/"+filename]}
        if repair_of:
            request["repair_of"] = repair_of
        path = case.file(root / (identifier + "-dispatch.json"), request)
        return json.loads(case.cli("building-dispatch", task, "--evidence", path).stdout)

    first = dispatch("T01", "A1", "main.py")
    other = dispatch("T02", "A2", "next.py")
    assert first["base"] == other["base"]

    def collect(item, code, verdict):
        worktree = Path(item["worktree"])
        filename = item["write_paths"][0]
        file = worktree / filename
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(code, encoding="utf-8")
        git(worktree, "add", filename)
        git(worktree, "commit", "-m", item["assignment_id"])
        head = git(worktree, "rev-parse", "HEAD").stdout.strip()
        folder = Path(item["evidence_dir"])
        tests = []
        for phase, exit_code in (("red", 1), ("green", 0)):
            log = case.file(folder / (phase+".log"), phase)
            tests.append({"phase": phase, "exit_code": exit_code, "command": "pytest",
                          "log": {"path": str(log), "sha256": fingerprint(log)}})
        payload = {key: item[key] for key in ("assignment_id", "agent", "task_id", "spec_sha256",
                                               "worktree", "base", "acs")}
        case.cli("building-collect", item["assignment_id"], "--evidence",
                 case.file(folder / "implementation.json", {**payload, "head": head, "tests": tests}))
        case.cli("building-assignment-review", item["assignment_id"], "--evidence",
                 case.file(folder / "review.json", {**{key: item[key] for key in ("assignment_id", "task_id",
                     "spec_sha256", "acs")}, "head": head, "reviewer": "reviewer", "verdict": verdict}))
        return head

    failed_head = collect(first, "print(1)\n", "CHANGES_REQUIRED")
    ready = json.loads(case.cli("building-ready").stdout)["tasks"]
    assert "building-collect" in ready["T02"]["actions"]
    assert "building-dispatch" in ready["T01"]["actions"]
    repair = dispatch("T01", "A3", "main.py", repair_of="A1")
    assert repair["base"] == failed_head
    repaired_head = collect(repair, "print(2)\n", "PASS")
    # The independent task can complete its implementation before the first is integrated.
    other_head = collect(other, "print(3)\n", "PASS")
    integrated = json.loads(case.cli("building-integrate", "T01").stdout)
    assert git(case.root, "merge-base", "--is-ancestor", repaired_head, integrated["head"]).returncode == 0
    assert not Path(first["worktree"]).exists() and not Path(repair["worktree"]).exists()
    integrated_other = json.loads(case.cli("building-integrate", "T02").stdout)
    assert git(case.root, "merge-base", "--is-ancestor", other_head, integrated_other["head"]).returncode == 0
    state = json.loads(case.state.read_text(encoding="utf-8"))
    assert state["tasks"]["T01"]["fix_round"] == 1
    assert state["tasks"]["T02"]["fix_round"] == 0

def test_stopped_dirty_assignment_is_preserved_and_replaced(tmp_path, monkeypatch):
    from test_runtime_harness import fingerprint
    case = BatchedScenario(tmp_path)
    case.cli("init", "--build-plan", case.plan, "--evidence", case.approval("B01", "T01"))
    root = case.state.parent / "building" / "parallel-evidence"
    def dispatch(identifier, prior=None):
        req = {"assignment_id": identifier, "agent": "agent-"+identifier,
               "acs": ["T01-AC01"], "write_paths": ["scripts/build/main.py"]}
        if prior:
            req["repair_of"] = prior
        return json.loads(case.cli("building-dispatch", "T01", "--evidence",
                                   case.file(root / (identifier+"-dispatch.json"), req)).stdout)
    first = dispatch("failed")
    worktree = Path(first["worktree"])
    dirty = worktree / "scripts/build/main.py"
    dirty.parent.mkdir(parents=True, exist_ok=True)
    dirty.write_text("unfinished work\n", encoding="utf-8")
    data = {key: first[key] for key in ("assignment_id", "agent", "task_id", "spec_sha256", "worktree", "base")}
    data.update(confirmed_inactive=True, reason="Implementer stopped without a commit")
    evidence = case.file(Path(first["evidence_dir"]) / "abandon.json", data)
    git(worktree, "checkout", "-b", "escaped-branch")
    case.cli("building-abandon", first["assignment_id"], "--evidence", evidence, denied="branch binding mismatch")
    git(worktree, "checkout", first["branch"].removeprefix("refs/heads/"))
    invalid = case.file(Path(first["evidence_dir"]) / "not-stopped.json", {**data, "confirmed_inactive": False})
    case.cli("building-abandon", first["assignment_id"], "--evidence", invalid, denied="confirmed inactive")
    # Simulate a crash after the directory moves, before the assignment record is saved.
    import pytest
    from test_unit_git import HARNESS
    monkeypatch.syspath_prepend(str(HARNESS.parent))
    import sdd_build_parallel as parallel
    saved = case.state.read_bytes()
    actual_move = parallel.unit_git.move_abandoned_assignment
    def interrupted_move(*args):
        actual_move(*args)
        raise RuntimeError("simulated interruption after move")
    with monkeypatch.context() as patch:
        patch.setattr(parallel.unit_git, "move_abandoned_assignment", interrupted_move)
        with pytest.raises(RuntimeError, match="simulated interruption"):
            parallel.abandon(json.loads(saved), case.state, first["assignment_id"], str(evidence))
    assert case.state.read_bytes() == saved
    assert not worktree.exists()
    alternative = case.file(Path(first["evidence_dir"]) / "other-abandon.json", {**data, "reason":"different receipt"})
    case.cli("building-abandon", first["assignment_id"], "--evidence", alternative, denied="bound abandonment intent")
    abandoned = json.loads(case.cli("building-abandon", first["assignment_id"], "--evidence", evidence).stdout)
    assert not worktree.exists()
    preserved = Path(abandoned["abandoned_worktree"]) / "scripts/build/main.py"
    assert preserved.read_text(encoding="utf-8") == "unfinished work\n"
    replacement = dispatch("replacement", prior=first["assignment_id"])
    assert replacement["base"] == first["base"] and replacement["repair_of"] == "failed"
    state = json.loads(case.state.read_bytes())
    assert state["tasks"]["T01"]["fix_round"] == 1

def test_schema2_rejects_serial_transition_before_any_dispatch(tmp_path):
    from test_proposal_flowchart import generate
    case = BatchedScenario(tmp_path)
    replace(case.plan, "- path_schema: 1", "- path_schema: 2")
    replace(case.plan, "decision: approved", "decision: pending")
    assert generate(case.plan).returncode == 0
    replace(case.plan, "decision: pending", "decision: approved")
    git(case.root, "add", "specs")
    git(case.root, "commit", "-m", "schema2 graph")
    case.cli("init", "--build-plan", case.plan, "--evidence", case.approval("B01", "T01"))
    before = case.state.read_bytes()
    fake = case.file(case.state.parent / "fake.md", "Task T01\nStatus: DONE\nCommit: deadbeef\nTDD Evidence")
    case.cli("transition", "--to", "task_review_pending", "--evidence", fake, denied="parallel Building")
    case.cli("register-task", "T01", "--action", "resume_or_redispatch_implementer",
             "--evidence", case.tasks["T01"], denied="parallel Building")
    assert case.state.read_bytes() == before
