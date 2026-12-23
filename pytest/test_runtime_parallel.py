"""Real subprocess overlap, durable attempts and Runtime gate regressions."""
import json
import os
import subprocess
import sys
import time
import pytest
from datetime import datetime, timezone

from test_runtime_harness import HARNESS, Scenario


class BarrierScenario(Scenario):
    def file(self, name, value):
        if name == "job.py":
            value = value.replace("source, target, config = map(pathlib.Path, sys.argv[1:])\n",
                                  """source, target, config = map(pathlib.Path, sys.argv[1:])
import time
if "SDD_TEST_BARRIER" in os.environ:
    barrier = pathlib.Path(os.environ["SDD_TEST_BARRIER"])
    (barrier.parent / os.environ["SDD_TEST_SLOT"]).touch()
    until = time.monotonic() + 25
    while not barrier.exists():
        if time.monotonic() > until:
            raise RuntimeError("barrier not released")
        time.sleep(0.03)
""")
        return super().file(name, value)


def read_state(scenario):
    return json.loads(scenario.state.read_text(encoding="utf-8"))


def wait_marker(marker, proc):
    until = time.monotonic() + 15
    while not marker.exists():
        if proc.poll() is not None:
            stdout, stderr = proc.communicate()
            raise AssertionError(f"step stopped before barrier: {stdout} {stderr}")
        assert time.monotonic() < until, f"step did not reach barrier: {marker}"
        time.sleep(0.03)


def launch(scenario, step):
    return subprocess.Popen([sys.executable, str(HARNESS), str(scenario.state), "runtime-run", step,
                             "--actor", "worker-" + step], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8"})


def result(proc):
    stdout, stderr = proc.communicate(timeout=45)
    assert proc.returncode == 0, stderr
    return json.loads(stdout)


def setup(tmp_path, mutex=False, limit=None):
    scenario = BarrierScenario(tmp_path, independent=True)
    for step in ("S1", "S3"):
        resources = scenario.contract["steps"][step]["resources"]
        resources["timeout_seconds"] = 30
        if mutex:
            resources["mutex"] = ["shared-resource"]
        scenario.contract["steps"][step]["environment"] = {
            "SDD_TEST_BARRIER": str(tmp_path / ".tmp" / f"release-{step}"),
            "SDD_TEST_SLOT": f"active-{step}",
        }
    if limit is not None:
        scenario.contract["max_parallel_steps"] = limit
    scenario.initialize()
    scenario.authorize(["S1", "S2", "S3"])
    return scenario


def test_runtime_parallel_claim_and_merge_exact_attempts(tmp_path):
    scenario = setup(tmp_path)
    a = launch(scenario, "S1")
    b = None
    try:
        wait_marker(tmp_path / ".tmp" / "active-S1", a)
        b = launch(scenario, "S3")
        wait_marker(tmp_path / ".tmp" / "active-S3", b)
        status = scenario.cli("runtime-status")
        assert set(status["parallel_actions"]["active_steps"]) == {"S1", "S3"}
        assert not status["parallel_actions"]["review_steps"]
        assert "S2" not in status["parallel_actions"]["ready_steps"]
        scenario.run("S1", denied="still running or interrupted")
        scenario.run("S2", denied="dependency S1 has no passing Runtime Task Review")

        attempt = read_state(scenario)["runtime"]["steps"]["S1"][-1]["start"]
        bad_interrupt = scenario.file(".tmp/interrupt-live.json", {
            **{key: attempt[key] for key in ("run_id", "step_id", "attempt", "started_at")},
            "confirmed_not_running": True, "operator": "observer", "reason": "incorrectly says stopped",
            "observed_at": datetime.now(timezone.utc).isoformat(),
        })
        scenario.cli("runtime-interrupt", "S1", "--evidence", bad_interrupt, denied="launcher is still active")
        (tmp_path / ".tmp" / "release-S1").touch()
        first = result(a)
        assert first["exit_code"] == 0
        scenario.review(first, verdict="CHANGES_REQUIRED", route="Building")
        return_receipt = scenario.file(".tmp/parallel-return.json", {
            "route": "Building", "step_run_hash": first["step_run_hash"], "reason": "fixture defect",
            "user_message_ref": "fresh-return", "decided_at": datetime.now(timezone.utc).isoformat(),
        })
        scenario.cli("runtime-return", "S1", "--evidence", return_receipt, denied="Runtime attempt is active")
        (tmp_path / ".tmp" / "release-S3").touch()
        second = result(b)
        assert second["exit_code"] == 0
        scenario.review(second)
        data = read_state(scenario)["runtime"]
        assert data["steps"]["S1"][-1]["facts"]["step_run_hash"] == first["step_run_hash"]
        assert data["steps"]["S1"][-1]["review"]["verdict"] == "CHANGES_REQUIRED"
        assert data["steps"]["S3"][-1]["facts"]["step_run_hash"] == second["step_run_hash"]
        assert data["steps"]["S3"][-1]["review"]["verdict"] == "PASS"
        assert second["started_at"] < first["finished_at"]
    finally:
        for step in ("S1", "S3"):
            (tmp_path / ".tmp" / f"release-{step}").touch()
        for proc in (a, b):
            if proc is not None and proc.poll() is None:
                proc.communicate(timeout=45)


@pytest.mark.parametrize("mutex, limit, message", [
    (True, None, "Runtime resource mutex"),
    (False, 1, "Runtime parallel step limit"),
])
def test_runtime_parallel_resource_mutex_blocks_only_conflicting_start(tmp_path, mutex, limit, message):
    scenario = setup(tmp_path, mutex=mutex, limit=limit)
    actions = scenario.cli("runtime-status")["parallel_actions"]
    assert actions["dispatchable_steps"] == ["S1"]
    assert set(actions["ready_steps"]) == {"S1", "S3"}
    proc = launch(scenario, "S1")
    try:
        wait_marker(tmp_path / ".tmp" / "active-S1", proc)
        status = scenario.cli("runtime-status")
        assert "S3" not in status["parallel_actions"]["ready_steps"]
        scenario.run("S3", denied=message)
        assert not read_state(scenario)["runtime"]["steps"]["S3"]
        (tmp_path / ".tmp" / "release-S1").touch()
        assert result(proc)["exit_code"] == 0
        (tmp_path / ".tmp" / "release-S3").touch()
        assert scenario.run("S3")["exit_code"] == 0
    finally:
        (tmp_path / ".tmp" / "release-S1").touch()
        if proc.poll() is None:
            proc.communicate(timeout=45)


def test_runtime_active_attempt_collects_and_reviews_during_formal_gate(tmp_path):
    scenario = setup(tmp_path)
    proc = launch(scenario, "S3")
    try:
        wait_marker(tmp_path / ".tmp" / "active-S3", proc)
        (tmp_path / ".tmp" / "release-S1").touch()
        scenario.review(scenario.run("S1"))
        scenario.review(scenario.run("S2"))
        audit = scenario.audit("N01")
        status = scenario.cli("runtime-status")
        assert status["status"] == "milestone_audit_gate"
        assert status["parallel_actions"]["active_steps"] == ["S3"]
        assert not status["parallel_actions"]["ready_steps"]
        (tmp_path / ".tmp" / "release-S3").touch()
        third = result(proc)
        scenario.review(third)
        scenario.accept("N01", audit)
        second_audit = scenario.audit("N02")
        scenario.accept("N02", second_audit)
        data = read_state(scenario)["runtime"]
        assert set(data["audits"]) == {"N01", "N02"}
        assert data["steps"]["S3"][-1]["facts"]["step_run_hash"] == third["step_run_hash"]
    finally:
        for step in ("S1", "S3"):
            (tmp_path / ".tmp" / f"release-{step}").touch()
        if proc.poll() is None:
            proc.communicate(timeout=45)

def test_completion_lock_retries_contended_ledger(monkeypatch, tmp_path):
    from test_sdd_harness import harness

    attempts = []
    acquired = object()

    def lock(root, *, wait_seconds):
        attempts.append((root, wait_seconds))
        if len(attempts) < 3:
            raise SystemExit("harness locked by another process")
        return acquired

    monkeypatch.setattr(harness, "lock", lock)
    assert harness.acquire_completion_lock(tmp_path) is acquired
    assert attempts == [(tmp_path, 30)] * 3

def test_independent_test_logs_can_have_equal_content(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(HARNESS.parent))
    from runtime_harness import distinct_file, fingerprint

    paths = [tmp_path / name for name in ("green-a.log", "green-b.log", "review.md")]
    for path in paths:
        path.write_text("1 passed in 0.05s\n", encoding="utf-8")
    first, second, other_role = map(fingerprint, paths)
    logs = {first["path"], second["path"]}
    distinct_file(second, [first], "Building Task", equal_content_paths=logs)
    with pytest.raises(SystemExit, match="evidence must be independent"):
        distinct_file(other_role, [first], "Building Task", equal_content_paths=logs)
    with pytest.raises(SystemExit, match="evidence must be independent"):
        distinct_file(first, [first], "Building Task", equal_content_paths=logs)

@pytest.mark.parametrize("limit", [0, -1, True, 1.5, None])
def test_runtime_contract_parallel_limit_must_be_positive_integer(limit, monkeypatch):
    monkeypatch.syspath_prepend(str(HARNESS.parent))
    from runtime_harness import verified_contract

    with pytest.raises(SystemExit, match="max_parallel_steps requires a positive integer"):
        verified_contract({"run_id": "R1", "max_parallel_steps": limit}, {})

def test_runtime_ignores_only_verified_inert_abandoned_worktree(tmp_path, monkeypatch):
    from pathlib import Path
    from test_build_batches import BatchedScenario
    from test_unit_git import git

    monkeypatch.syspath_prepend(str(HARNESS.parent))
    from runtime_harness import fingerprint, verify_untracked_code

    case = BatchedScenario(tmp_path)
    case.cli("init", "--build-plan", case.plan, "--evidence", case.approval("B01", "T01"))
    root = case.state.parent / "building" / "parallel-evidence"
    request = case.file(root / "dispatch-abandon.json", {
        "assignment_id": "A1", "agent": "dispatch-A1", "acs": ["T01-AC01"],
        "write_paths": ["scripts/build/main.py"],
    })
    item = json.loads(case.cli("building-dispatch", "T01", "--evidence", request).stdout)
    binding = case.file(Path(item["evidence_dir"]) / "bind.json", {
        "assignment_id": "A1", "dispatch_agent": "dispatch-A1", "agent": "actual-A1",
    })
    item = json.loads(case.cli("building-bind-agent", "A1", "--evidence", binding).stdout)
    checkout = Path(item["worktree"])
    dirty = checkout / "scripts/build/main.py"
    dirty.parent.mkdir(parents=True, exist_ok=True)
    dirty.write_text("print('abandoned')\n", encoding="utf-8")
    abandoned = case.file(Path(item["evidence_dir"]) / "abandon.json", {
        **{key: item[key] for key in ("assignment_id", "agent", "task_id", "spec_sha256", "worktree", "base")},
        "confirmed_inactive": True, "reason": "fixture stopped implementation",
    })
    recorded = json.loads(case.cli("building-abandon", "A1", "--evidence", abandoned).stdout)
    archive = Path(recorded["abandoned_worktree"])
    archived_code = archive / dirty.relative_to(checkout)
    assert archived_code.read_text(encoding="utf-8") == "print('abandoned')\n"
    state = read_state(case)
    verify_untracked_code(case.root, [], state=state)
    with pytest.raises(SystemExit, match="abandoned worktree cannot be used"):
        verify_untracked_code(case.root, [fingerprint(archived_code)], state=state)
    with pytest.raises(SystemExit, match="abandoned worktree cannot be used"):
        verify_untracked_code(case.root, [], state=state, extra_bindings=[fingerprint(archived_code)])

    # Git on Windows emits an opaque directory sentinel for a nested checkout.
    # Neither a foreign registered checkout nor ignored code is implicitly safe.
    foreign = case.root / ".tmp" / "foreign-worktree"
    git(case.root, "worktree", "add", "-b", "foreign-runtime-checkout", str(foreign))
    with pytest.raises(SystemExit, match="unregistered nested Git checkout"):
        verify_untracked_code(case.root, [], state=state)
    git(case.root, "worktree", "remove", str(foreign))
    unrelated = case.file(".tmp/ignored-code.py", "print('foreign')\n")
    with pytest.raises(SystemExit, match="unbound code or dependency"):
        verify_untracked_code(case.root, [], state=state)
    unrelated.unlink()

    # Archives from prior Building cycles remain bound after Proposal return.
    previous = {**state, "building_history": [{"tasks": state["tasks"]}], "tasks": {}}
    verify_untracked_code(case.root, [], state=previous)
    # The archive was created by the real Building CLI. Model the original
    # Proposal's terminal state, then initialize a separate Proposal through CLI
    # on the same Git worktree, as the sequential-workspace occupancy fixture does.
    from test_proposal_paths import replace, write_proposal
    from test_unit_git import cli

    closed = {**state, "phase": "runtime_finish", "status": "runtime_finished"}
    case.state.write_text(json.dumps(closed), encoding="utf-8")
    second_plan, second_task = write_proposal(
        case.root, proposal_dir="specs/proposal-02-follow-up",
        plan_name="build_plan_p02.md", task_id="T02", batched=True,
    )
    replace(second_plan, "decision: pending", "decision: approved")
    replace(second_task, "approval_status: pending", "approval_status: approved")
    second_state = case.root / ".tmp" / "sdd" / second_plan.stem / "state.json"
    approval = case.file(second_state.parent / "approval.json", {
        "batch_id": "B01", "build_plan_sha256": fingerprint(second_plan)["sha256"],
        "task_specs": {"T02": fingerprint(second_task)["sha256"]},
        "approved_at": datetime.now(timezone.utc).isoformat(), "user_message_ref": "approval-p02",
    })
    initialized = cli("init", second_state, "--build-plan", second_plan, "--evidence", approval)
    assert initialized.returncode == 0, initialized.stderr
    second = json.loads(second_state.read_text(encoding="utf-8"))
    verify_untracked_code(case.root, [], state=second)
    with pytest.raises(SystemExit, match="abandoned worktree cannot be used"):
        verify_untracked_code(case.root, [fingerprint(archived_code)], state=second)
    case.state.write_text(json.dumps({**closed, "status": "building_incomplete"}), encoding="utf-8")
    with pytest.raises(SystemExit, match="unregistered nested Git checkout"):
        verify_untracked_code(case.root, [], state=second)
    case.state.write_text(json.dumps(closed), encoding="utf-8")

    archived_code.write_text("print('modified')\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="abandoned worktree evidence changed"):
        verify_untracked_code(case.root, [], state=second)
