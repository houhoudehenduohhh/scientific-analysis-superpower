# Runtime：正式运行

本阶段只执行已批准的科研功能单元，形成事实性的 Runtime Report；不自行审计结果或宣布结果可交付。

## 入口门禁

在**每次正式运行前**核对并记录：

1. 当前 Proposal 的 Build Plan 及拟执行步骤引用的 Task MD 已获批准，源数据身份、资格与目标输出仍适用；
2. 当前 Building Audit 的结论为 `PASS` 或 `PASS_WITH_NOTES`，报告和合同已在 Harness 登记。manual 取得用户对本版审计及限制的明确接受和具体步骤授权，auto 根据本轮 Proposal 授权由 Harness 生成相应接受与运行授权；
3. 待运行的代码提交与该 Building Audit 审查的 `HEAD` 一致；受审代码、依赖或会改变计算语义的配置若已变更，先返回 Building。本轮或同一工作树上已结案 Proposal 的 Building 工作树归档须保持原绑定与文件指纹，Runtime 不得引用其中输入、配置和代码；未登记的嵌套 Git 工作树阻断运行；
4. 实际输入与 Build Plan 和 Task MD 的批准身份、版本和资格相符；写入目录、命令及预计资源在获批范围内。

任一条件缺失、矛盾或无法核实，停止并报告缺口。有效授权必须由 Harness 按已批准执行模式及当前版本登记。auto 另核对原 Proposal 授权，manual 另核对后续用户裁决。

正式入口前必须逐项作阻塞式判断，任何一项为假或未知都不能启动命令：

```text
assert spec_plan_and_referenced_tasks_approved_for_current_versions
assert current_spec_plan_and_task_identities_match_building_audit
assert building_audit_status in {PASS, PASS_WITH_NOTES}
assert current_building_audit_acceptance_registered_under_approved_mode
assert accepted_audit_id == current_audit_id
assert run_authorization_bound_to_current_audit_and_contract
assert current_code_commit == audited_HEAD
assert actual_inputs_and_write_paths_match_approved_contract
assert requested_steps_within_current_harness_authorization
assert prerequisite_milestones_accepted_and_inputs_match_their_audited_hashes
assert no_unreviewed_upstream_output_is_used
```

## 运行与记录

执行前按 [Runtime Harness 命令](sdd-harness.md#runtime-命令)核对当前可执行范围。正式步骤从 `runtime-run` 启动，协调者使用返回的尝试身份派发独立审查，通过 `runtime-review` 登记裁决，并用 `runtime-report` 生成已核对的节点事实汇总。协调者产生的临时探查脚本、缓存和归档按[绑定账本的路径规则](sdd-harness.md#临时文件与源码归档)处理。

若派发 Runtime 执行子 Agent，在创建工具参数中省略 `model` 以继承当前对话模型，并显式传入 `reasoning_effort: low`。

需要 API 认证的步骤按[合同凭据字段](sdd-harness.md#api-凭据)从实际调用 Harness 的进程环境读取令牌。执行前确认凭据已加载，并保留正式 Audit 裁决与当前登记的步骤授权。

按批准的 Build Plan **Runtime 步骤图**执行，不把 Build Task 编号当作运行顺序。一个 Build Task 可对应发布、计算、回收等多个步骤；同一验收节点内，已满足前置条件且写入互不冲突的步骤可并行。只运行已登记授权的节点和步骤，auto 的范围受原始 Proposal 授权约束。每步完成后按 [自动步骤审查](../templates/runtime-task-reviewer-prompt.md)由未执行该步的 Reviewer 检查，审查通过才解锁其依赖步骤。
- `runtime-status` 的 `parallel_actions` 提供就绪步骤、活动尝试、待审查步骤、可修复步骤和待验收节点。其中 dispatchable_steps 是考虑当前容量和互斥后的无冲突候选组，available_slots 表示剩余合同额度。协调者按已登记授权和实际资源额度并发调用独立的 `runtime-run`（每个命令由一个执行者负责）。独立步骤完成即可派发 Reviewer。命令只在分派和登记证据期间占用账本锁，计算期间释放；每个尝试使用唯一输出目录和独立日志，并在重新取得账本锁后核对原分派及当前合同再写入完成事实。
- 新 path_schema: 2 计划的 Runtime 合同必须按获批环境、可用 CPU/内存/GPU/远端队列容量及步骤本身的资源需求明确设置正整数 `max_parallel_steps`，限制同时活动的步骤数。每一步的 `resources.mutex` 可声明需独占的共享资源名称列表，同一资源不可同时被多个活动步骤占用。旧 path_schema: 1 或无路径 schema 的历史合同可继续按既有授权恢复；合同中的上限和互斥约束由 Harness 强制检查。
- 正式节点 Audit 等待用户或自动裁决时暂停启动新步骤。已经启动的其它独立尝试可以完成、登记事实和提交独立步骤审查。回到 Building 或 Proposal 前须等待所有活动尝试结束或完成经核实的中断登记。Runtime 局部返工不得使仍在执行的受影响步骤及节点失效。


旧版已批准 Build Plan 若没有步骤图和验收节点，先在 Proposal 补齐并让用户批准受影响的计划；不得由 Agent 事后自定审计节点或把“运行至 Task N”直接解释成最终完成。

- 执行前固定本轮 `run_id`，核对输入版本、代码提交、配置、依赖/环境、随机种子（适用时）、命令和输出位置。大文件可使用已有稳定版本号或强校验和；仅用文件名、修改时间或行数时须声明指纹较弱。
- 使用批准的入口执行。运行日志、进程状态和恢复记录写 `scripts/logs/runtime/`，输入配置从 `scripts/config/` 或已批准路径读取。步骤产物先写 `.tmp/sdd/<plan-id>/runtime/<run_id>/attempts/<step_id>/rNN/`。同节点的下游步骤读取已通过步骤审查的暂存文件，跨节点步骤读取已接受节点的发布文件。
- 每次尝试记录开始/结束、退出码、失败与重试、实际资源和产物状态。只有获批准的运行参数范围内的环境、调度、缓存或可恢复故障可在 Runtime 内重试；不得在运行中静默改代码、换源数据或改统计口径。
- 逐项核对预期输出是否存在、是否完整以及适用的 schema、样本量、分母、缺失、数值边界和收敛/优化状态。检查结果是运行事实与异常线索，不代替独立审计。性能明显不满足获批规模时记录计时与资源证据，交后续分类；需要改代码则返回 Building。
- 为本次运行保存可追溯的清单：`run_id`、Building `audit_id`、Spec/Plan 指纹、按完整 ID 绑定的 Task MD 指纹、代码提交、输入身份与指纹、配置指纹、完整命令、环境、输出路径和每项结果的大小/摘要或其他明确的身份依据。对清单的稳定序列化内容计算 SHA-256 作为 `run_hash`；说明采用的序列化和摘要方法，避免把路径或时间戳伪称为内容校验。不同运行或变更后的产物不得共用同一 `run_hash`。

每步尝试记录 `step_id`、`attempt`、受审输入哈希、产物哈希与 `step_run_hash`；验收节点完成时，用固定排序的步骤哈希、上游已接受节点审计 ID、代码/Spec/Plan/Task MD/配置身份计算该节点的 `run_hash`。后续节点只引用已接受的上游身份，不改写旧节点的 `run_hash`。交付时由 Harness 核对所有已接受节点及其结果。

## 自动步骤审查与返工

- 每次运行尝试先写事实记录，再派独立步骤 Reviewer。Reviewer 对照该步所属 AC、上游身份、输出合同和实际证据给出通过／需修复／证据不足及返工判定卡；不能只凭退出码放行。
- 同一步最多五轮**修复后复审**，每轮保留原记录、修复、重跑和审查差异。只允许在已批准的环境、传输、缓存、可恢复状态或参数范围内自动重试；失败的步骤及其下游停止；仅需 Runtime 返工时，互不依赖的分支可继续。需要返回 Building、Proposal 或等待用户裁决时，停止新尝试，先回收已启动尝试。未完成的节点不生成通过的节点审计。
- 路由须同时核对拟修改对象与实际改动：只改获准运行条件留在 Runtime；源码、依赖或计算语义改变返回 Building，补回归测试及任务复审，新提交重新经过 Building Audit 并按获批执行模式登记裁决；源数据资格、目标量或科学算法改变返回 Proposal 并重批 Spec/Plan。根因不明先作限定诊断；五轮仍有实质问题或无法分类时停止受影响链并交用户裁决，不猜测路由。
  纯 Runtime 合同环境变量变更若需要重新登记合同，沿用原受审 Git HEAD；通过 [Harness](sdd-harness.md) 的 `reuse-building-review` 恢复原代码审查，对更新后的环境和合同重新完成独立 Building Audit 与对应模式的运行授权。不得为此制造空提交。
- 依据批准的依赖图列出受影响输出及下游。新尝试只使被改动影响的审计与产物失效；未受影响的上游可在身份和接口复核后复用。不得把旧运行产物静默接到新代码、输入或配置。

本地启动或传输失败后，若同次远端作业后来完成，使用[晚到回执与补充复审](sdd-harness.md#runtime-命令)绑定回收证据。远端成功且独立复审确认全部验收条件通过后，沿用原尝试继续后续步骤或节点审计。若独立复审确认代码或方案缺陷，auto 按审查路线自动返工 Building，manual 经用户裁决；改变已批准科学方案须返回 Proposal 取得新批准。原尝试及审查继续留档，同次作业的回收证据可直接用于返工。

需要回到 Building 时，通过 `runtime-return` 登记返工裁决。auto 在获批范围内用独立审查证明技术返工，按 Harness 自动执行接口登记；manual 取得用户新裁决。Harness 归档前一周期的步骤、审计和 Building 任务证据，新周期重走任务审查和 Building gate。用原获批规格重新注册任务，经新版本审查及按对应执行模式登记的接受和运行授权后再执行。auto 对同一执行范围的跨阶段自动返工累计最多五轮，重开周期不重置该上限。

当前节点符合本轮 Specs 已约定的实验决策条件时继续后续运行，条件要求用户决定或必须改变科学方案时返回 Proposal。当前批次节点均获接受且还有后续批次时，按 [建设批次交接](sdd-harness.md#建设批次) 保存原审计和已发布结果。auto 收到 `next_command: auto-advance` 后直接调用 `auto-advance <STATE>`，根据返回范围继续派发 Building。相同批准内的进展用简短消息报告；当前批次的 Task 清单不代表 Proposal 的全部授权范围。`auto_scope_reached` 表示已达用户指定终点，汇报结果及未启动步骤后暂停。manual 再定稿并单独批准下一批次。完整计划的节点均获接受后进入 Runtime Finish。

同一节点内已有步骤通过独立审查，但仍有步骤未启动时，用户可以明确要求退回 Proposal。此时用通过步骤的 `step_run_hash` 登记裁决。任何 Runtime 尝试仍在运行，或已有正式节点审计待裁决时，先按相应流程处理。

若步骤审查已登记为需修复或证据不足，而用户明确批准改变验收边界，可用 [Runtime 用户规格变更裁决](sdd-harness.md#runtime-用户规格变更裁决) 退回 Proposal。将原步骤审查和产物随旧周期保留。新版规格批准后，再按新版验收条件核对可复用的产物。

需要回到 Proposal 时，先登记 `runtime-return` 以保存旧规格快照和两阶段证据，再修订规范路径下的 Build Plan 与 Task MD。用户批准修订版后，用 [Harness 的 `proposal-rebind`](sdd-harness.md#runtime-命令) 绑定新规格并开始新 Building 周期。新审计与运行授权绑定新的合同和 `run_id`。

## 提前结案

已通过独立步骤审查的成果足以交付时，向用户列出拟保留结果、尚未启动的步骤以及拟取消的后续建设批次。取得用户单独、明确的取消裁决后，登记 `runtime-close-scope --evidence <裁决.json>`。裁决须包含当前 `contract_sha256`、保留步骤 ID 到通过审查的 `step_run_hash` 的映射 `passed_steps`、当前合同内全部未启动步骤 `cancelled_steps`、Build Plan 后续建设批次 `cancelled_scopes`（无则为 `[]`）、`reason`、`decided_at` 和 `user_message_ref`。

Harness 验证已启动的步骤均有通过证据。登记后锁定剩余执行和节点推进。独立 Runtime Audit 只审保留范围，在部分完成的节点说明取消步骤及其影响。按已批准执行模式完成保留节点验收后，Runtime Finish 只交付已验收成果，并在「结果局限」列出取消的步骤、整节点和后续范围 ID。正常结案后工作树可用于下一轮 Proposal。若审计要求调整代码或规格，使用现有回退门禁处理。

## 阶段产物与停止

采用当前路径约定的 Build Plan，其运行工作区为 `.tmp/sdd/<plan-id>/runtime/<run_id>/`。Harness 根据 [Runtime Report 模板](../templates/runtime-report.md)在其中的 `reports/` 记录每次尝试和节点事实，`reviews/` 保存独立步骤审查及技术初审，`evidence/` 保存合同、授权、审计裁决和发布绑定，`attempts/` 保留每次尝试的文件。早期已绑定运行继续使用原路径。`audits/runtime/` 根目录存放正式 Runtime Audit Markdown。功能单元根目录的 `reports/` 在 Runtime Finish 保存面向读者的交付说明。

当前获准验收节点的步骤完成后停止并进入[节点 Runtime Audit](runtime-audit.md)；未完成时保留事实和返工记录，按上方自动循环或返回阶段处理。正式节点审计登记后，auto 按授权接受 PASS 和 PASS_WITH_NOTES，保留限制并执行下一合法动作；manual 停在用户门禁。所有节点均获接受后才可 Runtime Finish。

任务按完整 Task ID 和 AC 绑定运行证据。复用产物前核对身份、接口和资格，并沿批准依赖图重验受影响输出。
