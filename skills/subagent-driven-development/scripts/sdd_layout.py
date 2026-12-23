"""Validate the structured Proposal and its Git-scoped Building evidence."""

import json
import os
from pathlib import Path, PurePosixPath
import re
import tempfile

from runtime_harness import graph_order, markdown_lines_outside_code, plan_ids
import sdd_unit_git as unit_git


MARKER = "- path_schema: 1"
FLOWCHART_HEADING = "## 执行流程图"
ENTRY_HEADER = "| 任务 ID | 主入口路径 | 变更（新增／既有／迁移） |"
RESULT_HEADER = "| 输出 ID | 输出名称 | 逻辑路径 | 内容与用途 | 生成阶段 | 验收依据 |"
TASK_HEADER = "| 任务 ID | Task MD | 目的与边界 | 前置任务／产物 | 相关 AC |"
AC_HEADER = "| AC ID（完整任务 ID + -ACNN） | 验收目标 | 可观察的成功条件 | 验证方式 | 验证阶段 | 当前状态 |"
STEPS_HEADER = "| 运行步骤 ID | 对应任务 | 前置步骤或节点 | 输入与输出 | 可并行步骤／互斥条件 | 完成检查 |"
NODES_HEADER = "| 节点 ID | 节点目的 | 包含的运行步骤 | 前置节点 | 阶段性成果与验收条件 | 用户授权范围 |"
BATCH_NODES_HEADER = ("| 节点 ID | 节点目的 | 建设批次 | 前置建设要求 | 包含的运行步骤 | "
                      "Runtime 前置节点 | 阶段性成果与验收条件 |")
AUDIT_HEADER = "| 任务 ID | 任务目的 | AC ID | 成功条件 | 完成情况与验证范围 |"
TASK_ID = r"T\d+(?:-EXT\d+)?"
SCRIPT_SUFFIXES = {
    ".awk", ".bash", ".bat", ".cmd", ".jl", ".m", ".ps1", ".py", ".pyw", ".r", ".rmd",
    ".sbatch", ".sh", ".sql", ".zsh", ".ipynb", ".pl", ".rb", ".js", ".ts",
    ".ado", ".c", ".cpp", ".do", ".f90", ".go", ".groovy", ".rs", ".sas", ".scala", ".sps",
}
ANCILLARY = {"config", "pytest", "smoke_test", "logs"}
RESERVED = re.compile(r"(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\..*)?", re.IGNORECASE)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def document_lines(content):
    return list(markdown_lines_outside_code(content.splitlines(), preserve_hidden_boundaries=True))


def section(content, heading):
    lines = document_lines(content)
    positions = [index for index, line in enumerate(lines) if line.strip() == heading]
    require(len(positions) == 1, f"expected one Markdown section {heading}")
    start = positions[0] + 1
    level = len(heading.split()[0])
    end = next((index for index in range(start, len(lines))
                if re.match(r" {0,3}#{1," + str(level) + r"}[ \t]", lines[index])), len(lines))
    return lines[start:end]


def path_schema(content):
    markers = [line.strip() for line in document_lines(content)
               if re.match(r"^\s*-\s+path_schema\s*[:：]", line)]
    if not markers:
        return 0
    require(len(markers) == 1 and markers[0] in {MARKER, "- path_schema: 2"}
            and markers[0] in section(content, "## 项目目录结构"),
            "Build Plan requires one '- path_schema: 1' or '- path_schema: 2' in 项目目录结构")
    return int(markers[0][-1])


def structured_plan(content):
    return bool(path_schema(content))

def split_row(line):
    return [cell.strip() for cell in re.split(r"(?<!\\)\|", line.strip()[1:-1])]


def table(content, heading, header, *, label=None, allow_empty=False, require_block_break=False):
    lines = section(content, heading)
    positions = [index for index, line in enumerate(lines) if line.strip() == header]
    label = label or heading
    require(len(positions) == 1, f"expected one {label} table with the approved header")
    if require_block_break:
        require(positions[0] == 0 or not lines[positions[0] - 1].strip(),
                f"{label} table must follow a blank line or the section heading")
    start = positions[0] + 1
    columns = len(split_row(header))
    body = []
    for line in lines[start:]:
        if not line.strip().startswith("|"):
            break
        require(line.strip().endswith("|"), f"invalid {label} row: {line}")
        cells = split_row(line)
        require(len(cells) == columns, f"invalid {label} row: {line}")
        body.append(cells)
    require(body and all(re.fullmatch(r":?-{3,}:?", cell) for cell in body[0]),
            f"invalid {label} table separator")
    require(allow_empty or len(body) > 1, f"missing {label} rows")
    return body[1:]


def unique(rows, label):
    mapping = {}
    for identifier, *values in rows:
        require(identifier and identifier not in mapping, f"empty or duplicate {label}: {identifier}")
        mapping[identifier] = values
    return mapping


def relative(value, label):
    path = PurePosixPath(value)
    require(path.as_posix() == value and path.parts and
            all(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", part)
                and not part.endswith(".") and not RESERVED.fullmatch(part) for part in path.parts),
            f"invalid {label}: {value}")
    return path


def in_build(path):
    return len(path.parts) >= 3 and path.parts[:2] == ("scripts", "build")


def no_path_collisions(paths, label):
    folded = [PurePosixPath(path.casefold()) for path in paths]
    path_set = set(folded)
    require(len(folded) == len(path_set) and not any(parent in path_set for path in folded for parent in path.parents),
            f"duplicate or overlapping {label}")


def field(lines, name):
    values = [match[1].strip() for line in lines if (match := re.fullmatch(
        r" {0,3}- " + re.escape(name) + r"：(.*)", line))]
    require(len(values) == 1 and values[0], f"Task MD must declare one nonempty {name}")
    return values[0]


def task_entry_paths(content):
    lines = section(content, "## 输入、脚本与输出")
    values = [match[1].strip() for line in lines if (match := re.fullmatch(r" {0,3}- 主入口路径：(.*)", line))]
    if values == ["无"]:
        return set()
    paths = []
    for value in values:
        match = re.fullmatch(r"\x60([^\x60]+)\x60", value)
        require(match, "Task MD main entry path must use backticks or declare 无")
        paths.append(relative(match[1], "main entry path").as_posix())
    require(paths, "Task MD requires a main entry path or 无")
    no_path_collisions(paths, "main entry path")
    return set(paths)


def task_spec_path(plan_path, link, unit):
    match = re.fullmatch(r"\[[^\[\]]+\]\(([^()]+)\)", link)
    require(match, f"expected a relative Task MD link: {link}")
    path = relative(match[1], "Task MD path")
    require(path.parts[0] == "tasks" and path.suffix == ".md", f"invalid Task MD path: {link}")
    task = plan_path.parent.joinpath(*path.parts)
    require(unit_git.inside(task, unit, "Task MD", unit_paths=True) == task and task.is_file(),
            f"Task MD must be an existing file without aliases: {task}")
    unit_git.reject_hardlink(task)
    return task


def product_dependencies(task_rows, outputs):
    """Resolve referenced products to their producer Task(s) using declared ACs."""
    ac_owners = {ac: task for task, values in task_rows.items() for ac in plan_ids(values[3])}
    referenced = set().union(*(plan_ids(values[2]) & outputs.keys() for values in task_rows.values()))
    products = {}
    for output in referenced:
        _, _, _, stage, criteria = outputs[output]
        stage = stage.strip("\x60")
        require(stage in {"Building", "Runtime"},
                f"dependent output {output} must specify Building or Runtime generation stage")
        refs = set(re.findall(r"(?<![\w-])T\d+(?:-EXT\d+)?-AC\d+(?![\w-])", criteria))
        require(refs and refs <= ac_owners.keys(),
                f"dependent output {output} must reference its producing Task AC IDs")
        products[output] = {"stage": stage, "owners": {ac_owners[ac] for ac in refs}}
    return products


def batch_plan(content):
    heading = "## 阶段性验收节点"
    if BATCH_NODES_HEADER not in {line.strip() for line in section(content, heading)}:
        return None
    rows = unique(table(content, heading, BATCH_NODES_HEADER), "Runtime node ID")
    step_rows = unique(table(content, "## Runtime 执行图", STEPS_HEADER), "Runtime step ID")
    task_rows = unique(table(content, "## 任务清单", TASK_HEADER), "task ID")
    steps = {key: {"task": task, "needs": plan_ids(needs)}
             for key, (task, needs, *_rest) in step_rows.items()}
    nodes = {}
    batches = {}
    for node, (_, batch, preparation, members, needs, _) in rows.items():
        batch = batch.strip("`")
        require(re.fullmatch(r"B[0-9]{2,}", batch) and int(batch[1:]) > 0,
                f"invalid Building batch ID for {node}: {batch}")
        if preparation in {"无", "—", "-", "none"}:
            build_needs = set()
        else:
            rule = re.fullmatch(r"(.+?)[ \t]*已验收(?:[。；;].*)?", preparation)
            require(rule, f"Building prerequisites for {node} must name accepted nodes")
            build_needs = plan_ids(rule[1])
            require(build_needs, f"Building prerequisites for {node} must name accepted nodes")
        nodes[node] = {"batch": batch, "build_needs": build_needs,
                       "needs": plan_ids(needs), "steps": plan_ids(members)}
        scope = batches.setdefault(batch, {"tasks": set(), "nodes": set(), "steps": set(), "needs": set()})
        scope["nodes"].add(node)
        scope["steps"].update(nodes[node]["steps"])
        scope["needs"].update(build_needs)
    batch_order = sorted(batches, key=lambda key: int(key[1:]))
    require(len({int(key[1:]) for key in batches}) == len(batches), "duplicate Building batch number")
    rank = {key: index for index, key in enumerate(batch_order)}
    step_nodes = {}
    for node, info in nodes.items():
        for step in info["steps"]:
            require(step in steps and step not in step_nodes, f"invalid or duplicate Runtime step {step}")
            step_nodes[step] = node
        for key, relation in (("build_needs", "<"), ("needs", "<=")):
            for prior in info[key]:
                require(prior in nodes, f"unknown prerequisite node {prior} for {node}")
                earlier = rank[nodes[prior]["batch"]]
                current = rank[info["batch"]]
                require(earlier < current or (relation == "<=" and earlier == current),
                        f"prerequisite node {prior} is not in an eligible batch for {node}")
    require(step_nodes.keys() == steps.keys(), "each Runtime step must belong to exactly one node")
    for step, info in steps.items():
        current = rank[nodes[step_nodes[step]]["batch"]]
        for key in info["needs"]:
            prior = step_nodes.get(key, key)
            require(prior in nodes and rank[nodes[prior]["batch"]] <= current,
                    f"Runtime step {step} depends on a later or unknown node: {key}")

    dependencies = {task: plan_ids(values[2]) & task_rows.keys() for task, values in task_rows.items()}
    # In the parallel schema, Building-produced artifacts also establish producer Task
    # dependencies. This matters for tasks that create artifacts without owning a Runtime step.
    if path_schema(content) == 2:
        products = product_dependencies(task_rows, unique(
            table(content, "### 拟得到的输出", RESULT_HEADER, allow_empty=True), "output ID"))
        for task, values in task_rows.items():
            for product in plan_ids(values[2]) & products.keys():
                if products[product]["stage"] == "Building":
                    dependencies[task].update(products[product]["owners"])
    graph_order({task: {"needs": sorted(needed)} for task, needed in dependencies.items()}, "task")
    assigned = set()
    for batch in batch_order:
        scope = batches[batch]
        owned = {steps[step]["task"] for step in scope["steps"]}
        require(owned <= task_rows.keys(), f"unknown Build Task in batch {batch}")
        require(not owned & assigned,
                f"Runtime steps owned by the same Build Task must share a Building batch: {batch}")
        pending = list(owned)
        while pending:
            task = pending.pop()
            if task not in assigned and task not in scope["tasks"]:
                scope["tasks"].add(task)
                pending.extend(dependencies[task])
        assigned.update(scope["tasks"])
    if len(batches) == 1:
        batches[batch_order[0]]["tasks"].update(task_rows)
    else:
        require(assigned == task_rows.keys(), "every Build Task must be linked to a Runtime step or task dependency")
    return {"nodes": nodes, "steps": steps, "batches": {key: batches[key] for key in batch_order}}


def verify_graph(content, tasks, layout):
    steps = unique(table(content, "## Runtime 执行图", STEPS_HEADER), "Runtime step ID")
    if layout is None:
        nodes = unique(table(content, "## 阶段性验收节点", NODES_HEADER), "Runtime node ID")
    else:
        nodes = {key: ("", "、".join(sorted(value["steps"])), "、".join(sorted(value["needs"])))
                 for key, value in layout["nodes"].items()}
    require(not steps.keys() & nodes.keys(), "Runtime step and node IDs must be disjoint")
    links = {}
    handled = set()
    for node, (_, members, needs, *_rest) in nodes.items():
        member_ids = plan_ids(members)
        dependencies = plan_ids(needs)
        require(re.fullmatch(r"N\d+", node) and member_ids and member_ids <= steps.keys()
                and not member_ids & handled and dependencies <= nodes.keys(), f"invalid Runtime node: {node}")
        handled.update(member_ids)
        links[node] = {"needs": sorted(member_ids | dependencies)}
    require(handled == steps.keys(), "each Runtime step must belong to exactly one node")
    for step, (task, needs, *_rest) in steps.items():
        dependencies = plan_ids(needs)
        require(task in tasks and dependencies <= steps.keys() | nodes.keys(), f"invalid Runtime step: {step}")
        links[step] = {"needs": sorted(dependencies)}
    graph_order(links, "Runtime")


def _logical_results(content):
    outputs = unique(table(content, "### 拟得到的输出", RESULT_HEADER, allow_empty=True), "output ID")
    output_paths = {}
    for output_id, (_, raw_path, *_) in outputs.items():
        path = relative(raw_path.strip("\x60"), "logical result path")
        require(len(path.parts) >= 3 and path.parts[0] == "results"
                and path.parts[1] in {"data", "plot", "smoke_test"}, f"invalid logical result path: {raw_path}")
        output_paths[output_id] = path.as_posix()
    no_path_collisions(list(output_paths.values()), "logical result path")
    return output_paths


def result_paths(content):
    return set(_logical_results(content).values())



def execution_graph(content):
    """Derive the complete execution DAG from the plan's structured tables."""
    tasks = unique(table(content, "## 任务清单", TASK_HEADER), "task ID")
    steps = unique(table(content, "## Runtime 执行图", STEPS_HEADER), "Runtime step ID")
    outputs = unique(table(content, "### 拟得到的输出", RESULT_HEADER, allow_empty=True), "output ID")
    layout = batch_plan(content)
    verify_graph(content, tasks, layout)
    if layout:
        nodes = layout["nodes"]
        batches = layout["batches"]
    else:
        rows = unique(table(content, "## 阶段性验收节点", NODES_HEADER), "Runtime node ID")
        nodes = {key: {"batch": "all", "build_needs": set(), "needs": plan_ids(values[2]),
                       "steps": plan_ids(values[1])} for key, values in rows.items()}
        batches = {"all": {"tasks": set(tasks), "nodes": set(nodes), "steps": set(steps), "needs": set()}}

    identifiers = [*tasks, *steps, *outputs, *nodes]
    require(len(set(identifiers)) == len(identifiers)
            and all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", key) for key in identifiers),
            "execution graph requires distinct, valid Task, step, node, and output IDs")
    graph = {}
    step_nodes = {step: node for node, info in nodes.items() for step in info["steps"]}
    prior_nodes = set()
    for batch, scope in batches.items():
        batch_gate = "building:" + batch
        for task in scope["tasks"]:
            needs = plan_ids(tasks[task][2])
            require(needs <= tasks.keys() | outputs.keys(), f"unknown task dependency for {task}")
            graph[task] = {"kind": "task", "batch": batch,
                           "needs": sorted(needs | scope["needs"] | prior_nodes)}
        graph[batch_gate] = {"kind": "building_gate", "batch": batch,
                             "needs": sorted(scope["tasks"] | scope["needs"] | prior_nodes)}
        for step in scope["steps"]:
            task, needs, *_ = steps[step]
            node = nodes[step_nodes[step]]
            graph[step] = {"kind": "step", "batch": batch, "task": task,
                           "needs": sorted(plan_ids(needs) | node["needs"] | {batch_gate})}
        for node in scope["nodes"]:
            info = nodes[node]
            graph[node] = {"kind": "node", "batch": batch,
                           "needs": sorted(info["steps"] | info["needs"])}
        prior_nodes.update(scope["nodes"])

    # For a Runtime product, the producer's relevant nodes must have been accepted.
    for output, product in product_dependencies(tasks, outputs).items():
        stage, owners = product["stage"], product["owners"]
        if stage == "Building":
            needs = owners
        else:
            producing_nodes = {owner: {step_nodes[step] for step, values in steps.items()
                                       if values[0] == owner} for owner in owners}
            require(all(producing_nodes.values()), f"Runtime output {output} has no producer Runtime node")
            needs = set().union(*producing_nodes.values())
        graph[output] = {"kind": "output", "stage": stage, "needs": sorted(needs)}

    graph_order(graph, "execution")
    return graph


def execution_mermaid(content):
    """Use validated identifiers in Mermaid syntax; ordering is deterministic."""
    graph = execution_graph(content)
    keys = graph_order(graph, "execution")
    symbols = {key: f"g{index}" for index, key in enumerate(keys)}
    labels = {"task": "Task", "step": "Runtime", "node": "验收", "output": "产物", "building_gate": "Building Audit"}
    task_rows = unique(table(content, "## 任务清单", TASK_HEADER), "task ID")
    node_header = (BATCH_NODES_HEADER if BATCH_NODES_HEADER in
                   {line.strip() for line in section(content, "## 阶段性验收节点")} else NODES_HEADER)
    node_rows = unique(table(content, "## 阶段性验收节点", node_header), "Runtime node ID")
    purposes = {**{key: values[1] for key, values in task_rows.items()},
                **{key: values[0] for key, values in node_rows.items()}}
    unsafe = str.maketrans({'"': '″', '<': '＜', '>': '＞', '&': '＆', chr(96): '＇'})

    def declaration(key, indent):
        info = graph[key]
        identifier = info.get("batch", "") if info["kind"] == "building_gate" else key
        stage = f' {info["stage"]}' if info["kind"] == "output" else ""
        identifier = "" if identifier == "all" else f" {identifier}"
        purpose = " ".join(purposes.get(key, "").split()).translate(unsafe)
        if len(purpose) > 64:
            purpose = purpose[:64] + "…"
        detail = f" · {purpose}" if purpose else ""
        return f'{indent}{symbols[key]}["{labels[info["kind"]]}{stage}{identifier}{detail}"]'

    lines = ["flowchart TD"]
    batches = list(dict.fromkeys(graph[key]["batch"] for key in keys if "batch" in graph[key]))
    for index, batch in enumerate(batches):
        title = f"建设批次 {batch}" if batch != "all" else "本轮建设及运行"
        lines.extend([f'    subgraph batch_{index}["{title}"]', "        direction TB"])
        lines.extend(declaration(key, "        ") for key in keys if graph[key].get("batch") == batch)
        lines.append("    end")
    lines.extend(declaration(key, "    ") for key in keys if "batch" not in graph[key])
    for key in keys:
        for dependency in graph[key]["needs"]:
            lines.append(f"    {symbols[dependency]} --> {symbols[key]}")
        if graph[key]["kind"] == "step":
            lines.append(f'    {symbols[graph[key]["task"]]} -. 对应 .-> {symbols[key]}')
    return "\n".join(lines)


def flowchart_span(content, *, required=True):
    lines = document_lines(content)
    positions = [index for index, line in enumerate(lines) if line.strip() == FLOWCHART_HEADING]
    require(len(positions) <= 1, f"expected one Markdown section {FLOWCHART_HEADING}")
    approval = next((index for index, line in enumerate(lines) if line.strip() == "## 批准"), None)
    milestones = next((index for index, line in enumerate(lines) if line.strip() == "## 阶段性验收节点"), None)
    require(approval is not None and milestones is not None and milestones < approval,
            "Build Plan is missing milestone or approval section")
    if not positions:
        require(not required, f"Build Plan requires {FLOWCHART_HEADING}; run proposal-flowchart")
        return approval, approval
    start = positions[0]
    require(milestones < start < approval, f"{FLOWCHART_HEADING} must follow milestones and precede approval")
    end = next((index for index in range(start + 1, len(lines))
                if re.match(r" {0,3}#{1,2}[ \t]", lines[index])), len(lines))
    return start, end


def flowchart_block(content):
    return f"{FLOWCHART_HEADING}\n\n" + "\x60\x60\x60mermaid\n" + execution_mermaid(content) + "\n\x60\x60\x60\n\n"


def verify_flowchart(content):
    start, end = flowchart_span(content)
    existing = "\n".join(content.splitlines()[start:end]).strip()
    require(existing == flowchart_block(content).strip(),
            f"{FLOWCHART_HEADING} differs from current structured dependencies; run proposal-flowchart")


def reject_live_bound_plan(plan, unit):
    worktrees = {*unit_git.registered_worktrees(unit), unit} if unit_git.root_repo(unit) else {unit}
    for checkout in worktrees:
        state = unit_git.state_path(checkout, plan)
        if not state.exists() and not state.is_symlink():
            continue
        require(state.is_file() and state.resolve() == state, f"invalid bound Proposal ledger: {state}")
        unit_git.reject_hardlink(state)
        data = json.loads(state.read_text(encoding="utf-8"))
        path = data.get("refs", {}).get("build_plan", {}).get("path")
        require(isinstance(path, str) and Path(path).is_absolute() and isinstance(data.get("status"), str),
                f"cannot identify bound Proposal in {state}")
        if Path(path).resolve() == plan:
            require(data["status"] == "proposal", "cannot regenerate a bound non-Proposal plan")


def generate_flowchart(plan_path):
    """Regenerate only the chart of a pending, non-live schema-2 Proposal."""
    unit = unit_git.plan_root(plan_path)
    plan = Path(plan_path).resolve(strict=True)
    unit_git.reject_hardlink(plan)
    original = plan.read_bytes()
    content = original.decode("utf-8")
    require(path_schema(content) == 2, "proposal-flowchart requires path_schema: 2")
    decisions = [match[1].strip() for line in section(content, "## 批准")
                 if (match := re.fullmatch(r" {0,3}- decision[ \t]*[:：](.*)", line))]
    require(decisions in (["pending"], ["pending（pending / approved / rejected）"]),
            "proposal-flowchart may modify only a pending draft")
    reject_live_bound_plan(plan, unit)
    proposal_layout(plan, verify_diagram=False)
    start, end = flowchart_span(content, required=False)
    lines = content.splitlines(keepends=True)
    newline = "\r\n" if "\r\n" in content else "\n"
    changed = "".join(lines[:start]) + flowchart_block(content).replace("\n", newline) + "".join(lines[end:])
    if changed != content:
        require(plan.read_bytes() == original, "Build Plan changed during diagram generation")
        reject_live_bound_plan(plan, unit)
        with tempfile.NamedTemporaryFile(mode="wb", dir=plan.parent, prefix=".flowchart-", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(changed.encode("utf-8"))
        try:
            require(plan.read_bytes() == original, "Build Plan changed during diagram generation")
            os.replace(temporary, plan)
        finally:
            temporary.unlink(missing_ok=True)
    return {"build_plan": str(plan), "layout": "valid", "path_schema": 2,
            "mermaid": execution_mermaid(changed)}


def proposal_layout(plan_path, *, validate_task=None, task_ids=None, verify_diagram=True):
    plan_path = Path(plan_path).resolve()
    content = plan_path.read_text(encoding="utf-8")
    require(structured_plan(content), "Build Plan requires path_schema: 1 or 2")
    unit = unit_git.plan_root(plan_path)
    tasks = unique(table(content, "## 任务清单", TASK_HEADER), "task ID")
    entries = {task_id: {} for task_id in tasks}
    for task_id, raw_path, status in table(content, "## 项目目录结构", ENTRY_HEADER):
        require(task_id in tasks, f"main entry assigned to unknown task: {task_id}")
        require(status in {"新增", "既有", "迁移", "无"}, f"invalid main entry change: {status}")
        if raw_path == status == "无":
            require(not entries[task_id], f"duplicate main entry declaration for {task_id}")
            entries[task_id][raw_path] = status
            continue
        path = relative(raw_path.strip("\x60"), "main entry path")
        require(status != "无" and (status == "既有" or in_build(path)),
                f"new or migrated main entry path must be inside scripts/build/: {raw_path}")
        require(path.as_posix() not in entries[task_id] and "无" not in entries[task_id],
                f"duplicate main entry declaration for {task_id}: {path}")
        entries[task_id][path.as_posix()] = status
    for task_id, paths in entries.items():
        require(paths, f"missing main entry declaration for {task_id}")
        paths.pop("无", None)
        no_path_collisions(list(paths), "main entry path")
    layout = batch_plan(content)
    scopes = (scope["tasks"] for scope in layout["batches"].values()) if layout else (tasks.keys(),)
    earlier_creations = set()
    declarations = {}
    for scope in scopes:
        scoped_entries = {}
        for task_id in sorted(scope):
            for path, status in entries[task_id].items():
                require(scoped_entries.setdefault(path, status) == status,
                        f"conflicting main entry change for {path} within the same Building scope")
        for path, status in scoped_entries.items():
            if status == "既有":
                existing = unit / path
                # A later scope can refer to an entry the earlier scope has yet to create.
                # The Building gate still verifies the active scope against its Git tree.
                require(unit_git.inside(existing, unit, "existing main entry", unit_paths=True) == existing
                        and (existing.is_file() or (path in earlier_creations and not existing.exists())),
                        f"existing main entry must be a regular file without aliases: {path}")
                if existing.is_file():
                    unit_git.reject_hardlink(existing)
        earlier_creations.update(path for path, status in scoped_entries.items() if status in {"新增", "迁移"})
        declarations.update(scoped_entries)
    no_path_collisions(list(declarations), "main entry path")
    if task_ids is not None:
        require(set(task_ids) <= tasks.keys(), "Building scope contains an unknown task")
        declarations = {}
        for task_id in task_ids:
            for path, status in entries[task_id].items():
                require(declarations.setdefault(path, status) == status, f"conflicting main entry change for {path}")

    outputs = _logical_results(content)

    expected = {}
    referenced_paths = set()
    for task_id, (link, _, needs, ac_ids) in tasks.items():
        require(re.fullmatch(TASK_ID, task_id), f"invalid task ID: {task_id}")
        path = task_spec_path(plan_path, link, unit)
        require(path not in referenced_paths, f"Task MD indexed more than once: {path}")
        referenced_paths.add(path)
        if validate_task is not None:
            validate_task(path)
        task_content = path.read_text(encoding="utf-8")
        details = document_lines(task_content)
        require(field(details, "任务 ID") == task_id
                and re.match(r"# Task " + re.escape(task_id) + r" · \S", task_content),
                f"Task MD identity differs from task index for {task_id}")
        require(task_entry_paths(task_content) == entries[task_id].keys(),
                f"main entry declaration differs between Build Plan and Task MD for {task_id}")
        criteria = unique(table(task_content, "## 验收与验证", AC_HEADER), "AC ID")
        require(all(re.fullmatch(re.escape(task_id) + r"-AC\d+", key) and values[1]
                    for key, values in criteria.items()) and plan_ids(ac_ids) == criteria.keys(),
                f"Build Plan AC index differs from Task MD for {task_id}")
        dependencies = plan_ids(needs)
        require(dependencies <= tasks.keys() | outputs.keys(), f"unknown task dependency for {task_id}")
        expected[task_id] = {"path": path, "purpose": field(details, "任务目的"),
                             "ac": {key: values[1] for key, values in criteria.items()}, "needs": dependencies & tasks.keys()}
        field(details, "任务边界与明确排除项")
    indexed_directory = plan_path.parent / "tasks"
    require(referenced_paths == set(indexed_directory.rglob("task-*.md")),
            "all Task MD files under specs/tasks must be indexed exactly once")
    graph_order({task: {"needs": sorted(spec["needs"])} for task, spec in expected.items()}, "task")
    verify_graph(content, tasks, layout)
    if path_schema(content) == 2 and verify_diagram:
        verify_flowchart(content)
    return expected, declarations


def task_expectations(plan_path):
    return proposal_layout(plan_path)[0]


def verify_acceptance_index(audit_text, plan_path, *, task_ids=None):
    tasks = task_expectations(plan_path)
    if task_ids is not None:
        tasks = {key: tasks[key] for key in task_ids}
    expected = {(task_id, ac_id): (task["purpose"], criterion)
                for task_id, task in tasks.items() for ac_id, criterion in task["ac"].items()}
    rows = table(audit_text, "## 6. 任务验收索引", AUDIT_HEADER, label="acceptance index", require_block_break=True)
    seen = set()
    for task_id, purpose, ac_id, criterion, status in rows:
        identity = (task_id, ac_id)
        require(identity in expected and identity not in seen and (purpose, criterion) == expected[identity]
                and status and status not in {"无", "—", "-", "待填写"},
                f"invalid acceptance index row: {task_id} / {ac_id}")
        seen.add(identity)
    require(seen == expected.keys(), "Building Audit acceptance index must cover every approved task and AC")


def git_tree(root, revision):
    tree = unit_git.git(root, "ls-tree", "-r", "-z", revision).stdout
    files = {}
    for value in tree.split("\0"):
        if value:
            metadata, path = value.split("\t", 1)
            mode, kind, object_id = metadata.split()
            files[path] = (mode, kind, object_id)
    return files


def looks_like_script(root, path, record):
    mode, kind, _ = record
    if kind != "blob":
        return False
    if PurePosixPath(path).suffix.casefold() in SCRIPT_SUFFIXES or mode == "100755":
        return True
    # Inspect only the opening bytes of extensionless files for a shebang.
    if PurePosixPath(path).suffix or mode != "100644":
        return False
    # The Building gate has already checked that the audited worktree is clean.
    with (Path(root) / path).open("rb") as stream:
        return stream.read(2) == b"#!"


def verify_entry_baseline(declarations, prior):
    for path, status in declarations.items():
        present = path in prior
        expected = "既有" if present else "新增或迁移"
        require(present == (status == "既有"),
                f"main entry differs from Building Git baseline: {path} (declared {status}, expected {expected})")
        if present:
            require(prior[path][0] in {"100644", "100755"},
                    f"existing main entry must be a regular file at the Building baseline: {path}")


def verify_building_entry_baseline(root, plan_path, baseline, *, task_ids):
    _, declarations = proposal_layout(plan_path, task_ids=task_ids)
    verify_entry_baseline(declarations, git_tree(root, baseline))


def verify_building_paths(root, plan_path, bases, head, *, task_ids=None):
    """Check the audited tree against the original scope of all completed tasks."""
    _, declarations = proposal_layout(plan_path, task_ids=task_ids)
    base_list = [bases] if isinstance(bases, str) else sorted(set(bases))
    require(base_list, "Building paths require an audited Git baseline")
    base = base_list[0] if len(base_list) == 1 else unit_git.git(root, "merge-base", "--octopus", *base_list).stdout.strip()
    prior = git_tree(root, base)
    current = git_tree(root, head)
    if task_ids is not None:
        _, all_entries = proposal_layout(plan_path)
        for path in all_entries.keys() - declarations.keys():
            require(prior.get(path) == current.get(path),
                    f"main entry changed outside the current Building batch: {path}")
    verify_entry_baseline(declarations, prior)
    for path, status in declarations.items():
        require(path in current and current[path][0] in {"100644", "100755"},
                f"approved main entry missing or not a regular file at audited HEAD: {path}")
        if status == "既有":
            require(in_build(PurePosixPath(path)) or prior[path] == current[path],
                    f"legacy main entry must remain unchanged outside scripts/build/: {path}")
    for path in current.keys() - prior.keys():
        if looks_like_script(root, path, current[path]):
            parts = PurePosixPath(path).parts
            require(len(parts) >= 3 and parts[0] == "scripts" and parts[1] in {"build", *ANCILLARY},
                    f"new analysis scripts belong in scripts/build/: {path}")
