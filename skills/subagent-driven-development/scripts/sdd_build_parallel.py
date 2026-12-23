"""Queue and validate isolated parallel Building assignments."""
from pathlib import Path, PurePosixPath
import hashlib
import json
import re
import os
import tempfile

import runtime_harness as runtime
import sdd_layout as layout
import sdd_unit_git as unit_git


COMMANDS = {"building-ready", "building-dispatch", "building-bind-agent", "building-collect", "building-abandon", "building-reopen",
            "building-assignment-review", "building-integrate", "building-task-review"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def task_schema(state):
    text = Path(state["refs"]["build_plan"]["path"]).read_text(encoding="utf-8")
    return any(line.strip() == "- path_schema: 2" for line in layout.document_lines(text))


def enabled(state):
    return bool(state.get("parallel_building")) or (
        state.get("phase") == "building" and state.get("spec_approval")
        and task_schema(state))


def active(state):
    return state.get("parallel_building") and state["status"] in {
        "building_incomplete", "task_complete", "task_review_pending", "fix_round_pending"}


def specs(state):
    plan = Path(state["refs"]["build_plan"]["path"])
    expected = layout.task_expectations(plan)
    approved = state["spec_approval"]["task_specs"]
    require(set(approved) <= expected.keys(), "approved parallel Task missing from Build Plan")
    return {key: expected[key] for key in approved}


def completed_ids(state):
    done = {key for key, item in state["tasks"].items() if item["status"] == "task_complete"}
    accepted = {run["contract"]["run_id"] for run in state.get("runtime_history", [])
                if run.get("batch_completed_at")}
    for history in state.get("building_history", []):
        if history["run_id"] in accepted:
            done.update(key for key, task in history["tasks"].items() if task["status"] == "task_complete")
    return done


def dependencies(state, key, spec):
    completed = completed_ids(state)
    if not task_schema(state):
        return set(spec["needs"]) - completed
    graph = layout.execution_graph(Path(state["refs"]["build_plan"]["path"]).read_text(encoding="utf-8"))
    accepted_nodes = {node for run in state.get("runtime_history", [])
                      for node, audit in run.get("audits", {}).items() if audit.get("acceptance")
                      and run.get("batch_completed_at")}
    def ready(identity):
        if identity in completed or identity in accepted_nodes:
            return True
        item = graph[identity]
        if item["kind"] == "output":
            return bool(item["needs"]) and all(ready(value) for value in item["needs"])
        return False
    return {dep for dep in graph[key]["needs"] if not ready(dep)}


def current_assignments(task):
    values = task.get("assignments", {})
    superseded = {item["repair_of"] for item in values.values() if item.get("repair_of")}
    return [item for key, item in values.items() if key not in superseded]


def pending_assignments(task):
    return [item for item in current_assignments(task) if not item.get("integrated")]


def ready(state):
    eligible = specs(state)
    result = {}
    for key, spec in eligible.items():
        task = state["tasks"].get(key, {})
        status = task.get("status", "pending")
        blocked = sorted(dependencies(state, key, spec))
        actions = []
        outstanding = pending_assignments(task)
        if status != "task_complete" and not blocked:
            if status == "task_review_pending":
                actions = ["building-task-review"]
            elif status != "user_decision_pending":
                if not outstanding or any(item["status"] in {"changes_required", "abandoned"} for item in outstanding):
                    if task.get("fix_round", 0) < 5 or not task or (not outstanding and status == "fix_round_pending"):
                        actions.append("building-dispatch")
                else:
                    if outstanding:
                        actions.append("building-dispatch")
                    if any(item["status"] == "implementing" for item in outstanding):
                        actions.append("building-collect")
                    if any(item["status"] == "review_pending" for item in outstanding):
                        actions.append("building-assignment-review")
                    if outstanding and (all(item["status"] == "approved" for item in outstanding)
                            or (len(outstanding) == 1 and not task.get("parallel_head")
                                and outstanding[0]["status"] == "review_pending")):
                        actions.append("building-integrate")
                if any(item["status"] == "implementing" for item in outstanding):
                    actions.append("building-collect")
                if any(item["status"] == "review_pending" for item in outstanding):
                    actions.append("building-assignment-review")
        if any(item["status"] == "implementing" for item in outstanding):
            actions.extend(["building-collect", "building-abandon"])
        if any(item["status"] == "review_pending" for item in outstanding):
            actions.append("building-assignment-review")
        if any(item["status"] == "implementing" and not item.get("agent_binding") for item in outstanding):
            actions.append("building-bind-agent")
        result[key] = {"status": status, "blocked_by": blocked, "actions": sorted(set(actions)),
                       "fix_round": task.get("fix_round", 0),
                       "assignments": {item["assignment_id"]: item["status"] for item in outstanding}}
        for label in ("parallel_base", "parallel_head", "task_spec_sha256"):
            if label in task:
                result[key][label] = task[label]
    return {"tasks": result}


def actions(state):
    results = ready(state)["tasks"]
    if results and all(item["status"] == "task_complete" for item in results.values()):
        return ["dispatch_final_review", "building-ready", "return_proposal"]
    names = {action for item in results.values() for action in item["actions"]}
    if not names:
        names.add("wait_for_user_decision")
    return ["building-ready", *sorted(names), "return_proposal"]


def cycle_number(state):
    return state.get("parallel_building", {}).get("cycle", len(state.get("building_history", [])))


def cycle_folder(path, state, name):
    folder = path.parent / "building" / name
    cycle = cycle_number(state)
    return folder / ("cycle-" + str(cycle + 1)) if cycle else folder


def evidence_dir(path, state):
    return cycle_folder(path, state, "parallel-evidence")


def worktree_folder(path, state):
    return cycle_folder(path, state, "parallel-worktrees")


def check_path(path, root):
    candidate = Path(path)
    require(candidate.is_absolute() and candidate.resolve() == candidate,
            "parallel evidence path must be canonical and absolute")
    require(unit_git.inside(candidate, root, "parallel evidence", unit_paths=True) == candidate,
            "parallel evidence path escaped assigned workspace")
    unit_git.reject_hardlink(candidate)
    return candidate


def receipt(raw, root):
    candidate = check_path(raw, root)
    data, record = runtime.read_json(str(candidate))
    return data, record


def test_records(data, root, integrated=False):
    tests = data.get("tests")
    require(isinstance(tests, list) and bool(tests), "test evidence is required")
    records = []
    phases = []
    for test in tests:
        require(isinstance(test, dict) and test.get("phase") in {"red", "green", "integration", "regression"}
                and isinstance(test.get("command"), str) and test["command"].strip()
                and type(test.get("exit_code")) is int, "invalid test evidence")
        phase = test["phase"]
        require((test["exit_code"] != 0) if phase == "red" else (test["exit_code"] == 0),
                "test result does not meet the declared phase")
        log = test.get("log")
        require(isinstance(log, dict), "test log fingerprint required")
        path = check_path(log["path"], root)
        runtime.verify_file(log)
        records.append(runtime.fingerprint(path))
        phases.append(phase)
    if integrated:
        require("integration" in phases, "integrated tests are required")
    else:
        require("green" in phases and (("red" in phases and phases.index("red") < phases.index("green")) or (
            "red" not in phases and isinstance(data.get("tdd_exception"), str) and data["tdd_exception"].strip())),
            "ordered RED and GREEN evidence or an explicit TDD exception are required")
    return records


def known_records(state):
    for task in state["tasks"].values():
        for item in task.get("parallel_receipts", []):
            yield item


def record(task, state, references):
    names = set()
    for ref in references:
        require(ref["path"] not in names and all(old["path"] != ref["path"] for old in known_records(state)),
                "parallel evidence cannot be reused by another assignment or role")
        runtime.verify_file(ref)
        names.add(ref["path"])
    task.setdefault("parallel_receipts", []).extend(references)


def validate(state):
    repair = state.get("parallel_building", {}).get("overall_repair")
    if repair:
        runtime.verify_file(repair["request"])
        runtime.verify_file(repair["review"])
    for reference in known_records(state):
        runtime.verify_file(reference)
    for task_id, task in state["tasks"].items():
        for report in task.get("review_reports", []):
            runtime.verify_file(report)
        for prior in task.get("integrated_review_history", []):
            reference = prior["review"]
            runtime.verify_file(reference)
            review, _ = runtime.read_json(reference["path"])
            require(review.get("task_id") == task_id
                    and review.get("head") == prior["head"]
                    and review.get("spec_sha256") == task["task_spec_sha256"]
                    and review.get("verdict") == "PASS",
                    "historical integrated Task review binding changed")
            require(test_records(review, Path(reference["path"]).parent, integrated=True) == prior["tests"],
                    "historical integrated Task test receipts changed")


def find_assignment(state, name):
    for task_id, task in state["tasks"].items():
        if name in task.get("assignments", {}):
            return task_id, task, task["assignments"][name]
    raise ValueError("unknown parallel assignment: " + str(name))


def strict_id(value):
    require(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", value),
            "invalid assignment ID")
    return value


def actor(value):
    require(isinstance(value, str) and value.strip() == value and bool(value),
            "actual Agent identity is required")
    return value


def task_ac(values, allowed):
    require(isinstance(values, list) and values and all(isinstance(v, str) for v in values)
            and len(set(values)) == len(values) and set(values) <= set(allowed),
            "assignment ACs differ from the approved Task")
    return sorted(values)


def overlap(left, right):
    left, right = PurePosixPath(left.casefold()), PurePosixPath(right.casefold())
    return left == right or left in right.parents or right in left.parents


def initial_parallel_head(state):
    """Approved baseline or the reviewed prior Building cycle, never an arbitrary worktree HEAD."""
    history = state.get("building_history", [])
    if history and history[-1].get("refs", {}).get("build_plan") == state["refs"]["build_plan"]:
        previous = history[-1]
        repair = previous.get("building_repair", {})
        prior_gate = previous.get("building_gate", {})
        if repair.get("code_commit"):
            return repair["code_commit"]
        if prior_gate.get("code_commit"):
            return prior_gate["code_commit"]
    return state.get("building_baseline") or state["git"]["baseline_commit"]


def verify_main_tip(state, root, prepared=None):
    expected = state.get("parallel_building", {}).get("expected_head") or initial_parallel_head(state)
    actual = unit_git.head(root)
    acceptable = {expected}
    if prepared:
        require(prepared["main"] == expected, "integration intent differs from expected main HEAD")
        acceptable.add(prepared["tip"])
    require(actual in acceptable, "unbound main HEAD changed outside registered integration")
    runtime.verify_code(root, actual)
    return actual


def verify_dispatch(state, item):
    runtime.verify_file(item["dispatch_receipt"])
    raw, _ = runtime.read_json(item["dispatch_receipt"]["path"])
    require(raw.get("assignment_id") == item["assignment_id"]
            and raw.get("agent") == item["dispatch_agent"]
            and raw.get("repair_of") == item.get("repair_of")
            and sorted(raw["acs"]) == item["acs"]
            and [layout.relative(value, "approved write path").as_posix() for value in raw["write_paths"]] == item["write_paths"],
            "original dispatch binding differs")
    approved = state["spec_approval"]["task_specs"]
    require(item["task_id"] in approved and item["spec_sha256"] == approved[item["task_id"]],
            "dispatch Spec binding differs")
    require(item["branch"] == unit_git.assignment_branch(Path(item["worktree"]), item["task_id"], item["assignment_id"]),
            "registered assignment branch identity differs")


def verify_changed_files(root, item):
    require(unit_git.git(root, "merge-base", "--is-ancestor", item["base"], item["head"], check=False).returncode == 0,
            "assignment HEAD does not descend from bound BASE")
    changed = changed_paths(root, item["base"], item["head"])
    require(changed and set(changed) <= set(item["write_paths"]), "committed change escaped assignment write scope")
    tree = layout.git_tree(root, item["head"])
    require(all(value not in tree or tree[value][0] in {"100644", "100755"} for value in changed),
            "assignment commit contains a redirected file or nested repository")


def snapshot_abandoned(checkout):
    """Bind the archive bytes as well as Git status, including dirty and ignored content."""
    files = {}
    paths = unit_git.git(checkout, "ls-files", "--cached", "--others", "-z").stdout.split("\0")
    for value in sorted(set(paths) - {""}):
        target = checkout / value
        if not target.exists():
            require(not target.is_symlink(), "abandoned worktree contains broken link")
            files[value] = None
            continue
        require(target.is_file() and not target.is_symlink() and target.resolve() == target,
                "abandoned worktree contains redirected or nested paths")
        unit_git.reject_hardlink(target)
        files[value] = runtime.fingerprint(target)["sha256"]
    return {"status": unit_git.abandoned_status(checkout), "files": files}


def abandon(state, path, name, raw):
    _, task, item = find_assignment(state, name)
    verify_dispatch(state, item)
    require(item["status"] == "implementing", "only an active stopped implementation can be abandoned")
    data, ref = receipt(raw, Path(item["evidence_dir"]))
    fields = ("assignment_id", "agent", "task_id", "spec_sha256", "worktree", "base")
    require(all(data.get(field) == item[field] for field in fields)
            and data.get("confirmed_inactive") is True and isinstance(data.get("reason"), str) and data["reason"].strip(),
            "abandonment requires exact assignment binding, reason and confirmed inactive Agent")
    root = Path(state["git"]["worktree"])
    target = Path(item["evidence_dir"]) / "abandonment-intent.json"
    require(target.resolve() == target, "abandonment intent path is redirected")
    unit_git.reject_hardlink(target)
    record(task, state, [ref])
    checkout = Path(item["worktree"])
    binding = {"assignment_id": name, "branch": item["branch"], "worktree": item["worktree"], "receipt": ref}
    if target.exists():
        intent, _ = runtime.read_json(str(target))
        require(all(intent.get(key) == value for key, value in binding.items()),
                "abandonment retry differs from the bound abandonment intent")
    else:
        require(checkout.exists(), "assignment worktree disappeared without abandonment intent")
        unit_git.verify_assignment_worktree(root, checkout, worktree_folder(path, state), item["branch"])
        intent = {**binding, "head": unit_git.head(checkout), "snapshot": snapshot_abandoned(checkout)}
        save_intent(target, intent)
    if checkout.exists():
        unit_git.verify_assignment_worktree(root, checkout, worktree_folder(path, state), item["branch"])
        require(unit_git.head(checkout) == intent["head"] and snapshot_abandoned(checkout) == intent["snapshot"],
                "stopped assignment changed after abandonment intent")
    archive = unit_git.move_abandoned_assignment(root, item, worktree_folder(path, state))
    head = unit_git.head(archive)
    snapshot = snapshot_abandoned(archive)
    require(head == intent["head"] and snapshot == intent["snapshot"], "abandoned checkout changed during archive move")
    record(task, state, [runtime.fingerprint(target)])
    item.update(status="abandoned", retired=True, abandoned_worktree=str(archive), head=head,
                abandoned_status=snapshot["status"], abandoned_files=snapshot["files"], abandonment=ref,
                abandonment_intent=runtime.fingerprint(target))
    if task["fix_round"] >= 5:
        task["status"] = "user_decision_pending"
    return item


def verify_abandoned_item(item, root):
    runtime.verify_file(item["abandonment"])
    runtime.verify_file(item["abandonment_intent"])
    intent, _ = runtime.read_json(item["abandonment_intent"]["path"])
    require(intent["receipt"] == item["abandonment"] and intent["branch"] == item["branch"]
            and intent["head"] == item["head"] and intent["assignment_id"] == item["assignment_id"]
            and intent["worktree"] == item["worktree"] and intent["snapshot"] ==
            {"status": item["abandoned_status"], "files": item["abandoned_files"]},
            "abandoned worktree intent changed")
    authorization, _ = runtime.read_json(item["abandonment"]["path"])
    fields = ("assignment_id", "agent", "task_id", "spec_sha256", "worktree", "base")
    require(all(authorization.get(field) == item[field] for field in fields)
            and authorization.get("confirmed_inactive") is True,
            "abandoned worktree identity or inactivity authorization changed")
    path = unit_git.abandoned_assignment_path(item["worktree"])
    require(str(path) == item["abandoned_worktree"] and not Path(item["worktree"]).exists() and not Path(item["worktree"]).is_symlink(),
            "abandoned worktree path changed")
    checkout = unit_git.verify_assignment_worktree(root, path, path.parent.parent, item["branch"])
    require(unit_git.head(checkout) == item["head"], "abandoned worktree HEAD changed")
    snapshot = snapshot_abandoned(checkout)
    require(snapshot == {"status": item["abandoned_status"], "files": item["abandoned_files"]},
            "abandoned worktree evidence changed")
    return checkout


def verify_abandoned_worktrees(state, root):
    results = {}
    for cycle in [*state.get("building_history", []), state]:
        for task in cycle.get("tasks", {}).values():
            for item in task.get("assignments", {}).values():
                if item.get("abandoned_worktree"):
                    path = verify_abandoned_item(item, Path(root))
                    proof = item["abandonment_intent"]
                    require(path not in results or results[path] == proof,
                            "ambiguous abandoned worktree archive ownership")
                    results[path] = proof
    return list(results)


def intent_file(path, state, task, values):
    key = hashlib.sha256(json.dumps([[item["assignment_id"], item["head"]] for item in values],
                                  ensure_ascii=False).encode()).hexdigest()[:24]
    folder = evidence_dir(path, state) / "integration-intents"
    target = folder / (task + "-" + key + ".json")
    require(target.resolve() == target, "integration intent path is redirected")
    unit_git.reject_hardlink(target)
    return target


def save_intent(target, data):
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=target.name, dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, target)
    finally:
        if Path(name).exists():
            Path(name).unlink()


def reopen(state, path, raw):
    data, ref = receipt(raw, evidence_dir(path, state))
    require(state.get("parallel_building") and not state["parallel_building"].get("overall_repair"),
            "overall parallel Review repair already consumed or unavailable")
    names = data.get("tasks")
    require(isinstance(names, list) and names and len(set(names)) == len(names)
            and all(name in state["tasks"] and state["tasks"][name]["status"] == "task_complete"
                    and state["tasks"][name]["fix_round"] < 5 for name in names),
            "overall Review repair requires completed, recoverable Tasks")
    review = data.get("overall_review")
    require(isinstance(review, dict), "overall Review evidence required")
    review_path = check_path(review["path"], evidence_dir(path, state))
    runtime.verify_file(review)
    main = Path(state["git"]["worktree"])
    head = verify_main_tip(state, main)
    runtime.verify_overall_review(state, [review], head)
    content = review_path.read_text(encoding="utf-8")
    require(runtime.markdown_value(content, "Verdict") == "CHANGES_REQUIRED"
            and all(re.search(r"\b" + re.escape(name) + r"\b", content) for name in names),
            "overall Review must identify each affected Task and CHANGES_REQUIRED")
    for name in names:
        task = state["tasks"][name]
        finding = generated_report(path, state, name, "overall-repair",
                                   f"Task {name}\nVerdict: CHANGES_REQUIRED\nOverall Review: {review['path']}\n")
        task["building_chain"].setdefault("fix_rounds", []).append({"findings": [finding]})
        task["fix_round"] += 1
        task["status"] = "fix_round_pending"
    state["parallel_building"]["overall_repair"] = {"request": ref, "review": review, "tasks": names}
    state["evidence"].pop("building_audit_pending", None)
    return {"reopened": names}


def dispatch(state, path, task_id, raw):
    eligible = specs(state)
    require(task_id in eligible, "assignment Task is outside approved scope")
    spec = eligible[task_id]
    require(not dependencies(state, task_id, spec), "Task prerequisites have not completed")
    runtime.verify_file({"path": str(spec["path"]), "sha256": state["spec_approval"]["task_specs"][task_id]})
    runtime.markdown_field(spec["path"].read_text(encoding="utf-8"), "approval_status", "approved")
    data, ref = receipt(raw, evidence_dir(path, state))
    name = strict_id(data["assignment_id"])
    identity = actor(data["agent"])
    require(all(name.casefold() not in {key.casefold() for key in task.get("assignments", {})} for task in state["tasks"].values()),
            "duplicate assignment ID")
    require(all(item.get("parallel_base") or item["status"] == "task_complete"
                for item in state["tasks"].values()), "finish the active legacy Task before parallel dispatch")
    main = Path(state["git"]["worktree"])
    base = verify_main_tip(state, main)
    original = state["tasks"].get(task_id)
    task = original or {
        "status": "building_incomplete", "parent_task_id": None, "task_kind": "base",
        "task_spec_path": str(spec["path"]), "task_spec_sha256": state["spec_approval"]["task_specs"][task_id],
        "parallel_base": base, "fix_round": 0, "assignments": {}, "parallel_receipts": [],
    }
    require(task.get("parallel_base") and task["status"] not in {"task_complete", "task_review_pending", "user_decision_pending"},
            "Task is not open for parallel implementation")
    acs = task_ac(data["acs"], spec["ac"])
    require(isinstance(data.get("write_paths"), list) and data["write_paths"], "explicit write scope required")
    paths = [layout.relative(value, "assignment write path").as_posix() for value in data["write_paths"]]
    require(len(set(paths)) == len(paths), "duplicate assignment write scope")
    for value in paths:
        parts = PurePosixPath(value).parts
        require(len(parts) >= 3 and parts[:2] in {("scripts", "build"), ("scripts", "config"),
                                                ("scripts", "pytest"), ("scripts", "smoke_test")},
                "assignment write scope outside Building script directories")
    plan = Path(state["refs"]["build_plan"]["path"]).read_text(encoding="utf-8")
    entries = layout.table(plan, "## 项目目录结构", layout.ENTRY_HEADER)
    own = {entry.strip("\x60") for key, entry, _ in entries if key == task_id and entry != "无"}
    for key, entry, _ in entries:
        if key != task_id and entry != "无" and entry.strip("\x60") not in own:
            require(not any(overlap(value, entry.strip("\x60")) for value in paths),
                    "write scope crosses another Task main entry")
    repair_of = data.get("repair_of")
    outstanding = pending_assignments(task)
    if repair_of:
        require(repair_of in task["assignments"], "repair assignment is not part of this Task")
        prior = task["assignments"][repair_of]
        require(prior in outstanding and acs == prior["acs"] and paths == prior["write_paths"],
                "repair must bind the failed assignment scope")
        integration_conflict = (prior["status"] == "approved" and any(
            overlap(a, b) for a in paths for b in changed_paths(main, prior["base"], base)))
        require(prior["status"] in {"changes_required", "abandoned"} or integration_conflict,
                "repair needs independent changes-required review or a verified integration conflict")
        require(task["fix_round"] < 5, "Task fix round limit reached")
        from_main = integration_conflict or prior["status"] == "abandoned"
        if not from_main:
            base = prior["head"]
    elif task["status"] == "fix_round_pending" and not outstanding:
        require(task["fix_round"] <= 5, "Task fix round limit reached")
    elif task.get("parallel_head"):
        require(task["status"] == "fix_round_pending", "review-integrated Task requires explicit repair")
    for key, existing in state["tasks"].items():
        for item in pending_assignments(existing):
            if item["assignment_id"] == repair_of:
                continue
            require(not any(overlap(a, b) for a in paths for b in item["write_paths"]),
                    "assignment write scope overlaps another active assignment")
    # Retain distinct worktree and branch identities for every implementation and fix.
    folder = worktree_folder(path, state)
    record(task, state, [ref])
    worktree = unit_git.create_assignment_worktree(main, folder, task_id, name, base)
    assignment = {"assignment_id": name, "dispatch_agent": identity, "agent": identity, "task_id": task_id,
                  "spec_sha256": task["task_spec_sha256"], "worktree": str(worktree),
                  "base": base, "acs": acs, "write_paths": paths, "status": "implementing",
                  "branch": unit_git.assignment_branch(worktree, task_id, name), "dispatch_receipt": ref,
                  "evidence_dir": str(evidence_dir(path, state) / "assignments" / name)}
    if repair_of:
        assignment["repair_of"] = repair_of
        if from_main:
            assignment["repair_from_main"] = True
        task["fix_round"] += 1
    state["tasks"][task_id] = task
    task.setdefault("assignments", {})[name] = assignment
    state.setdefault("parallel_building", {"schema_version": 1, "cycle": cycle_number(state),
                                           "expected_head": initial_parallel_head(state)})
    return assignment


def bind_agent(state, path, name, raw):
    _, task, item = find_assignment(state, name)
    verify_dispatch(state, item)
    require(item["status"] == "implementing" and not item.get("agent_binding"),
            "assignment is not awaiting an actual Agent identity")
    data, ref = receipt(raw, Path(item["evidence_dir"]))
    require(data.get("assignment_id") == name and data.get("dispatch_agent") == item["dispatch_agent"],
            "Agent binding mismatch")
    identity = actor(data.get("agent"))
    require(all(identity != other.get("agent") for owner in state["tasks"].values()
                for other in owner.get("assignments", {}).values()
                if other["assignment_id"] != name and other["status"] == "implementing"),
            "actual Agent identity is already active in another assignment")
    record(task, state, [ref])
    item.update(agent=identity, agent_binding=ref)
    return item


def collect(state, path, name, raw):
    _, task, item = find_assignment(state, name)
    verify_dispatch(state, item)
    require(item["status"] == "implementing", "assignment is not active")
    require(not task_schema(state) or item.get("agent_binding"), "bind the actual Agent identity before collection")
    data, ref = receipt(raw, Path(item["evidence_dir"]))
    keys = ("assignment_id", "agent", "task_id", "spec_sha256", "worktree", "base", "acs")
    require(all(data.get(key) == item[key] for key in keys), "assignment result binding mismatch")
    root = Path(state["git"]["worktree"])
    worktree = unit_git.verify_assignment_worktree(root, item["worktree"], worktree_folder(path, state), item["branch"])
    head = unit_git.head(worktree)
    require(data.get("head") == head and head != item["base"], "assignment HEAD binding mismatch")
    runtime.verify_code(worktree, head)
    verify_changed_files(root, {**item, "head": head})
    tests = test_records(data, Path(item["evidence_dir"]))
    record(task, state, [ref, *tests])
    item.update(status="review_pending", head=head, implementation=ref, test_refs=tests)
    return item


def changed_paths(root, base, head):
    return [value for value in unit_git.git(root, "diff", "--name-only", "--no-renames", "-z",
                                           base, head).stdout.split("\0") if value]


def assignment_review(state, path, name, raw):
    _, task, item = find_assignment(state, name)
    verify_dispatch(state, item)
    require(item["status"] == "review_pending", "assignment is not awaiting review")
    data, ref = receipt(raw, Path(item["evidence_dir"]))
    require(all(data.get(key) == item[key] for key in ("assignment_id", "task_id", "spec_sha256", "head", "acs")),
            "assignment review binding mismatch")
    reviewer = actor(data.get("reviewer"))
    require(reviewer != item["agent"], "assignment Reviewer must be independent")
    verdict = data.get("verdict")
    require(verdict in {"PASS", "CHANGES_REQUIRED"}, "invalid assignment review verdict")
    record(task, state, [ref])
    item.update(status="approved" if verdict == "PASS" else "changes_required", review=ref, reviewer=reviewer)
    if verdict == "CHANGES_REQUIRED" and task["fix_round"] >= 5:
        task["status"] = "user_decision_pending"
    return item


def integrate(state, path, task_id):
    task = state["tasks"][task_id]
    values = pending_assignments(task)
    require(values and (all(item["status"] == "approved" for item in values) or (
        len(values) == 1 and not task.get("parallel_head") and values[0]["status"] == "review_pending")),
        "integration requires approved assignment reviews (single assignment may use integrated Task Review)")
    current = current_assignments(task)
    acs = set().union(*(set(item["acs"]) for item in current))
    require(acs == set(specs(state)[task_id]["ac"]), "integration does not cover the approved Task ACs")
    root = Path(state["git"]["worktree"])
    folder = worktree_folder(path, state)
    retiring = [item for item in task["assignments"].values()
                if not item.get("integrated") and not item.get("retired")]
    for item in values:
        verify_dispatch(state, item)
    target = intent_file(path, state, task_id, values)
    binding = {"task_id": task_id, "assignments": {item["assignment_id"]: item["head"] for item in values},
               "retiring": {item["assignment_id"]: item["head"] for item in retiring}}
    if target.exists():
        intent, _ = runtime.read_json(str(target))
        intent_ref = runtime.fingerprint(target)
        require(all(intent.get(key) == value for key, value in binding.items()),
                "durable integration intent differs from the current assignment set")
        main = verify_main_tip(state, root, prepared=intent)
        tip = intent["tip"]
        require(unit_git.git(root, "merge-base", "--is-ancestor", intent["main"], tip, check=False).returncode == 0
                and all(unit_git.git(root, "merge-base", "--is-ancestor", head, tip, check=False).returncode == 0
                        for head in binding["assignments"].values()),
                "prepared integration commit no longer binds the exact assignment ancestry")
        cursor = tip
        for item in reversed(values):
            parents = unit_git.git(root, "show", "-s", "--format=%P", cursor).stdout.strip().split()
            require(len(parents) == 2 and parents[1] == item["head"], "integration intent commit parents differ")
            merge = unit_git.git(root, "merge-tree", "--write-tree", parents[0], parents[1], check=False)
            actual_tree = unit_git.git(root, "rev-parse", cursor + "^{tree}").stdout.strip()
            require(merge.returncode == 0 and merge.stdout.splitlines()[0].strip() == actual_tree,
                    "integration intent tree differs from reviewed branches")
            cursor = parents[0]
        require(cursor == intent["main"], "integration intent starting commit differs")
        if main == intent["main"]:
            # No checkout can have retired before the intended merge was adopted.
            for item in retiring:
                unit_git.require_pristine_assignment_worktree(root, item["worktree"], item["head"], folder, item["branch"])
            unit_git.git(root, "-c", "commit.gpgsign=false", "merge", "--ff-only", tip)
    else:
        main = verify_main_tip(state, root)
        for item in retiring:
            unit_git.require_pristine_assignment_worktree(root, item["worktree"], item["head"], folder, item["branch"])
        tip = main
        for item in values:
            worktree = unit_git.verify_assignment_worktree(root, item["worktree"], folder, item["branch"])
            runtime.verify_code(worktree, item["head"])
            original = item
            while original.get("repair_of") and not original.get("repair_from_main"):
                original = task["assignments"][original["repair_of"]]
            merge_base = original["base"]
            require(unit_git.git(root, "merge-base", "--is-ancestor", merge_base, tip, check=False).returncode == 0,
                    "assignment integration BASE no longer belongs to the current worktree")
            changed = set(changed_paths(root, merge_base, item["head"]))
            require(changed <= set(item["write_paths"]), "repair changed paths outside its original assignment scope")
            intervening = changed_paths(root, merge_base, tip)
            require(not any(overlap(a, b) for a in changed for b in intervening), "integration conflict with another committed change; repair and re-review")
            merge = unit_git.git(root, "merge-tree", "--write-tree", tip, item["head"], check=False)
            require(merge.returncode == 0, "integration conflict; repair and re-review")
            tree = merge.stdout.strip().splitlines()[0]
            tip = unit_git.git(root, "-c", "commit.gpgsign=false", "commit-tree", tree,
                               "-p", tip, "-p", item["head"], "-m", "SDD integrate " + task_id + "/" + item["assignment_id"]).stdout.strip()
        require(unit_git.head(root) == main, "main worktree changed during integration")
        intent = {**binding, "main": main, "tip": tip}
        save_intent(target, intent)
        intent_ref = runtime.fingerprint(target)
        unit_git.git(root, "-c", "commit.gpgsign=false", "merge", "--ff-only", tip)

    # Retiring is idempotent: a crash after a successful registered removal leaves
    # a pristine absent checkout and exact branch ref, so the same intent can resume.
    require(unit_git.head(root) == tip, "main HEAD differs from prepared integration tip")
    for item in retiring:
        worktree = Path(item["worktree"])
        if worktree.exists():
            unit_git.remove_pristine_assignment_worktree(root, worktree, item["head"], folder, item["branch"])
        else:
            unit_git.verify_retired_assignment(root, item)
    record(task, state, [intent_ref])
    for item in retiring:
        item["retired"] = True
    for item in values:
        if item["status"] == "review_pending":
            item["deferred_task_review"] = True
        item["integrated"] = True
    task["parallel_head"] = tip
    state["parallel_building"]["expected_head"] = tip
    task["status"] = "task_review_pending"
    return {"task_id": task_id, "head": tip, "base": task["parallel_base"],
            "spec_sha256": task["task_spec_sha256"],
            "evidence_dir": str(evidence_dir(path, state) / "tasks" / task_id)}


def generated_report(path, state, task, name, body):
    target = evidence_dir(path, state) / (task + "-" + name + ".md")
    require(target.resolve() == target, "parallel evidence path is redirected")
    unit_git.reject_hardlink(target)
    if target.exists():
        require(target.read_text(encoding="utf-8") == body, "parallel evidence already exists with different content")
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(body)
    return runtime.fingerprint(target)


def task_review(state, path, task_id, raw):
    task = state["tasks"][task_id]
    require(task["status"] == "task_review_pending", "Task is not awaiting integrated review")
    task_evidence = evidence_dir(path, state) / "tasks" / task_id
    data, ref = receipt(raw, task_evidence)
    require(data.get("task_id") == task_id and data.get("spec_sha256") == task["task_spec_sha256"]
            and data.get("head") == task["parallel_head"], "integrated Task review binding mismatch")
    reviewer = actor(data.get("reviewer"))
    require(all(item["agent"] != reviewer for item in task["assignments"].values()), "Task Reviewer must be independent")
    require(set(task_ac(data["acs"], specs(state)[task_id]["ac"])) == set(specs(state)[task_id]["ac"]),
            "Task review must cover every AC")
    root = Path(state["git"]["worktree"])
    verify_main_tip(state, root)
    require(unit_git.git(root, "merge-base", "--is-ancestor", task["parallel_head"], unit_git.head(root),
                         check=False).returncode == 0, "integrated Task commit no longer belongs to the main worktree")
    verdict = data.get("verdict")
    require(verdict in {"PASS", "CHANGES_REQUIRED"}, "invalid integrated Task review verdict")
    tests = test_records(data, task_evidence, integrated=True) if verdict == "PASS" else []
    record(task, state, [ref, *tests])
    chain = task.setdefault("building_chain", {})
    if not chain.get("implementation"):
        report = generated_report(path, state, task_id, "implementation", f"Task {task_id}\nStatus: DONE\nCommit: {task['parallel_head']}\nTDD Evidence: bound assignment receipts\n")
        chain["implementation"] = [report]
    elif chain.get("fix_rounds"):
        rounds = chain["fix_rounds"]
        if not rounds[-1].get("implementation"):
            report = generated_report(path, state, task_id, "repair-" + str(len(rounds)), f"Task {task_id} fix round {len(rounds)}\nCommit: {task['parallel_head']}\nTDD Evidence: bound assignment receipts\n")
            rounds[-1]["implementation"] = [report]
    if verdict == "CHANGES_REQUIRED":
        if task["fix_round"] >= 5:
            task["status"] = "user_decision_pending"
        else:
            chain.setdefault("fix_rounds", []).append({"findings": [ref]})
            task["fix_round"] += 1
            task["status"] = "fix_round_pending"
    else:
        # The legacy Building gate accepts the same immutable Task-level evidence.
        # Include all assignment and integration receipts once in that gate.
        reports = task.setdefault("review_reports", [])
        name = "review" if not reports else f"review-{len(reports) + 1:02d}"
        report = generated_report(path, state, task_id, name, f"Task {task_id}\nReviewed HEAD: {task['parallel_head']}\nVerdict: PASS\n")
        reports.append(report)
        populated = {ref["path"] for round in chain.get("fix_rounds", []) for values in round.values() for ref in values}
        chain["review"] = [report, *reports[:-1]] + [ref for ref in task["parallel_receipts"] if ref["path"] not in populated]
        task["status"] = "task_complete"
        history = task.setdefault("integrated_review_history", [])
        if not history and task.get("integrated_review"):
            previous, _ = runtime.read_json(task["integrated_review"]["path"])
            history.append({"review": task["integrated_review"], "head": previous["head"],
                            "tests": task["integrated_tests"]})
        history.append({"review": ref, "head": task["parallel_head"], "tests": tests})
        task["integrated_review"] = ref
        task["integrated_tests"] = tests
        state["evidence"].setdefault("task_complete", []).append(report)
    return {"task_id": task_id, "status": task["status"], "fix_round": task["fix_round"]}


def project(state):
    if all(state["tasks"].get(key, {}).get("status") == "task_complete"
           for key in state["spec_approval"]["task_specs"]):
        state["status"] = "task_complete"
    else:
        state["status"] = "building_incomplete"
    state["task_id"] = None
    state["fix_round"] = 0
    state["phase"] = "building"


def handle(args, state, path):
    require((state["status"] in {"building_incomplete", "task_complete"} or
             (args.action == "building-reopen" and state["status"] in {"final_review_pending", "building_audit_pending"}))
            and not state.get("runtime")
            and state.get("spec_approval") and state.get("git"),
            "parallel Building requires the approved Building scope")
    if args.action == "building-ready":
        return {**ready(state), "evidence_dir": str(evidence_dir(path, state))}
    if args.action == "building-dispatch":
        result = dispatch(state, path, args.value, args.evidence)
    elif args.action == "building-bind-agent":
        result = bind_agent(state, path, args.value, args.evidence)
    elif args.action == "building-abandon":
        result = abandon(state, path, args.value, args.evidence)
    elif args.action == "building-reopen":
        result = reopen(state, path, args.evidence)
    elif args.action == "building-collect":
        result = collect(state, path, args.value, args.evidence)
    elif args.action == "building-assignment-review":
        result = assignment_review(state, path, args.value, args.evidence)
    elif args.action == "building-integrate":
        result = integrate(state, path, args.value)
    else:
        result = task_review(state, path, args.value, args.evidence)
    project(state)
    return result


def verify_gate(state, data):
    validate(state)
    ledger = runtime.path_at(Path(state["git"]["worktree"]), data["ledger"]).read_text(encoding="utf-8")
    if state.get("parallel_building"):
        verify_main_tip(state, Path(state["git"]["worktree"]))
    for key, task in state["tasks"].items():
        if not task.get("parallel_base"):
            continue
        require(task["status"] == "task_complete", "parallel Task is not complete")
        match = re.search(r"(?m)^.*\bTask " + re.escape(key) +
                          r":\s*complete\s*\(commits\s+([0-9a-f]{7,64})\.\.([0-9a-f]{7,64}),\s*review clean\)", ledger)
        require(match and task["parallel_base"].startswith(match[1]) and task["parallel_head"].startswith(match[2]),
                "Building gate ledger differs from integrated parallel Task commits")


def verify_task_gate(state, task_id, task, root, base, head):
    validate(state)
    expected = state.get("parallel_building", {}).get("expected_head")
    require(expected and unit_git.git(root, "merge-base", "--is-ancestor", head, expected,
                                     check=False).returncode == 0, "parallel Task is outside expected integration HEAD")
    require(task["status"] == "task_complete" and base == task["parallel_base"] and head == task["parallel_head"],
            "parallel Task gate must match reviewed integrated commits")
    review, _ = runtime.read_json(task["integrated_review"]["path"])
    require(review["task_id"] == task_id and review["head"] == head and review["verdict"] == "PASS"
            and review["spec_sha256"] == task["task_spec_sha256"] and task["integrated_tests"],
            "integrated Task review or tests are missing")
    require(set(review["acs"]) == set(specs(state)[task_id]["ac"]), "parallel Task AC coverage changed")
    require(test_records(review, Path(task["integrated_review"]["path"]).parent, integrated=True)
            == task["integrated_tests"], "integrated Task test receipts changed")
    require(all(item["agent"] != review["reviewer"] for item in task["assignments"].values()),
            "integrated Task reviewer is not independent")
    for item in task["assignments"].values():
        verify_dispatch(state, item)
        if item.get("abandoned_worktree"):
            verify_abandoned_item(item, root)
            continue
        unit_git.verify_retired_assignment(root, item)
        verify_changed_files(root, item)
        implementation, _ = runtime.read_json(item["implementation"]["path"])
        fields = ("assignment_id", "agent", "task_id", "spec_sha256", "worktree", "base", "head", "acs")
        require(all(implementation.get(field) == item[field] for field in fields),
                "parallel implementation receipt binding changed")
        require(item["task_id"] == task_id and item["spec_sha256"] == task["task_spec_sha256"],
                "assignment evidence belongs to another Task")
        require(test_records(implementation, Path(item["evidence_dir"])) == item["test_refs"],
                "parallel assignment test receipts changed")
        if task_schema(state):
            actual, _ = runtime.read_json(item["agent_binding"]["path"])
            require(actual.get("assignment_id") == item["assignment_id"]
                    and actual.get("dispatch_agent") == item["dispatch_agent"] and actual.get("agent") == item["agent"],
                    "actual Agent dispatch binding changed")
        if item.get("review"):
            assignment_review, _ = runtime.read_json(item["review"]["path"])
            require(all(assignment_review.get(field) == item[field] for field in
                        ("assignment_id", "task_id", "spec_sha256", "head", "acs"))
                    and assignment_review.get("reviewer") == item["reviewer"] != item["agent"]
                    and assignment_review.get("verdict") in {"PASS", "CHANGES_REQUIRED"},
                    "parallel assignment review binding changed")
    for item in current_assignments(task):
        require(item["integrated"] and item["retired"] and item["head"] and item["test_refs"],
                "parallel assignment was not reviewed and integrated")
        require(item.get("deferred_task_review") or (item.get("review") and item["status"] == "approved"),
                "parallel assignment review is missing or not PASS")
        require(unit_git.git(root, "merge-base", "--is-ancestor", item["head"], head, check=False).returncode == 0,
                "reviewed assignment commit is not an ancestor of integrated Task HEAD")
    require(not any(not item.get("retired") for item in task["assignments"].values()),
            "parallel assignment worktree still active")


def retire_for_return(state, path):
    root = Path(state["git"]["worktree"])
    folder = worktree_folder(path, state)
    pending = [item for task in state["tasks"].values() for item in task.get("assignments", {}).values()
               if not item.get("retired")]
    require(not any(item["status"] == "implementing" for item in pending),
            "stop and reconcile active parallel Implementers before returning Proposal")
    for item in pending:
        unit_git.require_pristine_assignment_worktree(root, item["worktree"], item["head"], folder, item["branch"])
    for item in pending:
        unit_git.remove_pristine_assignment_worktree(root, item["worktree"], item["head"], folder, item["branch"])
        item["retired"] = True
