"""End-to-end schema-2 smoke: genuine Git/TDD work and overlapping Runtime jobs."""
import json
import os
from pathlib import Path
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

from test_build_batches import BatchedScenario, TEMPLATES, now
from test_proposal_paths import HARNESS, ENTRY, proposal_review, replace
from test_runtime_harness import fingerprint
from test_runtime_parallel import launch, result, wait_marker
from test_unit_git import git


def state(case):
    return json.loads(case.state.read_text(encoding="utf-8"))


def run_tests(root, tests, log, phase, expected):
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *tests]
    proc = subprocess.run(command, cwd=root, capture_output=True, encoding="utf-8",
                          env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"})
    assert proc.returncode == expected, proc.stdout + proc.stderr
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(proc.stdout + proc.stderr, encoding="utf-8")
    return {"phase": phase, "exit_code": proc.returncode, "command": " ".join(command),
            "log": {"path": str(log), "sha256": fingerprint(log)}}


def test_schema_two_auto_parallel_end_to_end(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(HARNESS.parent))
    case = BatchedScenario(tmp_path)
    replace(case.plan, "- path_schema: 1", "- path_schema: 2")
    replace(case.plan, "decision: approved", "decision: pending\n- execution_mode: auto")
    replace(case.tasks["T01"], "| T01-AC01 |", "| T01-AC02 | Helper | Helper transforms input | pytest | Building | Pending |\n| T01-AC01 |")
    replace(case.plan, "| Count | 无 | T01-AC01 |", "| Count | 无 | T01-AC01、T01-AC02 |")
    replace(case.plan, "| Count | T01 | T02-AC01 |", "| Count | 无 | T02-AC01 |")
    replace(case.plan, "| R03 | T02 | R02、N02 |", "| R03 | T02 | 无 |")
    replace(case.plan, "| N03 | Count | B02 | N01、N02 已验收 | R03 | N02 |", "| N03 | Count | B01 | 无 | R03 | 无 |")
    # An independent Runtime unit does not need R01's accepted result.
    chart = subprocess.run([sys.executable, str(HARNESS), "proposal-flowchart", str(case.plan)],
                           capture_output=True, encoding="utf-8")
    assert chart.returncode == 0, chart.stderr
    assert "## 执行流程图" in case.plan.read_text(encoding="utf-8")
    query = proposal_review(case.plan, "B01")
    assert query.returncode == 0, query.stderr
    review = case.file(".tmp/proposal-pass.json", {
        "review_key": json.loads(query.stdout)["review_key"], "reviewer": "independent-proposal",
        "verdict": "PASS", "blockers": [], "questions": []})
    assert proposal_review(case.plan, "B01", "--evidence", review).returncode == 0
    replace(case.plan, "decision: pending", "decision: approved")
    replace(case.tasks["T02"], "approval_status: pending", "approval_status: approved")
    git(case.root, "add", "specs")
    git(case.root, "commit", "-m", "approved parallel proposal")
    approval = case.approval("B01", "T01", "T02", message_ref="one-user-auto-approval")
    case.file(approval, {**json.loads(approval.read_text(encoding="utf-8")), "execution_mode": "auto"})
    case.cli("init", "--build-plan", case.plan, "--evidence", approval, spec_review_fixture=False)
    initial = state(case)
    manifest = json.loads((case.state.parent / "analysis-state.json").read_text(encoding="utf-8"))
    building_manifest = json.loads((case.state.parent / "building/manifest.json").read_text(encoding="utf-8"))
    assert "building-dispatch" in initial["next_allowed_actions"]
    assert manifest["next_allowed_actions"] == initial["next_allowed_actions"]
    assert building_manifest["parallel_actions"]["tasks"]["T01"]["actions"] == ["building-dispatch"]
    ready = json.loads(case.cli("building-ready").stdout)["tasks"]
    assert all("building-dispatch" in ready[task]["actions"] for task in ("T01", "T02"))

    evidence = case.state.parent / "building" / "parallel-evidence"
    program = """import os
import pathlib
import sys
import time

def transform(value):
    return value + '!'

if __name__ == '__main__':
    source, target = map(pathlib.Path, sys.argv[1:])
    if os.environ.get('SDD_SMOKE_MARKER'):
        pathlib.Path(os.environ['SDD_SMOKE_MARKER']).touch()
        deadline = time.monotonic() + 25
        while not pathlib.Path(os.environ['SDD_SMOKE_RELEASE']).exists():
            if time.monotonic() > deadline:
                raise RuntimeError('independent Runtime steps did not overlap')
            time.sleep(0.03)
    target.write_text(transform(source.read_text()))
"""
    assignments = []
    for name, task, ac, script in (
        ("A1", "T01", "T01-AC01", "main.py"),
        ("A2", "T01", "T01-AC02", "helper.py"),
        ("A3", "T02", "T02-AC01", "next.py"),
    ):
        request = case.file(evidence / (name + "-dispatch.json"), {
            "assignment_id": name, "agent": "dispatch-" + name, "acs": [ac],
            "write_paths": ["scripts/build/" + script, "scripts/pytest/test_" + name + ".py"]})
        item = json.loads(case.cli("building-dispatch", task, "--evidence", request).stdout)
        bind = case.file(Path(item["evidence_dir"]) / "bind.json", {
            "assignment_id": name, "dispatch_agent": "dispatch-" + name, "agent": "actual-" + name})
        item = json.loads(case.cli("building-bind-agent", name, "--evidence", bind).stdout)
        assignments.append((item, script))
    assert len({item["worktree"] for item, _ in assignments}) == 3

    # Execute real RED/GREEN pytest in independent worktrees, then commit.
    def implement(assignment):
        item, script = assignment
        tree = Path(item["worktree"])
        ev = Path(item["evidence_dir"])
        test = tree / "scripts/pytest" / ("test_" + item["assignment_id"] + ".py")
        test.parent.mkdir(parents=True, exist_ok=True)
        test.write_text("import runpy\nfrom pathlib import Path\n"
                        "def test_transform():\n"
                        f"    module = runpy.run_path(str(Path(__file__).parents[1] / 'build' / {script!r}))\n"
                        "    assert module['transform']('sample') == 'sample!'\n", encoding="utf-8")
        rel = test.relative_to(tree).as_posix()
        red = run_tests(tree, [rel], ev / "red.log", "red", 1)
        source = tree / "scripts/build" / script
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text(program, encoding="utf-8")
        green = run_tests(tree, [rel], ev / "green.log", "green", 0)
        git(tree, "add", source, test)
        git(tree, "commit", "-m", "implement " + item["assignment_id"])
        return git(tree, "rev-parse", "HEAD").stdout.strip(), [red, green]

    with ThreadPoolExecutor(max_workers=3) as executor:
        implemented = list(executor.map(implement, assignments))
    for (item, _), (head, tests) in zip(assignments, implemented):
        fields = {key: item[key] for key in ("assignment_id", "agent", "task_id", "spec_sha256", "worktree", "base", "acs")}
        ev = Path(item["evidence_dir"])
        collected = case.file(ev / "collect.json", {**fields, "head": head, "tests": tests})
        case.cli("building-collect", item["assignment_id"], "--evidence", collected)
        result_review = case.file(ev / "review.json", {
            **{key: item[key] for key in ("assignment_id", "task_id", "spec_sha256", "acs")},
            "head": head, "reviewer": "independent-" + item["assignment_id"], "verdict": "PASS"})
        case.cli("building-assignment-review", item["assignment_id"], "--evidence", result_review)
    for task, names, acs in (("T01", ["A1", "A2"], ["T01-AC01", "T01-AC02"]), ("T02", ["A3"], ["T02-AC01"])):
        integrated = json.loads(case.cli("building-integrate", task).stdout)
        ev = evidence / "tasks" / task
        tests = run_tests(case.root, ["scripts/pytest/test_" + name + ".py" for name in names],
                          ev / "integration.log", "integration", 0)
        receipt = case.file(ev / "task-review.json", {"task_id": task, "spec_sha256": integrated["spec_sha256"],
            "head": integrated["head"], "reviewer": "integrated-reviewer-" + task,
            "verdict": "PASS", "acs": acs, "tests": [tests]})
        case.cli("building-task-review", task, "--evidence", receipt)
    assert state(case)["status"] == "task_complete"
    head = git(case.root, "rev-parse", "HEAD").stdout.strip()
    run_tests(case.root, ["scripts/pytest"], evidence / "overall-tests.log", "integration", 0)
    case.cli("transition", "--to", "final_review_pending")
    overall = case.file(evidence / "overall.md", f"Overall Review\nHEAD: {head}\nVerdict: PASS\n")
    case.cli("transition", "--to", "building_audit_pending", "--evidence", overall)

    case.runtime_dir = case.state.parent.relative_to(case.root) / "runtime" / "parallel-smoke"
    case.contract = {
        "run_id": "parallel-smoke", "code_root": str(case.root), "code_commit": head,
        "build_plan_sha256": fingerprint(case.plan), "task_specs": {key: fingerprint(path) for key, path in case.tasks.items()},
        "max_parallel_steps": 2,
        "inputs": {"source": {"path": "input.txt", "sha256": fingerprint(case.source),
                               "identity": "synthetic", "qualification": "fixture"}},
        "nodes": {"N01": {"needs": []}, "N02": {"needs": ["N01"]}, "N03": {"needs": []}}, "steps": {}}
    outputs = ["results/data/region/status.csv", "results/data/second.csv", "results/data/third.csv"]
    release = case.root / ".tmp" / "smoke-release"
    for i in range(1, 4):
        name = f"R{i:02d}"
        task = "T02" if i == 3 else "T01"
        step = {"node": f"N{i:02d}", "task_id": task, "acs": [task + "-AC01"],
                "needs": ["R01"] if i == 2 else [], "inputs": [] if i == 2 else ["source"],
                "outputs": [outputs[i-1]], "executable_sha256": fingerprint(Path(sys.executable)),
                "resources": {"timeout_seconds": 40},
                "command": [sys.executable, "scripts/build/next.py" if i == 3 else "scripts/build/main.py",
                            "{upstream:R01:" + outputs[0] + "}" if i == 2 else "{input:source}",
                            "{output:" + outputs[i-1] + "}"]}
        if i != 2:
            step["environment"] = {"SDD_SMOKE_MARKER": str(case.root / ".tmp" / ("active-" + name)),
                                   "SDD_SMOKE_RELEASE": str(release)}
        case.contract["steps"][name] = step
    contract_path = case.attachment("contract", case.contract)
    from sdd_layout import task_expectations
    expected = task_expectations(case.plan)
    rows = [f"| {key} | {task['purpose']} | {ac} | {criterion} | PASS. Synthetic TDD evidence. |"
            for key, task in expected.items() for ac, criterion in task["ac"].items()]
    report = (TEMPLATES / "building-audit-report.md").read_text(encoding="utf-8")
    report = report.replace("<当前审计 ID>", "parallel-building").replace(
        "assessment: PASS | PASS_WITH_NOTES | CHANGES_REQUIRED | BLOCKED", "assessment: PASS").replace(
        "\x60limitations: []\x60（填写用户需接受的限制，使用 JSON 字符串数组）", "\x60limitations: []\x60").replace(
        "| | | | | |\n\n## 审计门禁记录", "\n".join(rows) + "\n\n## 审计门禁记录")
    report_path = case.file("audits/building/parallel.md", report)
    before = case.state.read_bytes()
    case.file(contract_path, {key: value for key, value in case.contract.items() if key != "max_parallel_steps"})
    case.cli("transition", "--to", "building_audit_gate", "--evidence", report_path,
             "--artifact", contract_path, denied="path_schema: 2 requires explicit max_parallel_steps")
    assert case.state.read_bytes() == before
    case.file(contract_path, case.contract)
    case.cli("transition", "--to", "building_audit_gate", "--evidence", report_path, "--artifact", contract_path)
    tasks = state(case)["tasks"]
    ledger = case.file(evidence / "progress.md", "\n".join(
        f"Task {key}: complete (commits {task['parallel_base']}..{task['parallel_head']}, review clean) · {task['task_spec_sha256']}"
        for key, task in tasks.items()))
    briefs = {}
    for task, path in case.tasks.items():
        brief = evidence / (task + "-brief.md")
        brief.write_bytes(path.read_bytes())
        briefs[task] = {"brief": str(brief)}
    gate = case.file(evidence / "gate.json", {"ledger": str(ledger), "tasks": briefs,
        "audit_binding": {"report_sha256": fingerprint(report_path), "contract_sha256": fingerprint(contract_path)}})
    case.cli("gate", "--evidence", gate)
    case.cli("runtime-init")
    case.cli("runtime-authorize")
    a = launch(case, "R01")
    b = None
    try:
        wait_marker(case.root / ".tmp/active-R01", a)
        b = launch(case, "R03")
        wait_marker(case.root / ".tmp/active-R03", b)
        assert set(case.cli("runtime-status")["parallel_actions"]["active_steps"]) == {"R01", "R03"}
        release.touch()
        facts = [result(a), result(b)]
    finally:
        release.touch()
        for proc in (a, b):
            if proc and proc.poll() is None:
                proc.communicate(timeout=45)
    for fact in facts:
        assert fact["exit_code"] == 0
        name = fact["step_id"]
        ac = case.contract["steps"][name]["acs"][0]
        fields = {"step_run_hash": fact["step_run_hash"], "verdict": "PASS", "return_stage": "none",
                  "ac_statuses": json.dumps({ac: "PASS"})}
        review_path = case.file(case.runtime_dir / "reviews" / (name + ".md"),
            "# Runtime Task Review\n" + "\n".join(f"- \x60{k}: {v}\x60" for k, v in fields.items()))
        receipt = case.attachment("review-" + name, {"step_run_hash": fact["step_run_hash"], "reviewer": "independent-" + name,
            "verdict": "PASS", "acs": {ac: "PASS"}, "route": None, "report": str(review_path)})
        case.cli("runtime-review", name, "--evidence", receipt)
    for node in ("N01", "N03"):
        case.audit_scope(node)
        case.cli("runtime-accept", node)
    case.run_and_review("R02")
    case.audit_scope("N02")
    case.cli("runtime-accept", "N02")
    finish = case.file("reports/parallel-finish.md", "## 阶段性结果\nSynthetic outputs accepted.\n## 结果局限\nSynthetic inputs only.\n")
    delivered = case.cli("runtime-finish", "--artifact", finish)
    assert set(delivered["result_manifest"]) == {"R01", "R02", "R03"}
    assert state(case)["status"] == "runtime_finished"
