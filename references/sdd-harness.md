# SDD Harness

SDD 的提示词负责说明任务，Harness 负责允许或阻止状态转移。每个 Build Plan 的临时区保存一个 `state.json`。协调者派发 Agent 前后都通过 `sdd-harness.py` 检查状态。 主状态保存 Proposal 阶段，任务与步骤的并行状态分别在 Building、Runtime 记录中投影。下图描述单个 Task 的状态和当前范围门禁，独立 Task 可以同时处于不同任务状态。

```text
building_incomplete → task_review_pending
task_review_pending → task_complete | fix_round_pending
fix_round_pending → re_review_pending | user_decision_pending
re_review_pending → task_complete | fix_round_pending | user_decision_pending
task_complete → task_review_pending | final_review_pending
final_review_pending → building_audit_pending
building_audit_pending → building_audit_gate
building_audit_gate → runtime_authorized
```

状态转移失败时，受影响任务保持当前状态；相互独立的就绪任务仍可推进。`CHANGES_REQUIRED` 在第五轮前只能进入 `fix_round_pending`。没有修复报告、测试证据和 Re-review，不能进入 `task_complete`。Final Review 必须登记当前 HEAD 的整体审查证据。整体审查为 `CHANGES_REQUIRED` 时，正式 Building Audit 只能登记为 `CHANGES_REQUIRED` 或 `BLOCKED`，提交用户裁决。整体审查已通过，正式 Building Audit 新发现的实现缺陷才适用下述 auto 正式审计技术返工。Runtime 需要整体审查和正式 Building Audit 均通过。

任务状态转移还检查证据角色：Implementer 完成报告必须包含 `Status: DONE` 或 `DONE_WITH_CONCERNS`、提交信息和 TDD 证据；Task Review 和 Re-review 必须包含精确的 `Verdict: PASS` 或 `Verdict: CHANGES_REQUIRED`。已绑定的报告不可修改，修复轮次必须创建新的不可变 Fix Report 和 Re-review 报告。

在注册或派发每个任务前，协调者必须运行：

```text
python skills/subagent-driven-development/scripts/sdd-harness.py verify-build-plan <state.json> --artifact <Build-Plan.md>
python skills/subagent-driven-development/scripts/sdd-harness.py verify-task-spec <state.json> --artifact <Task-Spec.md> --build-plan <Build-Plan.md>
```

这两个命令校验模板结构。布局不合格时停止 Proposal 交接或任务派发，内容审查和用户批准仍按阶段规则处理。

## Proposal 规格审查

对于新 `path_schema: 2` 计划，先调用 `proposal-flowchart <PLAN>`，由现有结构化表格生成 Build Plan 执行流程图。Harness 校验图与依赖一致后才允许独立规格审查、准备 Git 或初始化。每个建设范围的独立 Proposal Reviewer 可并行派发；最终用户批准覆盖所选执行模式要求的全部范围。


```text
python <Harness路径> proposal-review <PLAN> [<当前批次 ID>]
python <Harness路径> proposal-review <PLAN> [<当前批次 ID>] --evidence <review-result.json>
```

规格生成或实质修订后，调用第一条命令完成结构校验并取得下一步动作。分批计划传当前 `Bxx`，无分批计划省略该参数。Harness 返回 `dispatch_proposal_reviewer` 时，协调 Agent 本轮就按返回的提示词与推理强度派发独立 Reviewer 并等待结果。结果 JSON 含 `review_key`、实际 Reviewer 标识 `reviewer`、`verdict`、`blockers` 和 `questions`，用第二条命令登记。两组列表均为空时裁决为 `PASS`，否则为 `CHANGES_REQUIRED`。

`revise_proposal` 表示继续修订或向用户澄清。只有 `present_spec_gate` 才向用户申请批准。回执保存在功能单元的 `.tmp/sdd/proposal-reviews/<计划名>/`，绑定 Build Plan、当前范围和所含 Task MD。已审规格填写批准状态、批准人、批准时间和执行模式后仍可沿用规格审查回执。规格实质变更后须重新审查。首次 `prepare-git`、`init` 和后续 `proposal-rebind` 均核验当前版本的审查通过回执和用户批准来源。auto 的正常批次交接核对原全范围批准；科学规格修改须取得新用户批准。

## 并行 Building

新 schema 2 的 Task 在当前获批范围内通过以下机器入口推进；已初始化的历史串行任务可沿用旧状态。每个命令中的 STATE 是同一 Proposal 已绑定的 `state.json`。

| 命令 | 职责 |
|---|---|
| `building-ready STATE` | 返回当前 Task 状态、依赖、可调用动作、分派信息和本轮 evidence_dir |
| `building-dispatch STATE TASK --evidence REQUEST` | 按批准 AC、明确写入文件、分派 ID 与计划 Agent 建立独立登记工作树 |
| `building-bind-agent STATE ASSIGNMENT --evidence RECEIPT` | 将平台实际派发的 Agent 身份绑定到先前分派 |
| `building-collect STATE ASSIGNMENT --evidence REPORT` | 核对分派身份、工作树、Spec、BASE..HEAD、AC、写入范围和 RED/GREEN 测试回执 |
| `building-abandon STATE ASSIGNMENT --evidence RECEIPT` | 核实已停止或失败的实现 Agent，保全原工作树及证据，解除该分派的活动占用并按绑定关系重派 |
| `building-assignment-review STATE ASSIGNMENT --evidence REVIEW` | 对对应分支差异独立审查 |
| `building-integrate STATE TASK` | 集成已审分派提交，返回当前 Task 集成提交；无法完整安全集成时保留原主工作树 |
| `building-task-review STATE TASK --evidence REVIEW` | 核对完整 AC、集成测试和独立 Task 审查，登记完成或返工 |
| `building-reopen STATE --evidence REVIEW_RECEIPT` | 整体 Review 发现实现缺陷时，按当前已审 HEAD 和受影响 Task 明确登记一次整体返工，再从登记分派开始修复 |

根据 `building-ready` 的逐任务动作持续派发就绪任务。其中同一 Task 的独立分派可以并行，但有重叠写入范围的实现须按依赖顺序。派发结果指示该分派所需的工作树及专属证据目录，复审和返工仍绑定实际分派与提交。实现 Agent 不共享可写工作树。完成全部 Task 后衔接现有 Final Review、Building Audit 和 Runtime 合同门禁，不要求额外人工逐 Task 确认。

## 功能单元 Git 初始化

Proposal 校验本轮 Build Plan 并呈现其中的 `功能单元 Git 根目录`。获批后，协调者在获批功能单元下按本轮计划保存批准记录，例如 `.tmp/sdd/build_plan_p02/spec-approval-01.json`。批准 JSON 包含 `build_plan_sha256`、`task_specs`（完整任务 ID 到 SHA-256 的映射）、`approved_at`（含时区）、`user_message_ref`（真实用户批准消息）和 `execution_mode`（与 Build Plan 批准部分一致）。新 Proposal 的 Build Plan 默认显式声明 auto，用户可选择 manual；旧回执缺少模式字段时沿用 manual，以保留既有授权范围。
- manual 绑定当前范围 Task MD，分批计划写入 `batch_id`。后续批次或修订使用新的批准回执。
- auto 绑定完整计划和所有 Task MD 的最终 SHA-256；需逐一登记全部建设批次独立规格审查通过，也可按当前无分批计划的全范围审查登记。指定 `batch_id` 时须对应当前可进入的范围。Harness 保存原始批准证据为 `proposal_authorization`，每个建设范围使用获批的对应任务范围。旧计划和回执未声明模式时按 manual 处理。

Building 默认在获批功能单元上运行以下命令，其中 `WORKTREE` 就是获批目录：

```text
python <Harness路径> init <WORKTREE>/.tmp/sdd/<计划名>/state.json --build-plan <PLAN> --evidence <批准记录.json>
```

先用 `git worktree list` 检查此计划是否已有初始化状态。已有状态时按原路径恢复。用户明确批准隔离工作树和完整绝对路径后，在 Spec 批准 JSON 中登记 `worktree_path`。如需建立基线，用 `prepare-git <PLAN> --evidence <批准记录.json>`，然后在该路径准备同仓库的 Git 工作树。将 `init` 的状态路径指向该工作树下的 `.tmp/sdd/<计划名>/state.json`。若传入 `--worktree`，必须与批准路径一致。Build Plan、Task MD 和批准记录仍使用功能单元中的原文件。

同一个 worktree 一次只初始化一个未结束的 Proposal。若已有其他未结束账本，`init` 报告占用的计划、阶段和账本路径。并行 Proposal 各用获批的独立工作树。计划交付并达到 `runtime_finished` 后，同一工作树可用于后续串行执行。换窗口时使用 `resolve-workspace <PLAN> --worktree <WORKTREE>` 定位账本。在同一仓库选到另一棵工作树时，该命令会提示原账本路径。

这里的 `<计划名>` 是本轮 Build Plan 去掉 `.md` 的文件名。前一轮已完成且新一轮的规格已获批准时，用新计划、新批准记录和对应状态路径调用 `init`。同一计划内的返工或批次交接按现有流程重新绑定。

旧计划若已有 Harness 状态，且计划的路径和指纹与状态记录一致，可沿用原工作区续跑。首次初始化使用包含功能单元 Git 根目录的获批计划。

## 建设批次

新版「阶段性验收节点」表以 `B01`、`B02` 等编号标出建设批次。前置建设要求填写「无」或「N01、N02 已验收」，可接句号和定稿所需的说明。Runtime 前置节点依然决定运行顺序。每个直接负责 Runtime 步骤的 Build Task 归属一个批次，通用工程任务通过现有任务依赖纳入最早需要它的批次。

manual 分批计划的 Spec 批准 JSON 包含 `batch_id`，其 `task_specs` 绑定本批获批任务。auto 初始批准覆盖完整计划和全部定稿 Task MD，Harness 按当前批次派生对应范围。Building Audit 及 Runtime 合同只覆盖当前批次。manual 的后续批次 Task Spec 可先保持草案。

本批节点全部获验收且还有后续批次时，按执行模式交接。

- **auto**：`runtime-accept`、`runtime-status` 或 `status` 提示 `auto_handoff_pending` 或 `next_command: auto-advance` 时，直接调用 `python sdd-harness.py auto-advance <STATE>`。不传外部批准或指定目标。Harness 在同一账本锁内校验原始整轮授权、所有规格审查、已验收节点及上游产物、工作树和下一批 Git 入口基线，按计划顺序归档并绑定下一批。命令返回下一批、任务清单及合法动作，即刻继续 Building。当前 `spec_approval` 是整轮授权在当前批次的投影，回执中的起始批次不限制后续已批准任务。若新一批的任务或数据超出原范围，停下并保留原始校验错误。
- **恢复**：若中断时仍处于旧 `batch_complete_pending`，或完成归档后旧状态为 `proposal` 且 `status` 提供 `auto-advance`，使用同一命令恢复。已经到达 Building 时按当前合法动作继续。旧命令 `runtime-next-batch` 加 `proposal-rebind --build-plan <PLAN>` 仅供兼容。真正退回 Proposal 的方案修订必须遵守修订审批规则。
- **manual**：使用 `runtime-next-batch` 归档，取得下一批的独立批准后使用 `proposal-rebind --build-plan <PLAN> --evidence <批准记录.json>`。主动切换模式需要对应的新批准回执。每批独立保存 Building 证据、审计编号、运行合同和运行记录，核对已发布产物和历史审计后才可推进。
- **指定终点**：分批计划原始 auto 批准回执可登记用户明确要求的 `stop_after_node`（如 `N01`），默认完整交付。范围依次按建设批次及批次内节点表顺序确定，验收终点前的节点和终点自身仍需独立审计。仅允许符合依赖的前缀，同批后续步骤也不得启动。`auto_scope_reached` 表示阶段目标已达，汇报已验收成果和未执行范围，等待用户决定正式提前结案或修订范围。全计划已完成时仍走 Runtime Finish。用户明确要求修订范围时，以终点节点 ID 调用 `runtime-return`。裁决含 `decision_type: user_scope_change`、`route: Proposal`、终点审计的 `audit_id` 和 `scope_hash`、理由、全部保留节点验收后的新用户消息引用和裁决时间。修订范围须重新审查并批准。

## 正式审计与工作区

正式 Building Audit 和 Runtime Audit 使用 Build Plan 批准的功能单元 Git 根目录，分别直接写入 `audits/building/` 和 `audits/runtime/`。即使代码或测试在隔离的 worktree 中执行，正式报告也使用该固定位置。每次登记新报告用独立的新文件名。审查草稿、日志、账本、Runtime 事实报告和 JSON 回执留在执行工作树下的 SDD 工作区。

此前已登记的报告按原绝对路径和指纹复核。继续执行或恢复时保留原报告和已登记的引用。

### 临时文件与源码归档

用 `resolve-workspace <PLAN> --worktree <WORKTREE>` 取得当前 Proposal 已绑定的 SDD 工作区。返回的绝对路径是该工作树中 `.tmp/sdd/<计划名>/state.json` 的父目录。将一次性测量脚本、测试缓存和临时中间文件放在该目录的 `scratch/` 下。

归档前，从该绝对路径生成目的地，再用 `resolve-workspace <PLAN> --worktree <WORKTREE> --artifact <目标绝对路径>` 校验。校验通过后再移动或写入。对话目录、功能单元根目录和其他 Proposal 的工作区各有用途，临时归档统一以当前账本目录定位。

仅供复查的源码可保存在该账本目录的 `archive/` 下，例如以 `.py.txt`、`.ps1.txt` 保存，记录原文件名、指纹及关联证据。正式预检前清理用完的一次性脚本。Runtime 命令实际需要的脚本应纳入受审代码或通过合同绑定，Harness 仍会扫描 Git 忽略的未绑定代码。

## Runtime 命令

本地启动或传输失败后，若同次远端作业已经结束，先核实作业身份与全部合同产物。将原始远端凭据和回收产物保存在该运行工作区的 `recovery/<step_id>-rNN/`，保留原失败尝试目录。于 `evidence/` 写完成登记 JSON，字段为 `run_id`、`step_id`、原 `step_run_hash`、`code_commit`、`remote_job_id`、带时区的 `completed_at`、远端 `exit_code`、`remote_receipt` 及 `outputs`。前者用 `{path, sha256}`，后者将合同逻辑输出路径映射到同样的文件绑定。

独立 Reviewer 对回收结果重查全部 AC。沿用步骤审查字段，另填 `prior_review_sha256`（原步骤审查 JSON 指纹）及 `completion`（完成登记 JSON 路径），并在 Markdown 增加 `completion_sha256`。执行 `runtime-review-recovered` 后，按获批执行模式取得技术返工裁决，用 `runtime-return` 登记，继续引用原 `step_run_hash`，并写 `recovery_review_sha256`（补充复审 JSON 指纹）。Harness 保留两份审查和原失败事实，核对回收文件后按补充复审的路线退回。远端退出码为 0 且全部 AC 通过时，可登记 `verdict: PASS` 和 `route: null`。Reviewer 应用原请求核对同一远端作业、完成标记与产物，并在 Markdown 中写明 `remote_job_id`。Harness 将补充复审和回收产物绑定到原尝试，用于后续步骤、节点审计和验收发布。


旧版全链条报告与裁决留在原记录中。旧末审等待状态按实际节点验收状态判定下一步。`runtime-scope final_chain` 可作只读证据核对。

沿用同一 `state.json` 和 `sdd-harness.py`。命令表中的动作都使用 `python <Harness路径> <state.json> <命令>`。

新计划的合同、交接和运行回执保存在本次工作树的 `.tmp/sdd/<计划名>/runtime/<run_id>/evidence/`。Harness 写入的尝试与节点事实记录在同次运行的 `reports/`，独立步骤审查在 `reviews/`。旧运行按原绑定路径恢复。科学输入可使用方案已批准的外部路径，合同继续记录其身份和指纹。

新一轮 Proposal 使用功能单元内未用过的 `run_id`，因为正式产物在功能单元内按运行版本发布。新计划的运行输出先写入对应运行的 `attempts/`。节点获接受时，Harness 核验并发布到 `results/<data、plot 或 smoke_test>/<运行版本>/<逻辑路径>`，保留旧次结果。完成所有节点验收后直接进入 Runtime Finish。

| 命令 | 输入及职责 |
|---|---|
| `revise-building-audit --evidence <新报告.md> --artifact <Runtime合同.json>` | Runtime 未初始化时，用新审计版本登记已核实的合同。 |
| `runtime-init --artifact <合同.json> --evidence <Building接受记录.json>` | manual 从当前 Building Audit Gate 绑定审计、已批准版本、步骤图和运行合同。auto 可调用 `runtime-init`（或提供已绑定合同的 `--artifact`），由 Harness 派生 Building 接受回执。 |
| `runtime-authorize --evidence <运行授权.json>` | manual 登记用户运行授权。auto 调用 `runtime-authorize` 生成当前合同内未获授权或需新授权的步骤回执。均绑定对应审计与合同。 |
| `runtime-status` | 查询当前节点、步骤和已有证据。 |
| `runtime-run <step_id> --actor <执行者> [--evidence <重试记录.json>]` | 核对授权和依赖后运行指定步骤，记录本次尝试。 |
| `runtime-interrupt <step_id> --evidence <中断确认.json>` | 确认旧尝试的进程已停止后记录失败，交独立步骤审查。 |
| `runtime-review <step_id> --evidence <步骤审查.json>` | 绑定对本次尝试的独立审查和逐 AC 裁决。 |
| `runtime-review-recovered <step_id> --evidence <补充复审.json>` | 保留原失败事实和 Runtime 路由审查，绑定同次远端终态和回收产物，复审通过后继续节点内流程，复审发现阻断项时按裁决退回 Building 或 Proposal。 |
| `runtime-report <node_id>` | 生成并绑定当前节点的事实汇总，供独立审查使用。 |
| `runtime-scope <node_id>` | 生成当前审查范围的证据索引与哈希。 |
| `runtime-audit-repair <node_id> --evidence <初审返工.json>` | 正式审计登记前，按同一范围内的独立初审证据集中修复一次，重审受影响的步骤和节点。 |
| `runtime-audit <node_id> --evidence <审计登记.json>` | 绑定正式审计报告并按获批模式处理审计门禁。 |
| `runtime-accept <node_id> --evidence <用户接受.json>` | manual 登记具体报告版本的用户接受。auto 调用 `runtime-accept <node_id>` 由 Harness 派生接受回执，核对并保留 PASS_WITH_NOTES 的全部限制。 |
| `runtime-return <step_id或node_id> --evidence <返工裁决.json>` | 绑定当前步骤或正式审计的裁决，按受影响范围返工或交回上游。节点尚有未启动步骤且无正式审计时，可用已通过步骤的 `step_run_hash` 和独立用户裁决退回 Proposal。已审查失败的步骤可登记[用户规格变更裁决](#runtime-用户规格变更裁决)。 |
| `auto-advance` | auto 批次验收后自动归档并绑定下一批，沿用原批准，可恢复旧交接中断。 |
| `runtime-next-batch` | manual 归档本批并进入下一批 Proposal。保留旧版 auto 分步交接兼容入口。 |
| `building-return --evidence <返工裁决.json>` | Runtime 尚未开始时，经用户裁决将当前 Building 或 Building Audit 退回 Proposal；auto 亦可按下文正式审计技术返工接口返回 Building。 |
| `proposal-rebind --build-plan <修订的 Build Plan 路径> --evidence <新Spec批准.json>` | 新规格或 manual 换绑。既有 auto 两步交接可兼容省略回执，优先使用 `auto-advance`。 |
| `runtime-finish --artifact <交付说明.md>` | 复核所有节点的接受、证据和结果指纹，登记交付说明。 |

协调者负责从对话取得真实的用户批准和必要裁决、派发独立 Agent 并记录身份。Harness 校验提交给它的版本、范围、字段和证据；聊天用户与子 Agent 身份由调用方提供。auto 不需要在中途伪造用户消息；Harness 根据已绑定的原始 Proposal 授权生成裁决，记录 `decision_source: proposal_authorization`、本次机器裁决身份及授权来源。

auto 的技术返工使用 `runtime-return <step_id或node_id> --evidence <返工依据.json>`。JSON 填 `decision_source: proposal_authorization`、与当前独立审查一致的 `route: Building` 或 `route: Runtime`、`reason`，以及当前步骤的 `step_run_hash`（回收复审时另含 `recovery_review_sha256`）或正式节点的 `audit_id` 与 `scope_hash`。Runtime 节点内返工同时提供对应 `steps` 和 `changes`。Harness 生成机器裁决时间和授权绑定。步骤本身的 Runtime 技术重试继续走 `runtime-run --evidence <重试记录.json>`。同一执行范围的跨周期自动返工按五轮上限累计。返 Proposal 或临时取消未执行范围仍需真实用户裁决。

当前 Overall Review 为 PASS、正式 Building Audit 首次判定实现缺陷时，auto 可在本轮正式审计自动返工限额内调用 `building-return --evidence <返工依据.json>`，JSON 写 `decision_source: proposal_authorization`、`route: Building`、当前 `build_plan_sha256`、正式报告 `report_sha256` 和 `reason`。正式报告须声明 `return_stage: Building`。Harness 归档失败报告并恢复当前获批范围的 Building，正式 Building Audit 自动返工每个获批范围限一次，并计入五轮跨阶段累计上限。

若用户决定在 Runtime 启动前返回 Proposal（包括切换执行模式），使用 `building-return --evidence <返工裁决.json>`。裁决写 `route: Proposal`、当前 `build_plan_sha256`、`report_sha256`（已登记正式报告指纹，无报告填 null）、`reason`、`decided_at` 和真实的 `user_message_ref`。返回后须用新用户批准记录重绑规格；历史回执和证据保留。

合同记录 `run_id`、`code_root`、`code_commit`、`build_plan_sha256`、`task_specs`、`inputs`、`nodes` 和 `steps`。节点与步骤的 `needs` 从获批计划转录，步骤还绑定 `node`、`task_id`、`acs`、输入和输出、配置、命令参数数组以及 `resources.timeout_seconds`。新 path_schema: 2 合同必须设置正整数 `max_parallel_steps`；各步骤可用 `resources.mutex` 声明独占的共享资源名称。旧 path_schema: 1 或无路径 schema 合同继续兼容。当前 Runtime 命令按依赖选择可执行步骤；运行已登记的独立步骤时可同时调用多个 `runtime-run`，启动和完成事实登记持有短账本锁，实际计算期间释放锁。 `runtime-status` 返回 `parallel_actions`，使用 `dispatchable_steps` 按资源限制选择可同时启动的步骤，`active_steps` 和 `review_steps` 用于持续等待及独立审查。已批准并发额度之外的启动被拒绝。

步骤使用获批的可执行文件绝对路径和 `executable_sha256`。配置可为空，提供时将路径和 SHA-256 写入 `config`。命令参数用独立的 `{input:输入ID}`、`{output:逻辑路径}`、`{output-dir:results/data}`、`{upstream:步骤ID:逻辑路径}` 等参数引用受绑定文件。需要调用外部或未跟踪的脚本时，显式列入 `code_inputs` 并绑定内容。运行所需的环境变量从 `environment` 声明。为保持代码来源一致，运行工作树中的未跟踪代码文件也须纳入绑定或移出运行工作树。已验证的项目内 Python 环境按下文登记。

### API 凭据

需要认证的步骤在合同的 `steps.<步骤 ID>` 中登记变量名、用途和一个只读的认证探针。例如：

```json
{
  "credentials": {"API_TOKEN": "读取已批准服务的数据"},
  "credential_probe": ["scripts/build/fetch.py", "--check-auth"]
}
```

`credential_probe` 是正式步骤可执行文件之后的参数。探针使用步骤已绑定的代码、配置和运行环境，执行一次最小认证请求，只有认证成功才返回退出码 0。探针最多运行 30 秒，并受步骤超时的约束。登记通过的 Building Audit 前，Harness 必须通过所有已声明的探针。探针不得生成正式结果或发起批量请求。

由执行者通过本机凭据管理器或交互输入，把令牌加载到**实际调用 Harness 的进程环境**中。合同、`environment`、命令参数、配置和报告只写凭据引用。Harness 每次启动前只读取步骤声明的变量，缺值时拒绝启动。普通环境项不得与凭据同名。

带凭据的进程使用独立的子进程环境。Harness 丢弃其原始标准输出和错误输出，运行日志只记录凭据名称和输出被省略的事实。经审查的程序须避免把认证头、令牌、含令牌的 URL 或原始 HTTP 请求写进自有日志、结果和回执。可在结果中开放经过脱敏的状态、记录数和错误分类。

### 项目内 Python 虚拟环境

功能单元或执行工作树根目录可保留 Git 忽略的 `.venv/`。使用本地复制的 Python 解释器，例如 `python -m venv --copies .venv`，并关闭系统 site-packages。安装和核对依赖后，运行 `python <Harness路径> <state.json> python-environment-fingerprint --artifact <.venv绝对路径>`。将返回的 JSON 作为 Runtime 合同的 `python_environment`，至少一个获批步骤的 `command[0]` 使用其中的 `executable`，继续按原规则登记该可执行文件的 `executable_sha256`。环境登记不替代步骤的运行授权。

指纹覆盖环境内实际安装的文件与路径，以及 Windows 虚拟环境启动器使用的底层 Python 可执行文件和相邻 Python DLL。Harness 在合同登记、步骤运行前后和步骤通过审查前复验。依赖、配置或环境文件变化时，重新生成指纹并按原门禁登记修订后的合同。只对这一个登记环境单独处理工作树扫描，其他被 Git 忽略的代码仍照常检查。系统库和环境目录外的动态依赖仍按既有 `code_inputs` 和独立审计规则核对。

步骤环境由合同变量和 Harness 提供的固定平台变量组成。合同键名不区分大小写地禁止以下前缀：`PYTHON`、`LD_`、`DYLD_`、`R_`、`NODE_`、`PERL`、`RUBY`、`LUA_`、`DOTNET_`、`COMPLUS_`。禁止的完整键名为 `CLASSPATH`、`JAVA_HOME`、`JAVA_TOOL_OPTIONS`、`_JAVA_OPTIONS`、`JDK_JAVA_OPTIONS`、`BASH_ENV`、`ENV`、`ZDOTDIR`、`PSMODULEPATH`、`PATHEXT`、`SYSTEMROOT`、`WINDIR`。`PATH` 使用平台分隔符列出所需的绝对目录。每个目录至少包含一个通过 `code_inputs` 绑定 SHA-256 的可执行文件。声明的二进制必须是该 `PATH` 中首个同名可执行文件，Harness 在运行前重查其身份。审计应核对受审源码调用的所有子命令和相关运行库。Harness 信任受审程序，无法枚举它动态加载的所有依赖。

Building 收尾时核实正式运行位置的输入、环境与调用方式，审计覆盖实际版本化合同。用 `transition --to building_audit_gate --evidence <报告.md> --artifact <合同.json>` 登记通过报告。合同文件位于本轮 Runtime 的 `evidence/`，`gate` 和 `runtime-init` 复核同一合同。

若旧版本在未绑定合同的情况下已经登记，保留原报告。补齐合同后，为同一受审版本生成一份有新路径、新 `audit_id` 和 `parent_audit_id`（原审计编号）的修订报告。调用 `revise-building-audit`，再用独立的新回执路径登记 Building gate，保留旧报告、旧回执以及此前已绑定的合同文件。合同有变化时使用新文件路径。修订登记后按获批模式取得同一新报告版本的接受与运行授权。原代码审查记录可继续使用。已有明确合同指纹的旧版审计仍按其原记录核验。

manual Building 交接记录将 `audit_id`、`report_sha256`、`assessment`、代码与规格指纹、`contract_sha256`、`spec_approval_ref`、`report_presented_at`、`accepted_at`、`acceptance_ref` 和已接受限制关联起来。单独登记运行授权的 `audit_id`、`contract_sha256`、`authorized_at`、`user_message_ref`、`steps`。用户在看到当前 Building Audit 的对话验收摘要之后，可在一条消息中分别表达接受和运行授权。auto 由 Harness 生成对应记录，实际接受来源为 `proposal_authorization`。

步骤审查 JSON 使用 `step_run_hash`、`reviewer`、`verdict`、逐 AC 的 `acs`、`route`、`report`。正式审计登记使用 `scope_hash`、`auditor`、`assessment`、`report`、`report_sha256`、`limitations`、`route`；用户接受使用 `audit_id`、`scope_hash`、`accepted_at`、`user_message_ref`、`accepted_limitations`。成功裁决的 `route` 为 `null`。接受记录独立保留，登记后的审计 Markdown 保持原样。

正式审计尚待裁决时可查询状态和审查范围。通过针对当前审计且身份匹配的 `runtime-accept` 或 `runtime-return` 按模式登记裁决。另一独立节点即使已就绪也须等当前裁决。

Runtime 内返工记录绑定本次 `step_run_hash` 或审计 `scope_hash` 并写明原因和拟修复对象。manual 正式报告后的返工裁决包含 `decided_at`、`user_message_ref` 和适用的 `audit_id`；auto 裁决按前述机器回执接口生成。需要重跑受影响节点时，列出返工 `steps` 及受影响运行条件 `changes`。

上下游产物同时受损时，用最早受影响且已有正式审计的节点作为本次 `runtime-return` 的范围。在同一份 `artifact_loss` 清单中列明该范围及其受影响下游的已审损失，`steps` 列出这些产物的生产步骤。Harness 在归档前核对受影响范围和未变更证据。下游步骤仍须等上游新审计获接受，再按模式登记新的重跑授权。

返回 Building 或 Proposal 后，`state.json` 的 `building_history` 和 `runtime_history` 保留旧周期证据，新周期重新注册任务、累积任务修复轮次并生成 Building Audit。为新周期的账本、报告、合同、裁决、运行授权使用新路径，并采用新的 `audit_id` 和 `run_id`。返回 Building 时沿用现有已批准规格，以新提交经过 Building Audit 并按已获批执行模式登记新的接受与运行授权。
仅修复 Runtime 合同中步骤的环境变量时，可以使用原受审 HEAD 与已通过的 Task Review、Overall Review。若已退回 Building 且本周期尚未建立任务，调用 `reuse-building-review --artifact <新合同.json>`；Harness 核对原合同、已归档审计和新合同的差异，只允许更新 `run_id` 及步骤的 `environment`，并要求实际环境变量发生变化。通过后恢复原代码审查证据至 `building_audit_pending`。独立 Building Auditor 必须验证修复后的实际环境与合同、确认科学口径不变，生成新报告，填写 `repair_scope: runtime_environment` 和原 `parent_audit_id`，再登记新 gate 和运行授权。已经进入 Building Audit 的同 HEAD 环境修复也使用这个报告要求。涉及代码或其他合同字段变化仍走正常返工流程。

### Runtime 用户规格变更裁决

步骤已登记需修复或证据不足的独立审查，用户明确批准改变验收边界时，使用 `runtime-return <step_id> --evidence <裁决.json>`。裁决登记 `decision_type: user_spec_change`、`route: Proposal`、当前 `step_run_hash`、原步骤审查 JSON 回执的 `review_sha256`、具体更改原因 `reason`、本次批准消息 `user_message_ref` 和带时区的 `decided_at`。已有回收复审时，同时登记其 JSON 回执的 `recovery_review_sha256`。

Harness 验证当前尝试与审查身份、用户消息和时间顺序。节点已有正式审计、步骤已被重新打开或仍有活动尝试时，此裁决无法登记。退回时归档旧运行，原审查结论和产物供新版规格核验复用。普通失败继续按独立审查路由处理。新版规格须取得明确批准，再调用 `proposal-rebind`；若同一用户消息明确批准旧周期回退和已审新版，使用下述联合授权。

### 重新绑定 Proposal

返回 Proposal 时，Harness 先将已批准的 Build Plan 和 Task MD 快照写入 `<state.json 所在目录>/history/<旧周期 ID>/`。此后可在规范路径修订文档，使用 `status` 查看归档。用户批准修订版后，将文档的 `decision` 和 `approval_status` 更新为 `approved`，计算最终 SHA-256。`proposal-rebind` 接收 `build_plan_sha256`、`task_specs`（完整任务 ID 到 SHA-256 的映射）、`approved_at`（含时区的时间）和 `user_message_ref`（新版 Spec 批准消息。普通 Runtime 返回时须晚于返工裁决；联合授权按下述规则核对）。manual 分批计划须登记当前获批的 `batch_id`；重新选择 auto 时新批准 JSON 覆盖全范围 Task MD。换绑时以所选工作树当前 Git 提交为新一轮基线，只核对本轮获批任务的主入口标记。已有常规文件应标为「既有」，尚未纳入基线的入口按计划标为「新增」或「迁移」。正式通过的 Building Audit 登记前按同一基线复核。重绑定后逐个注册这些 Task MD 并走完整 Building 流程。新的 `runtime-init` 接受记录用 `spec_approval_ref` 引用本次批准消息，按新获批模式另行登记运行授权。

已开始但没有结束记录的尝试须先核对进程。确认已停后，用 `run_id`、`step_id`、`attempt`、`started_at`、`confirmed_not_running: true`、`operator`、`reason` 和 `observed_at` 登记中断。该尝试仍须经过独立步骤审查才可重试。


### Proposal 联合授权

普通返工保留两个裁决对象。已明确批准的新版 Spec 在 Harness 内完成换绑，无需另行确认绑定。旧周期尚待返回、且用户已经审阅通过独立规格审查的新版草案时，可以在同一次真实用户回复中明确批准「结束旧版并返回 Proposal」及「批准新版、按 auto 或 manual 执行」。

1. 暂存新版 Build Plan 与相对路径的 Task MD 于同一功能单元内的独立草案目录，保持旧版绑定路径及内容完整。按新版所选模式登记全部必需的独立 Proposal 审查 PASS，再请用户确认两个批准对象。
2. 存储新版 Spec 批准 JSON，明确填写 `execution_mode`、最终 Plan 与任务指纹、真实用户消息和时间。普通的 `building-return` 或 `runtime-return` 裁决仍绑定当前旧周期证据，并追加以下对象。两个裁决使用同一真实用户消息、同一批准时间，不另造消息身份。

```json
{
  "combined_spec_approval": {
    "draft_plan": "<独立暂存的新版 Build Plan 绝对路径>",
    "approval_receipt": {
      "path": "<新版 Spec 批准 JSON 绝对路径>",
      "sha256": "<该批准回执的 SHA-256>"
    }
  }
}
```

3. Harness 在旧周期回退前核验新版完整批准及独立审查。只允许批准时间晚于或等于已登记审查时间的确切新版，保留原回执并归档旧周期。 返回后 Harness 给出 `rebind_combined_proposal` 唯一下一动作，协调者直接执行换绑操作，无需再次询问。
4. 将暂存的已批准 Plan 和 Task MD 原样复制到原绑定的规范路径，不改内容，保留草案和独立审查回执直到换绑成功。使用同一新版批准 JSON 调用 `proposal-rebind --build-plan <规范 Plan> --evidence <批准 JSON>`。Harness 核对归档联合授权、版本、模式及审查指纹，并在内容完全相同时将原独立审查绑定到规范路径。已有新审查要求修改时暂停处理。
5. 只有上述精确绑定可以复用回退消息。草案实质修改、缺少有效独立审查、批准对象不清或回执不一致时，须按普通 Proposal 流程取得对应授权。普通回退仍要求新的新版批准消息。
