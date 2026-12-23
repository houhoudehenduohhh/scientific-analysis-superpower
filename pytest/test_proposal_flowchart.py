"""Verify generated, version-bound Proposal flowcharts."""

import json
import os
import subprocess
import sys

from test_build_batches import BatchedScenario
from test_proposal_paths import HARNESS, SCRIPTS, proposal_review, replace, verify, write_proposal


def generate(plan):
    return subprocess.run(
        [sys.executable, str(HARNESS), "proposal-flowchart", str(plan)],
        capture_output=True, text=True, encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )


def new_schema(plan):
    replace(plan, "- path_schema: 1", "- path_schema: 2")


def test_schema_two_requires_exact_generated_chart_before_review(tmp_path):
    plan, task = write_proposal(tmp_path, batched=True)
    new_schema(plan)
    missing = verify(plan)
    assert missing.returncode and "执行流程图" in missing.stderr
    assert proposal_review(plan, "B01").returncode

    generated = generate(plan)
    assert generated.returncode == 0, generated.stderr
    result = json.loads(generated.stdout)
    assert result["build_plan"] == str(plan.resolve())
    before = plan.read_bytes()
    assert "## 执行流程图" in before.decode("utf-8")
    assert "flowchart TD" in before.decode("utf-8")
    assert verify(plan, task).returncode == 0
    reviewed = proposal_review(plan, "B01")
    assert reviewed.returncode == 0, reviewed.stderr
    assert json.loads(reviewed.stdout)["next_action"] == "dispatch_proposal_reviewer"

    assert generate(plan).returncode == 0
    assert plan.read_bytes() == before
    replace(plan, "flowchart TD", "flowchart LR")
    assert verify(plan).returncode
    assert proposal_review(plan, "B01").returncode
    assert generate(plan).returncode == 0
    assert plan.read_bytes() == before

    replace(plan, "decision: pending", "decision: approved")
    approved = plan.read_bytes()
    denied = generate(plan)
    assert denied.returncode and "pending" in denied.stderr
    assert plan.read_bytes() == approved


def test_legacy_schema_still_verifies_without_diagram(tmp_path):
    plan, _ = write_proposal(tmp_path)
    assert "## 执行流程图" not in plan.read_text(encoding="utf-8")
    assert verify(plan).returncode == 0


def test_graph_exposes_independent_branches_artifact_and_batch_acceptance(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    import sdd_layout

    case = BatchedScenario(tmp_path)
    plan = case.plan
    new_schema(plan)
    replace(plan, "decision: approved", "decision: pending")
    replace(plan, "| R02 | T01 | R01、N01 |", "| R02 | T01 | 无 |")
    replace(plan, "| N02 | Count | B01 | 无 | R02 | N01 |", "| N02 | Count | B01 | 无 | R02 | 无 |")
    replace(plan, "| Count | T01 | T02-AC01 |", "| Count | O04 | T02-AC01 |")
    generated = generate(plan)
    assert generated.returncode == 0, generated.stderr
    graph = sdd_layout.execution_graph(plan.read_text(encoding="utf-8"))
    assert graph["R01"]["needs"] == ["building:B01"]
    assert graph["R02"]["needs"] == ["building:B01"]
    assert graph["O04"]["stage"] == "Runtime"
    assert set(graph["O04"]["needs"]) == {"N01", "N02"}
    assert set(graph["T02"]["needs"]) == {"O04", "N01", "N02"}
    assert graph["R03"]["needs"] == ["N02", "R02", "building:B02"]
    assert verify(plan).returncode == 0

    # Moving the consumer into the producer's own Building batch makes the
    # data dependency impossible: the output is available only after Runtime.
    replace(plan, "| N03 | Count | B02 | N01、N02 已验收 |", "| N03 | Count | B01 | 无 |")
    before = plan.read_bytes()
    denied = generate(plan)
    assert denied.returncode and "cycle" in denied.stderr
    assert plan.read_bytes() == before


def test_chart_generation_refuses_active_bound_plan(tmp_path):
    case = BatchedScenario(tmp_path)
    new_schema(case.plan)
    replace(case.plan, "decision: approved", "decision: pending")
    result = generate(case.plan)
    assert result.returncode == 0, result.stderr
    replace(case.plan, "decision: pending", "decision: approved")
    case.cli("init", "--build-plan", case.plan, "--evidence", case.approval("B01", "T01"))
    replace(case.plan, "decision: approved", "decision: pending")
    before = case.plan.read_bytes()
    denied = generate(case.plan)
    assert denied.returncode and "bound" in denied.stderr
    assert case.plan.read_bytes() == before


def test_build_only_producer_included_in_consumer_batch(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    import sdd_layout

    case = BatchedScenario(tmp_path)
    new_schema(case.plan)
    replace(case.plan, "decision: approved", "decision: pending")
    # T01 produces a Building artifact but owns no Runtime step.
    replace(case.plan, "| R01 | T01 |", "| R01 | T02 |")
    replace(case.plan, "| R02 | T01 |", "| R02 | T02 |")
    third = case.file("specs/tasks/task-03/task-03.md", case.tasks["T02"].read_text(encoding="utf-8")
                      .replace("T02", "T03").replace("next.py", "third.py"))
    replace(case.plan, "| T02 | scripts/build/next.py | 新增 |",
            "| T02 | scripts/build/next.py | 新增 |\n| T03 | scripts/build/third.py | 新增 |")
    replace(case.plan, "| Count | T01 | T02-AC01 |",
            "| Count | O04 | T02-AC01 |\n| T03 | [Task MD](tasks/task-03/task-03.md) | Count | 无 | T03-AC01 |")
    replace(case.plan, "| R03 | T02 |", "| R03 | T03 |")
    assert third.exists()
    replace(case.plan, "| O04 | First review | results/data/second.csv | Data | Runtime |",
            "| O04 | First review | results/data/second.csv | Data | Building |")
    graph = sdd_layout.execution_graph(case.plan.read_text(encoding="utf-8"))
    assert graph["O04"]["needs"] == ["T01"]
    assert graph["T02"]["needs"] == ["O04"]
    assert graph["T01"]["batch"] == graph["T02"]["batch"] == "B01"


def test_unknown_bound_ledger_is_not_overwritten(tmp_path):
    case = BatchedScenario(tmp_path)
    new_schema(case.plan)
    replace(case.plan, "decision: approved", "decision: pending")
    case.file(case.state, {})
    before = case.plan.read_bytes()
    denied = generate(case.plan)
    assert denied.returncode and "bound" in denied.stderr
    assert case.plan.read_bytes() == before


def test_fresh_schema_one_cannot_review_or_initialize_without_chart(tmp_path):
    from test_proposal_paths import legacy_review_target
    from test_unit_git import cli

    case = BatchedScenario(tmp_path)
    replace(case.plan, "decision: approved", "decision: pending")
    denied = proposal_review(case.plan, "B01")
    assert denied.returncode and "path_schema: 2" in denied.stderr
    _, key, path = legacy_review_target(case.plan, "B01")
    evidence = case.file(".tmp/unregistered-review.json", {
        "review_key": key, "reviewer": "independent-reviewer",
        "verdict": "PASS", "blockers": [], "questions": [],
    })
    denied = proposal_review(case.plan, "B01", "--evidence", evidence)
    assert denied.returncode and "path_schema: 2" in denied.stderr
    assert not path.exists()

    replace(case.plan, "decision: pending", "decision: approved")
    approval = case.approval("B01", "T01")
    denied = cli("prepare-git", case.plan, "--evidence", approval, spec_review_fixture=False)
    assert denied.returncode and "passing Proposal review" in denied.stderr
    case.cli("init", "--build-plan", case.plan, "--evidence", approval,
             denied="passing Proposal review", spec_review_fixture=False)
    assert not case.state.exists()


def test_historical_schema_one_review_and_initialization_are_recoverable(tmp_path):
    from test_proposal_paths import seed_legacy_review

    case = BatchedScenario(tmp_path)
    key = seed_legacy_review(case.plan, "B01")
    result = proposal_review(case.plan, "B01")
    assert result.returncode == 0, result.stderr
    response = json.loads(result.stdout)
    assert response["review_key"] == key
    assert response["next_action"] == "present_spec_gate"
    replacement = case.file(".tmp/new-review.json", {
        **response["review"], "reviewer": "other-reviewer",
    })
    denied = proposal_review(case.plan, "B01", "--evidence", replacement)
    assert denied.returncode and "historical" in denied.stderr
    same = case.file(".tmp/existing-review.json", response["review"])
    assert proposal_review(case.plan, "B01", "--evidence", same).returncode == 0
    case.cli("init", "--build-plan", case.plan, "--evidence", case.approval("B01", "T01"),
             spec_review_fixture=False)
    case.cli("status")

    replace(case.plan, "## 源数据、算法与输出", "## 源数据、算法与输出\nChanged methodology.")
    denied = proposal_review(case.plan, "B01")
    assert denied.returncode and "path_schema: 2" in denied.stderr

def test_schema_two_rebind_projects_parallel_actions_to_manifests(tmp_path):
    from test_build_batches import now
    from test_runtime_harness import fingerprint
    from test_unit_git import git

    case = BatchedScenario(tmp_path)
    def approve(revision):
        replace(case.plan, "decision: approved", "decision: pending")
        generated = generate(case.plan)
        assert generated.returncode == 0, generated.stderr
        query = proposal_review(case.plan, "B01")
        assert query.returncode == 0, query.stderr
        review = case.file(f".tmp/review-{revision}.json", {
            "review_key": json.loads(query.stdout)["review_key"], "reviewer": "independent",
            "verdict": "PASS", "blockers": [], "questions": []})
        registered = proposal_review(case.plan, "B01", "--evidence", review)
        assert registered.returncode == 0, registered.stderr
        replace(case.plan, "decision: pending", "decision: approved")
        git(case.root, "add", "specs")
        git(case.root, "commit", "-m", revision)
        return case.file(f".tmp/{revision}-approval.json", {
            "batch_id": "B01", "build_plan_sha256": fingerprint(case.plan),
            "task_specs": {"T01": fingerprint(case.tasks["T01"])},
            "approved_at": now(), "user_message_ref": revision})

    new_schema(case.plan)
    case.cli("init", "--build-plan", case.plan, "--evidence", approve("initial"), spec_review_fixture=False)
    original = json.loads(case.state.read_bytes())
    decision = case.file(case.state.parent / "return.json", {
        "route": "Proposal", "build_plan_sha256": fingerprint(case.plan),
        "report_sha256": None, "reason": "Revised purpose",
        "user_message_ref": "return", "decided_at": now()})
    case.cli("building-return", "--evidence", decision)
    with case.tasks["T01"].open("a", encoding="utf-8") as stream:
        stream.write("\nRevised task scope.\n")
    case.cli("proposal-rebind", "--build-plan", case.plan, "--evidence", approve("revised"), spec_review_fixture=False)
    state = json.loads(case.state.read_bytes())
    main = json.loads((case.state.parent / "analysis-state.json").read_bytes())
    building = json.loads((case.state.parent / "building/manifest.json").read_bytes())
    assert state["spec_approval"]["task_specs"] != original["spec_approval"]["task_specs"]
    assert "building-dispatch" in state["next_allowed_actions"]
    assert main["next_allowed_actions"] == state["next_allowed_actions"]
    assert building["parallel_actions"]["tasks"]["T01"]["actions"] == ["building-dispatch"]
