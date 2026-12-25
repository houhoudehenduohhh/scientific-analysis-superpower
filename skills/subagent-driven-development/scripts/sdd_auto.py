"""Immutable Proposal authorization and node-scoped derivation for auto mode."""

from pathlib import Path

import runtime_harness as runtime
import sdd_layout
import sdd_proposal_review as review
import sdd_unit_git as unit_git


def execution_mode(content):
    approval_section = "\n".join(sdd_layout.section(content, "## 批准"))
    value = runtime.markdown_value(approval_section, "execution_mode", default=None)
    runtime.require(value in {None, "manual", "auto"}, "Spec execution_mode must be auto or manual")
    runtime.require(runtime.markdown_value("\n".join(sdd_layout.document_lines(content)),
                                           "execution_mode", default=None) == value,
                    "execution_mode must be declared in Build Plan approval section")
    return value or "manual"


def is_auto(state):
    return ("proposal_authorization" in state
            or state.get("spec_approval", {}).get("execution_mode") == "auto")


def scope_tasks(layout, tasks, completed):
    if layout is None:
        runtime.require(not completed, "unscoped Proposal cannot inherit completed execution scopes")
        return None, tasks
    order = list(layout["batches"])
    runtime.require(order[:len(completed)] == list(completed) and len(completed) < len(order),
                    "Build Plan must preserve the completed Building batches in order")
    scope = order[len(completed)]
    return scope, {key: tasks[key] for key in sorted(layout["batches"][scope]["tasks"])}


def authorized_nodes(layout, approval, scope):
    """A user stop applies to the approved order, including siblings in the same batch."""
    if "stop_after_node" not in approval:
        return None
    stop = approval["stop_after_node"]
    runtime.require(layout and isinstance(stop, str) and stop in layout["nodes"],
                    "stop_after_node must name an approved acceptance node")
    nodes = layout["nodes"]
    batches = list(layout["batches"])
    boundary = nodes[stop]["batch"]
    runtime.require(scope in batches and batches.index(scope) <= batches.index(boundary),
                    "next batch exceeds approved stop_after_node")
    if scope != boundary:
        return None
    ordered = [node for node in nodes if nodes[node]["batch"] == scope]
    allowed = ordered[:ordered.index(stop) + 1]
    future = set(ordered) - set(allowed)
    future_steps = {step for node in future for step in nodes[node]["steps"]}
    for node in allowed:
        runtime.require(not (nodes[node]["needs"] & future) and all(
            not (layout["steps"][step]["needs"] & (future | future_steps))
            for step in nodes[node]["steps"]),
            "stop_after_node cannot exclude a prerequisite of an approved step")
    return allowed


def scoped_approval(approval, layout, scope, tasks):
    authorized_nodes(layout, approval, scope)
    result = {key: value for key, value in approval.items() if key not in {"node_id", "batch_id"}}
    result.update(task_specs={key: approval["task_specs"][key] for key in tasks},
                  decision_source="proposal_authorization")
    if layout:
        result[layout.get("scope_key", "batch_id")] = scope
    return result


def validate_full_approval(unit, plan, content, tasks, layout, approval, receipt):
    runtime.require(execution_mode(content) == "auto" and approval.get("execution_mode") == "auto",
                    "auto execution requires an explicit matching Proposal authorization")
    runtime.require(approval.get("decision_source") in {None, "user"},
                    "Proposal authorization must be a real user approval")
    runtime.require(approval.get("build_plan_sha256") == plan["sha256"],
                    "Spec approval Build Plan fingerprint differs")
    runtime.markdown_field(content, "decision", "approved")
    runtime.text(approval.get("user_message_ref"), "Spec approval user message reference")
    runtime.timestamp(approval.get("approved_at"))
    supplied = runtime.objects(approval.get("task_specs"), "Proposal authorization Task fingerprint mapping",
                               nonempty=True)
    expected = {key: runtime.digest_file(task["path"]) for key, task in tasks.items()}
    runtime.require(supplied == expected,
                    "auto Proposal authorization must bind exactly all indexed Task MD fingerprints")
    for key, task in tasks.items():
        runtime.markdown_field(task["path"].read_text(encoding="utf-8"), "approval_status", "approved")
    scope_keys = {"node_id", "batch_id"} & approval.keys()
    runtime.require(not scope_keys or (layout and scope_keys == {layout.get("scope_key", "batch_id")}
                    and approval[layout.get("scope_key", "batch_id")] in layout["batches"]),
                    "auto Proposal authorization has invalid execution scope")
    runtime.verify_file(receipt)
    unit_git.inside(receipt["path"], unit, "Proposal authorization receipt", unit_paths=True)
    unit_git.reject_hardlink(receipt["path"])

    if "stop_after_node" in approval:
        stop = approval["stop_after_node"]
        runtime.require(layout and isinstance(stop, str) and stop in layout["nodes"],
                        "stop_after_node must name an approved acceptance node")
        authorized_nodes(layout, approval, layout["nodes"][stop]["batch"])

    scopes = list(layout["batches"]) if layout else [None]
    reviews = []
    for scope in scopes:
        scoped_tasks = {key: tasks[key] for key in layout["batches"][scope]["tasks"]} if layout else tasks
        _, key, path = review.review_target(unit, plan["path"], scoped_tasks, scope)
        result = review.current_review(path, key)
        suffix = f" {scope}" if scope else ""
        runtime.require(result and result["verdict"] == "PASS",
                        f'auto Proposal requires passing review of every scope. Run proposal-review "{plan["path"]}"{suffix}')
        reviews.append(runtime.fingerprint(path))
    return {"approval": approval, "receipt": receipt, "reviews": reviews}


def derive_authorization(state, plan, *, require_current_scope=True):
    policy = state.get("proposal_authorization")
    runtime.require(isinstance(policy, dict), "missing original auto Proposal authorization")
    runtime.require(state["refs"]["spec_approval"] == policy.get("receipt"),
                    "auto Proposal authorization receipt differs from bound Spec approval")
    runtime.require(state["refs"]["build_plan"] == plan, "auto Proposal requires same approved Build Plan")
    runtime.verify_file(plan)
    runtime.verify_file(policy["receipt"])
    approval, receipt = runtime.read_json(policy["receipt"]["path"])
    runtime.require(approval == policy.get("approval") and receipt == policy["receipt"],
                    "auto Proposal authorization differs from original user receipt")
    plan_path = Path(plan["path"])
    unit = Path(state["git"]["unit_root"])
    runtime.require(unit_git.plan_root(plan_path) == unit, "auto Proposal functional unit differs")
    worktree = unit_git.approved_worktree(unit, approval, state["git"]["worktree"])
    runtime.require(worktree == Path(state["git"]["worktree"]), "auto Proposal worktree differs")
    content = plan_path.read_text(encoding="utf-8")
    tasks, _ = sdd_layout.proposal_layout(plan_path)
    layout = sdd_layout.batch_plan(content)
    verified = validate_full_approval(unit, plan, content, tasks, layout, approval, receipt)
    runtime.require(verified == policy, "auto Proposal authorization or bound independent reviews changed")
    completed = [runtime.execution_scope_id(run) for run in state.get("runtime_history", [])
                 if "batch_completed_at" in run]
    scope, scoped_tasks = scope_tasks(layout, tasks, completed)
    scoped = scoped_approval(approval, layout, scope, scoped_tasks)
    if require_current_scope:
        runtime.require(state.get("spec_approval") == scoped,
                        "current scoped approval differs from original auto Proposal authorization")
    return approval, scoped


def require_authorization(state):
    """Return the verified original, real user authorization for an active auto scope."""
    approval, _ = derive_authorization(state, state["refs"]["build_plan"])
    return approval
