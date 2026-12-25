# Proposal 阶段规则

Proposal 负责讨论研究目标、源数据、边界和算法方向，并起草和审查当前版本的 Build Plan 与 Task MD。代码实现与正式运行在各自门禁通过后开始。

## 输出

```text
specs/
└── proposal-01-<主题>/
    ├── build_plan_p01.md
    └── tasks/
        └── task-01/
            └── task-01.md
```

新一轮直接在 `specs/` 下创建 `proposal-<序号>-<主题>/`。Build Plan 文件名用 `build_plan_p<序号>.md`，与本轮目录使用同一序号，并在功能单元内保持唯一。Harness 按该文件名定位 SDD 工作区。Task MD 放在本轮的 `tasks/` 下，由本轮计划用相对路径索引。

Build Plan 记录目标、源数据、算法概括、拟得到的输出、项目目录结构、任务清单、Runtime 执行图、阶段性验收节点和自动生成的执行流程图。Task MD 记录一个任务的目的、边界、输入、脚本、输出、验收条件、验证证据和上下游影响。

## 执行顺序

1. 确定一个最小功能单元，再按「Proposal 轮次与修订」确认本轮的规格写入位置。
2. 与用户讨论目标、源数据、边界、算法方向和输出。讨论 Runtime 并发时，核实实际执行环境及 CPU、内存、GPU、远端队列容量、步骤依赖和共享资源；确定适合本计划的并发额度与互斥条件。新 path_schema: 2 计划须在 Building 收尾的 Runtime 合同明确登记正整数 `max_parallel_steps`；步骤需要独占共享资源时声明 `resources.mutex`。
3. 按模板生成或更新 Build Plan，在「目标与边界」写明 `功能单元 Git 根目录` 的绝对路径。若用户给的是上层目录，定位本轮实际开发的子目录。
4. 按模板生成本轮 Task MD，并在 Build Plan 中索引。任务清单、Runtime 执行图和验收节点只登记本轮任务、步骤及节点。前轮 ID 用于追溯链接，跨轮产物在本轮作为输入说明。若承接前轮，在 Build Plan「目标与边界」汇总继承依据、本轮变化和重验范围。在关联 Task MD「上下游影响」链接具体的前轮 Proposal／Task、复用产物及对应验收记录，保留现有下游影响说明。复用前核对产物和验收状态，仍待验收的产物保持待验收。Building 收尾准备本轮 Runtime 合同时，把已验收并获准复用的前轮产物登记为合同输入，随合同一起接受 Building Audit。
5. 写完或修改任务、Runtime 及验收节点表后，先用 `proposal-flowchart <BUILD_PLAN>` 生成或更新「执行流程图」，并在提请批准时向用户呈现当前 Mermaid 图。图中包含批次、Task、Runtime 步骤、节点验收与前置产物的依赖关系。前置产物使用输出表中的 ID，输出表注明生成阶段（Building / Runtime）和生产该产物的 Task AC ID；当需要已有 Runtime 的产物时，消费 Task 必须处于生产节点获验收后的建设范围。图不能人工改写，表格实质变化必须重新生成。随后立即调用 Harness 的 [`proposal-review`](sdd-harness.md#proposal-规格审查)，一次校验 Build Plan、全部索引任务、AC、结构化路径和无环依赖图，并取得下一步动作。按「阶段性验收节点」表编写对应 Task Spec。后续实验依赖前期结果时，在计划和 Task MD 写明可据结果执行的决策条件、允许范围及必须返 Proposal 的情况。
6. 若返回 `dispatch_proposal_reviewer`，在同一轮派发未参与起草的子 Agent，无需用户提醒。auto 的全部独立建设范围可并行发起规格审查，分别回收并登记各自的 review_key。使用返回的提示词、`review_key`、Build Plan 和待批准的 Task MD，附用户已确认的决定。派发时省略 `model`，使用 Harness 返回的 `reasoning_effort`。将 Reviewer 的结论用 `proposal-review --evidence` 登记。
7. 若 Harness 返回 `revise_proposal`，按已明确的依据补齐规格。需由用户决定时，呈现具体问题、选项和取舍。将细化决定写回规格，重新校验，并在同一轮通过 Harness 派发复审。
8. 当前范围的独立规格审查通过、Harness 返回 `present_spec_gate` 后，向用户展示规格、版本、审查结论和拟使用 Git 路径，并明确本轮默认采用 `auto`，用户可选择 `manual`；与规格批准一并确认，无需单独询问默认选项。
   - `auto`：完整 Build Plan 和全部 Task MD 均须定稿，使用 `proposal-review` 逐一审查计划中的建设批次（无分批计划审查全范围）。所有范围返回 `present_spec_gate` 后，用户一次明确批准完整版本、允许的运行范围、执行环境及执行模式，批准本轮在已确定条件内自动推进与返工。
   - `manual`：按现行范围的 `present_spec_gate` 取得用户批准，后续批次可保留待定稿规格并在交接时另行批准。
   起草时在 Build Plan「批准」部分写入 `execution_mode: auto`，用户选择 manual 时更新为 manual。批准 JSON 必须登记对应模式。auto 默认推进至完整交付。如果用户明确要求只运行至某个验收节点，在原始批准回执中记录 `stop_after_node` 和该节点 ID，同时展示该终点包含的任务与运行范围。已批准全部节点时省略此项。后续同一 Proposal 默认沿用原执行模式。用户如需在当前执行中途切换，先在可合法返回的状态按 Harness 规则返回 Proposal；亦可在正常建设批次交接时重新选择并登记。切换模式须由用户明确批准新回执，绑定修订后的 Build Plan 和当前模式要求的 Task MD 范围。已登记的原授权与历史裁决保留，未经用户重新批准不得变更执行模式。更换获批 Git 路径属于计划实质变更，须重新批准。若同一功能单元的不同 Proposal 要并行进入 Building 或 Runtime，为每轮确认独立分支和工作树，将获批工作树的绝对路径登记为 `worktree_path`。草案阶段只规划执行位置。

## 路径及验收节点

- 在 Build Plan 的「项目目录结构」声明 `- path_schema: 2`，用主入口表为每个任务登记路径和新增、既有或迁移类型。每个 Task MD 用「主入口路径」字段写同样的路径。无主入口的任务也须明确声明。
- 新增或迁移的主入口及新增分析实现模块使用 `scripts/build/`。迁移时记录受影响的调用方。配置、pytest、冒烟入口与日志分别使用 `scripts/config/`、`scripts/pytest/`、`scripts/smoke_test/` 和 `scripts/logs/`。
- 在 Build Plan 的「拟得到的输出」表填 `results/data/`、`results/plot/` 或 `results/smoke_test/` 下的逻辑文件路径。把读者需要的分组和文件名写入路径。运行与执行轮次的标识由 Harness 登记。
- 所有节点各自通过节点审计。全部节点获接受后直接交付。
- 新计划的校验及初始化须通过结构化路径检查。已初始化且仍绑定同一批准版本的旧工作区可以恢复。历史 path_schema: 1 Plan 仅可沿用完全匹配当前规格指纹的已登记 PASS；重新登记不同审查、首次审查或规格实质修改都须采用 path_schema: 2，生成流程图后重新审查和批准。旧计划若尚未初始化，使用当前结构补齐并取得对应版本批准。

## 门禁

Build Plan 与当前模式要求的全部待批准 Task MD 须通过 Harness 格式校验和独立规格审查，再由用户批准该版本及执行模式。审查结论随版本呈现在对话中。草案修改后按受影响范围复审。Proposal 期间只读检查仓库状态，Git 初始化留在 Building。

## Proposal 轮次与修订

- 明确区分两项用户决定。退回 Proposal 是停止旧周期并允许修改方案；批准新版 Specs 是接受已独立审查的目标版本及执行模式，绑定是批准后的工具操作。用户已经明确要求修改旧方案时，先登记其回退决定，再审查新版并申请一次新版批准。不要把明确的新版批准误记为单纯回退决定，也不要再单独询问是否绑定已批准版本。
- 若旧周期仍待回退、独立 Reviewer 已通过单独暂存的新版草案，可在一次确认中明确呈现旧周期回退和新版 Spec 批准两个对象（含版本、范围和执行模式）。仅在用户一并批准后使用 [联合授权](sdd-harness.md#proposal-联合授权)，按 Harness 登记原周期回退并绑定同一已审版本。Specs 审查未通过或内容变化时，按正常 Proposal 流程处理。


- 本轮草案尚未批准且未被 Harness、审计或运行记录引用时，在原目录更新 Build Plan 和 Task MD，只保留一份待审版本。
- 在同一轮内实质修改研究目标、源数据资格、概念算法、统计方法、关键假设或结论边界时，返回 Proposal 并重新取得受影响范围的批准。已批准或被流程引用的版本先保留对应快照及引用。已绑定状态按现有流程登记返工。当前状态支持返回 Proposal 时，经用户批准新版后用 `proposal-rebind` 重新绑定。若当前门禁无法登记返回，保留原绑定并报告阻断。尚未绑定的批准版本保留原批准证据，新版批准后按正常入口初始化。仅修改代码实现时返回 Building。
- 前轮完成后开展可独立审批的补充研究时，新建下一轮 Proposal，延续功能单元的普通 Task 编号。前轮任务通过规格链接承接。恢复旧计划时按已绑定的路径和编号读取，包括历史 `-EXT` 任务。
