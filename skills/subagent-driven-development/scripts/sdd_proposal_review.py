"""Record a version-bound Proposal review before the Spec Gate."""

import hashlib
import re
from pathlib import Path

import runtime_harness as runtime
import sdd_unit_git as unit_git


def reviewed_fingerprint(path, section, status_field, *, optional_fields=("approved_by", "approved_at")):
    content = Path(path).read_text(encoding="utf-8")
    heading = re.search(r"(?m)^## " + re.escape(section) + r"[ \t]*$", content)
    runtime.require(heading, f"missing approval section in {path}")
    start = heading.end()
    next_heading = re.search(r"(?m)^## ", content[start:])
    end = start + next_heading.start() if next_heading else len(content)
    # Consume the preceding newline so inserting an optional field leaves the same section content.
    optional_labels = "|".join(map(re.escape, optional_fields))
    optional_line = r"\n[ \t]*(?:-[ \t]+)?`?(?:" + optional_labels + r")`?[ \t]*[:：][^\n]*"
    approval = re.sub(optional_line, "", content[start:end])
    status_line = r"(?m)^(- " + re.escape(status_field) + r"[ \t]*[:：])[^\n]*$"
    approval = re.sub(status_line, r"\1", approval)
    return hashlib.sha256((content[:start] + approval + content[end:]).encode("utf-8")).hexdigest()


def review_target(unit, plan_path, tasks, scope):
    plan_path = Path(plan_path)
    target = {
        "build_plan": str(plan_path),
        "build_plan_sha256": reviewed_fingerprint(plan_path, "批准", "decision",
                                                  optional_fields=("approved_by", "approved_at", "execution_mode")),
        "tasks": {
            task_id: {
                "path": str(task["path"]),
                "sha256": reviewed_fingerprint(task["path"], "审批引用", "approval_status",
                                               optional_fields=("approved_by", "approved_at", "批准版本")),
            }
            for task_id, task in sorted(tasks.items())
        },
        "scope": scope,
    }
    key = runtime.digest_value(target)
    path = unit / ".tmp" / "sdd" / "proposal-reviews" / plan_path.stem / (key + ".json")
    runtime.require(unit_git.inside(path, unit, "Proposal review", unit_paths=True) == path,
                    "Proposal review path must be canonical")
    unit_git.reject_hardlink(path)
    return target, key, path


def checked_review(record, key):
    runtime.require(record.get("review_key") == key, "Proposal review does not match the current Spec version")
    runtime.text(record.get("reviewer"), "independent Proposal reviewer")
    verdict = record.get("verdict")
    runtime.require(verdict in {"PASS", "CHANGES_REQUIRED"}, "invalid Proposal review verdict")
    blockers = runtime.names(record.get("blockers"), "Proposal review blockers")
    questions = runtime.names(record.get("questions"), "Proposal review questions")
    runtime.require((verdict == "PASS") == (not blockers and not questions),
                    "Proposal review verdict must agree with its blockers and questions")
    return {
        "review_key": key, "reviewer": record["reviewer"], "verdict": verdict,
        "blockers": blockers, "questions": questions,
    }


def current_review(path, key):
    if not path.is_file():
        return None
    record, _ = runtime.read_json(str(path))
    result = checked_review(record, key)
    if "transferred_from" in record:
        runtime.verify_file(record["transferred_from"])
        source, _ = runtime.read_json(record["transferred_from"]["path"])
        original = checked_review(source, source["review_key"])
        runtime.require(result == {**original, "review_key": key},
                        "transferred Proposal review differs from the original independent review")
    return result
