"""Bind SDD execution to the Git root declared in an approved Build Plan."""

import json
import os
from pathlib import Path
import re
import stat
import subprocess


ROOT_LABEL = "功能单元 Git 根目录"
GIT_LOCAL_ENV = {
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_COMMON_DIR", "GIT_CONFIG",
    "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT", "GIT_DIR", "GIT_GRAFT_FILE",
    "GIT_IMPLICIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_INTERNAL_SUPER_PREFIX",
    "GIT_NO_REPLACE_OBJECTS", "GIT_OBJECT_DIRECTORY", "GIT_PREFIX",
    "GIT_QUARANTINE_PATH", "GIT_REPLACE_REF_BASE", "GIT_SHALLOW_FILE",
    "GIT_WORK_TREE",
}


def plan_root(plan_path, *, required=True):
    plan = Path(plan_path).resolve(strict=True)
    if Path(os.path.abspath(plan_path)) != plan:
        raise ValueError(f"Build Plan path must resolve without an alias: {plan}")
    text = plan.read_text(encoding="utf-8")
    fields = list(re.finditer(r"(?m)^[ \t]*-[ \t]*" + ROOT_LABEL + r"[ \t]*[:：][ \t]*([^\n]*)$", text))
    if not fields and not required:
        return None
    section = re.search(r"(?ms)^##[ \t]+目标与边界[ \t]*\n(.*?)(?=^#{1,2}[ \t]|\Z)", text)
    if len(fields) != 1 or not section or not section.start(1) <= fields[0].start() < section.end(1):
        raise ValueError(f"Build Plan must declare one {ROOT_LABEL} field in 目标与边界")
    value = re.fullmatch(r"`([^`]+)`", fields[0][1].strip())
    if not value:
        raise ValueError(f"{ROOT_LABEL} must be a backtick-delimited resolved absolute directory")
    candidate = Path(value[1])
    if not candidate.is_absolute() or not candidate.is_dir() or candidate != candidate.resolve():
        raise ValueError(f"{ROOT_LABEL} must be an existing resolved absolute directory: {candidate}")
    inside(plan, candidate, "Build Plan", unit_paths=True)
    return candidate.resolve()


def git(root, *args, check=True, input_text=None):
    env = {key: value for key, value in os.environ.items() if key.upper() not in GIT_LOCAL_ENV}
    result = subprocess.run(["git", "-C", str(root), *args], env=env, capture_output=True, input=input_text,
                            encoding="utf-8", errors="surrogateescape",
                            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    if check and result.returncode:
        raise ValueError(f"Git failed at {root}: {result.stderr.strip() or ' '.join(args)}")
    return result


def discover_worktree(directory):
    result = git(directory, "rev-parse", "--show-toplevel", check=False)
    if result.returncode:
        raise ValueError(f"cannot discover a Git worktree from {directory}: {result.stderr.strip()}")
    return Path(result.stdout.strip()).resolve()


def root_repo(root):
    if not (root / ".git").exists():
        return False
    discovered = discover_worktree(root)
    if discovered != root:
        raise ValueError(f"expected exact Git worktree root {root}; Git resolved {discovered}")
    return True


def common_dir(root):
    return Path(git(root, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()).resolve()


def standalone_repo(unit):
    if not root_repo(unit):
        return False
    metadata = unit / ".git"
    if not metadata.is_dir() or metadata.resolve() != metadata or common_dir(unit) != metadata:
        raise ValueError(f"approved functional-unit Git root must own its local .git directory: {unit}")
    return True


def check_parent_tracking(root):
    conflicts = []
    for parent in root.parents:
        if not root_repo(parent):
            continue
        pathspec = ":(literal)" + root.relative_to(parent).as_posix()
        indexed = git(parent, "ls-files", "--cached", "-z", "--", pathspec).stdout
        committed = ""
        if head(parent):
            committed = git(parent, "ls-tree", "-r", "--name-only", "-z", "HEAD", "--", pathspec).stdout
        conflicts.extend(f"{parent}: {path}" for path in sorted(set((indexed + committed).split("\0")) - {""}))
    if conflicts:
        raise ValueError("Parent Git tracks paths inside the functional-unit root. Resolve ownership manually:\n"
                         + "\n".join(conflicts))


def head(root):
    result = git(root, "rev-parse", "--verify", "--quiet", "HEAD", check=False)
    if result.returncode not in {0, 1}:
        raise ValueError(f"Unable to read Git HEAD at {root}: {result.stderr.strip()}")
    return result.stdout.strip()


def select_worktree(unit, supplied=None):
    if supplied is None:
        return unit
    worktree = Path(supplied).resolve(strict=True)
    if worktree == unit:
        return unit
    if worktree.is_dir() and standalone_repo(unit) and root_repo(worktree) and common_dir(unit) == common_dir(worktree):
        if worktree in registered_worktrees(unit):
            return worktree
    raise ValueError(f"worktree does not belong to approved functional-unit Git root {unit}: {worktree}")


def registered_worktrees(unit):
    records = git(unit, "worktree", "list", "--porcelain", "-z").stdout.split("\0")
    return [Path(entry[9:]).resolve() for entry in records if entry.startswith("worktree ")]


def approved_worktree(unit, approval, requested=None):
    approved = approval.get("worktree_path")
    if approved is None:
        if requested is not None and Path(requested).resolve() != unit:
            raise ValueError("linked worktree requires an approved worktree_path in the Spec receipt")
        return unit
    if not isinstance(approved, str) or not approved:
        raise ValueError("approved worktree_path must be an absolute canonical path")
    approved = Path(approved)
    if not approved.is_absolute() or approved != approved.resolve():
        raise ValueError("approved worktree_path must be an absolute canonical path")
    if requested is not None and Path(requested).resolve() != approved:
        raise ValueError("requested worktree differs from approved worktree_path")
    return select_worktree(unit, approved)


def check_other_workspace(unit, worktree, plan):
    if standalone_repo(unit):
        for checkout in registered_worktrees(unit):
            existing = state_path(checkout, plan)
            if checkout != worktree and (existing.exists() or existing.is_symlink()):
                raise ValueError(f"this plan already has an SDD state in another worktree; resume {existing}")


def check_worktree_occupancy(worktree, requested_state):
    conflicts = []
    for ledger in sorted((worktree / ".tmp" / "sdd").glob("*/state.json")):
        if ledger == requested_state:
            continue
        if ledger.resolve() != ledger or not ledger.is_file():
            raise ValueError(f"cannot verify worktree occupancy at {ledger}")
        reject_hardlink(ledger)
        try:
            state = json.loads(ledger.read_text(encoding="utf-8"))
            status = state["status"]
            if not isinstance(status, str) or not status:
                raise ValueError("invalid status")
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise ValueError(f"cannot verify worktree occupancy at {ledger}") from exc
        if status == "runtime_finished":
            continue
        refs = state.get("refs")
        plan = refs.get("build_plan") if isinstance(refs, dict) else None
        plan_path = plan.get("path") if isinstance(plan, dict) else None
        phase = state.get("phase") or "unknown"
        conflicts.append(f"{plan_path or ledger.parent.name} ({phase}/{status}), state {ledger}")
    if conflicts:
        details = "\n".join(conflicts)
        raise ValueError(f"worktree {worktree} is occupied by an unfinished Proposal. "
                         f"Resume that Proposal or use a separately approved worktree:\n{details}")


def prepare(unit, worktree):
    check_parent_tracking(unit)
    if worktree != unit:
        check_parent_tracking(worktree)
    if not standalone_repo(unit):
        git(unit, "init", "--quiet")
        if not standalone_repo(unit):
            raise ValueError(f"Git init did not create the exact approved repository at {unit}")
    if not head(unit):
        # Write the empty tree directly. The unit index stays untouched even
        # with files already staged, and update-ref accepts only an unborn HEAD.
        tree = git(unit, "mktree", input_text="").stdout.strip()
        baseline = git(unit, "-c", "commit.gpgsign=false", "commit-tree", tree,
                       "-m", "chore: establish SDD baseline").stdout.strip()
        result = git(unit, "update-ref", "HEAD", baseline, "0" * len(baseline), check=False)
        if result.returncode and not head(unit):
            raise ValueError(f"could not write the functional-unit baseline at {unit}: {result.stderr.strip()}")
    commit = head(worktree)
    if not commit:
        raise ValueError(f"functional-unit worktree requires a commit: {worktree}")
    return {"unit_root": str(unit), "worktree": str(worktree), "common_dir": str(common_dir(unit)),
            "baseline_commit": commit}


def workspace(worktree, plan):
    return worktree / ".tmp" / "sdd" / Path(plan).stem


def state_path(worktree, plan):
    return workspace(worktree, plan) / "state.json"


def verify_state_location(path, worktree, plan):
    expected = state_path(worktree, plan)
    inside(expected, worktree, "SDD state", unit_paths=True)
    if Path(os.path.abspath(path)) != expected or expected.resolve() != expected:
        raise ValueError(f"state must be at the functional-unit workspace: {expected}")
    for name in (".harness.lock", "events.jsonl", "analysis-state.json",
                 "building/manifest.json", "runtime/manifest.json"):
        sidecar = expected.parent / name
        if inside(sidecar, worktree, "SDD workspace path", unit_paths=True) != sidecar:
            raise ValueError(f"SDD workspace path resolves outside its declared location: {sidecar}")
    for name in (".harness.lock", "events.jsonl"):
        reject_hardlink(expected.parent / name)
    return expected


def reject_hardlink(path):
    try:
        metadata = Path(path).stat()
    except FileNotFoundError:
        return
    if stat.S_ISREG(metadata.st_mode) and metadata.st_nlink > 1:
        raise ValueError(f"SDD workspace file has multiple hard links: {path}")


def verify_binding(state, path):
    binding = state["git"]
    unit = Path(binding["unit_root"])
    worktree = select_worktree(unit, binding["worktree"])
    if not standalone_repo(unit) or common_dir(worktree) != Path(binding["common_dir"]) or not head(worktree):
        raise ValueError(f"functional-unit Git worktree changed: {worktree}")
    check_parent_tracking(unit)
    if worktree != unit:
        check_parent_tracking(worktree)
    verify_state_location(path, worktree, state["refs"]["build_plan"]["path"])
    return worktree


def inside(path, root, label, *, unit_paths=False):
    candidate = Path(path).resolve()
    if not candidate.is_relative_to(root):
        raise ValueError(f"{label} is outside {root}: {candidate}")
    if unit_paths and any((parent / ".git").exists() for parent in candidate.parents
                          if parent != root and parent.is_relative_to(root)):
        raise ValueError(f"{label} crosses a nested Git repository inside {root}: {candidate}")
    return candidate


def initialize_workspace(path):
    ignore = path.parent.parent / ".gitignore"
    if ignore.resolve() != ignore:
        raise ValueError(f"SDD workspace ignore path resolves outside its declared location: {ignore}")
    ignore.parent.mkdir(parents=True, exist_ok=True)
    try:
        with ignore.open("x", encoding="utf-8") as stream:
            stream.write("*\n")
    except FileExistsError:
        pass


def verify_assignment_worktree(main, supplied, folder, branch=None):
    main, folder, checkout = Path(main), Path(folder), Path(supplied)
    if (checkout.resolve() != checkout or not checkout.is_relative_to(folder)
            or len(checkout.relative_to(folder).parts) != 2
            or folder.resolve() != folder or not folder.is_relative_to(main)
            or checkout not in registered_worktrees(main)
            or discover_worktree(checkout) != checkout or common_dir(checkout) != common_dir(main)):
        raise ValueError("assignment worktree binding mismatch")
    if branch is not None and git(checkout, "symbolic-ref", "-q", "HEAD", check=False).stdout.strip() != branch:
        raise ValueError("assignment branch binding mismatch")
    return checkout


def assignment_branch(checkout, task, assignment):
    import hashlib
    return "refs/heads/sdd-parallel/" + hashlib.sha256(str(checkout).encode()).hexdigest()[:24] + "/" + task + "-" + assignment


def create_assignment_worktree(main, folder, task, assignment, base):
    folder = Path(folder)
    if folder.resolve() != folder or inside(folder, main, "parallel worktree root", unit_paths=True) != folder:
        raise ValueError("assignment worktree root is outside the approved workspace")
    checkout = folder / task / assignment
    if checkout.exists() or checkout.resolve() != checkout:
        raise ValueError("assignment worktree already exists or is redirected")
    checkout.parent.mkdir(parents=True, exist_ok=True)
    branch = assignment_branch(checkout, task, assignment)
    git(main, "worktree", "add", "--quiet", "-b", branch.removeprefix("refs/heads/"), str(checkout), base)
    return verify_assignment_worktree(main, checkout, folder, branch)


def require_pristine_assignment_worktree(main, supplied, commit, folder, branch=None):
    checkout = verify_assignment_worktree(main, supplied, folder, branch)
    if head(checkout) != commit or git(checkout, "status", "--porcelain", "--untracked-files=all", "--ignored=matching").stdout:
        raise ValueError("assignment worktree must be pristine before integration; preserve or remove only generated scratch files")
    return checkout


def remove_pristine_assignment_worktree(main, supplied, commit, folder, branch=None):
    checkout = require_pristine_assignment_worktree(main, supplied, commit, folder, branch)
    # The registered branch retains the reviewed commit even after the checkout retires.
    git(main, "worktree", "remove", str(checkout))

def verify_retired_assignment(main, item):
    checkout = Path(item["worktree"])
    if checkout.exists() or checkout.is_symlink() or checkout in registered_worktrees(main):
        raise ValueError("retired assignment worktree unexpectedly exists or remains registered")
    if git(main, "rev-parse", "--verify", item["branch"], check=False).stdout.strip() != item["head"]:
        raise ValueError("retired assignment branch binding mismatch")


def abandoned_assignment_path(worktree):
    path = Path(worktree)
    parts = list(path.parts)
    indices = [index for index, part in enumerate(parts) if part == "parallel-worktrees"]
    if len(indices) != 1 or len(parts) - indices[0] not in {3, 4}:
        raise ValueError("invalid registered parallel worktree archive path")
    parts[indices[0]] = "parallel-abandoned"
    return Path(*parts)


def move_abandoned_assignment(main, item, folder):
    old = Path(item["worktree"])
    target = abandoned_assignment_path(old)
    archive_folder = target.parent.parent
    if target.resolve() != target or inside(archive_folder, main, "abandoned assignment root", unit_paths=True) != archive_folder:
        raise ValueError("abandoned assignment archive escapes registered functional unit")
    if old.exists():
        verify_assignment_worktree(main, old, folder, item["branch"])
        if target.exists() or target.is_symlink():
            raise ValueError("abandoned assignment archive already exists")
        target.parent.mkdir(parents=True, exist_ok=True)
        git(main, "worktree", "move", str(old), str(target))
    else:
        if old in registered_worktrees(main):
            raise ValueError("assignment worktree disappeared without a registered move")
    return verify_assignment_worktree(main, target, archive_folder, item["branch"])


def abandoned_status(checkout):
    return git(checkout, "status", "--porcelain", "-z", "--untracked-files=all", "--ignored=matching").stdout
