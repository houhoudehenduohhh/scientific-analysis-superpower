# Building 阶段：科研边界

本文件只说明原版 [subagent-driven-development](../skills/subagent-driven-development/SKILL.md) 在科研功能单元中的适用边界；任务派发、提示词、取证命令、返工及恢复仍由该 Skill 定义。

## 前置与工作区

- 本轮 Build Plan 与拟执行的 Task MD 已获用户明确批准，源数据身份及资格已确定。方案或数据口径发生实质变化时返回 Proposal；Build Plan 的实质变更先交用户确认。
- 从 Build Plan「目标与边界」读取获批的 `功能单元 Git 根目录`。Building 在该目录复用或建立独立仓库。上层仓库已跟踪该单元时，列出冲突并交用户处理；上层的 Git 历史和索引由用户管理，Agent 不得自行移动或备份上层 .git 来绕过冲突。
- 默认在获批功能单元根目录执行。已有 Harness 状态时续用已绑定工作树。同一计划的各批次、实现、审计和返工共用该工作树。并行推进不同 Proposal 时，按 Spec 批准回执在各自的工作树和分支上执行，并将对应工作树关联到该对话。首次进入或换窗口恢复时，用 `resolve-workspace` 核对计划与现有绑定。执行命令使用该工作树下的 `state.json`，可用 `--worktree` 显式校验。
- 使用 [Harness 的 Git 初始化命令](sdd-harness.md#功能单元-git-初始化)登记获批计划。新仓库建立空基线，需进入版本控制的文件按任务范围明确暂存。
- 在已确定的最小功能单元内核对 `specs/`、`scripts/`、`results/`、`reports/`、`audits/` 的职责边界；按已批准计划建立本阶段实际需要的 `scripts/build/`、`scripts/config/`、`scripts/pytest/`、`scripts/smoke_test/`、`scripts/logs/`、`results/smoke_test/`、`audits/building/`。`reports/` 与 `audits/` 只放 Markdown 正式文档，不为追求目录齐全创建空占位文件。
- 在有首个提交的 Git 工作树中执行。每个任务开始前记录 `BASE`，实现和修复各自提交，再以对应 `BASE..HEAD` 生成审查差异。派审前检查未提交改动，避免遗漏待审代码。提交只固定待审版本，不代表任务通过。
- `review-package` 要求工作树干净。冒烟产物应按项目约定明确纳入版本控制或排除在 Git 状态之外；报告仍记录输入、命令、产物路径与必要指纹，不能仅为通过干净检查而丢弃审计证据。
- 实现和审查使用获批准计划的单任务 brief、报告和差异；Task Reviewer 只获取该任务适用的输入、输出和验收条件。完整 Build Plan 与跨任务数据流留给最终 Reviewer。
- SDD 进度账本、brief、任务报告、审查包和冒烟证据放在当前 Proposal 绑定的工作区，也就是 `state.json` 所在目录。临时脚本、测试缓存和源码归档按[临时文件与源码归档](sdd-harness.md#临时文件与源码归档)选择路径。保留已登记的审查证据供后续复查。
- 整体复审后，Building Auditor 在正式报告第 6 节集中登记每项任务的目的、各 AC 成功条件、当前判定、已验证行为和未验证范围，并摘要记录影响 AC 的返工。技术任务报告和独立审查记录留在 SDD 临时工作区。
- 将新增主入口和实现模块写入 `scripts/build/`。Building gate 核对从受审基线到 HEAD 的 Git 树变化和拟新增路径。复用 scripts/build/ 之外的既有入口时，Git 内容与文件模式必须保持一致。功能单元冒烟结果使用 `results/smoke_test/`，必要时在本次结果目录附 `smoke-report.md`。运行日志使用 `scripts/logs/`。

## 测试与运行边界

- 按 SDD Implementer Prompt 中的 TDD 契约完成适用的行为测试。代码或行为变更必须记录 RED、GREEN 和必要的 REFACTOR 证据；配置、文档和生成文件可记录例外。期望值应来自独立依据；需要时使用手算夹具、性质测试、合成输入或获准的小规模真实样本。
- pytest 临时夹具用 pytest 自管目录。需要自定 `--basetemp` 时，放在当前计划 SDD 工作区下的独立测试目录。任务内执行定向测试，交付前执行适用的全套测试。完成本次获批建设范围的所有任务后执行适用的语法、导入、静态检查和最小入口冒烟测试，并记录命令、输出、输入身份和对应提交。
- Building 不对预定正式源数据运行主生产分析，也不产出正式科研结果。测试通过不等于科学结果可信。

## 返工与门禁

- 每个任务由独立 Reviewer 对契约符合性和代码质量作双重结论，Agent 在已批准计划内自动完成任务级修复及局部复审，不设置逐任务人工门禁。每任务最多五轮；仍有实质缺陷时暂停依赖任务，带完整证据交用户决定。非阻断问题如实列入最终报告。auto 随通过审计自动接受并保留限制，manual 等用户接受。
- 本次建设范围的全部任务结束后，按 [最终 Review 规则](../skills/subagent-driven-development/references/final-review.md)由一名独立 Reviewer 审查当前建设范围的整段代码变更；可修复的实现缺陷最多集中修复一次并局部复审。初审与复审先存 SDD 临时工作区；循环结束后才在获批功能单元根目录的 `audits/building/` 直接形成一份 [正式 Building Audit 报告](../templates/building-audit-report.md)，关联当前 Spec、Plan、代码提交、任务审查和验证证据。有正式运行步骤的节点在审计收尾前，按拟执行环境核实实际输入和依赖并准备 Runtime 合同，独立审计须覆盖合同。将通过报告及合同一起登记并完成 Building gate，在对话呈现实现结果、审查结论、未验证范围及 Runtime 授权事项，附正式报告入口。manual 随后停在用户裁决处。auto 对通过报告按 Proposal 授权登记并进入 Runtime，仍需改变规格或达到修复上限的缺陷交用户裁决。

- 新 path_schema: 2 计划的 Runtime 合同必须明确写正整数 `max_parallel_steps`，由获批执行环境中可用的 CPU、内存、GPU、远端队列额度和单个步骤的资源消耗共同确定；有共享写入位置或独占设备时在相应步骤的 `resources.mutex` 声明相同资源名称。Building Auditor 核对该并发额度和互斥设置适合实际环境。
- 需要 API 认证的步骤在 Runtime 合同中登记凭据名称与用途，并提供只读认证探针。Harness 在登记通过的 Building Audit 前用正式执行的启动机制验证探针，详见[合同凭据字段](sdd-harness.md#api-凭据)。


## 并行 Building（path_schema: 2）

新规范使用 `building-ready` 查询本轮所有 Task 的允许动作和阻断依赖，旧规范可继续串行恢复。简单 Task 只需一次分派；独立 AC 或互不冲突的模块可登记多个 Implementer。所有并发写入分派各自使用注册的任务工作树。

所有命令使用同一个主 Harness 状态文件。JSON 回执位于该状态目录的 `building/parallel-evidence/`。

| 命令 | 身份、证据与效果 |
|---|---|
| `building-dispatch STATE TASK --evidence REQUEST.json` | 请求包含唯一 `assignment_id`、协调者预分配的 `agent`、精确 `acs`、`write_paths`（相对文件路径）。Harness 创建注册工作树，返回 BASE、Spec 指纹和分派的证据目录。 |
| `building-bind-agent STATE ASSIGNMENT --evidence BIND.json` | 派发后，协调者根据平台返回身份登记 `assignment_id`、`dispatch_agent`、实际 `agent`。回执写入分派返回的 `evidence_dir`。 |
| `building-collect STATE ASSIGNMENT --evidence RESULT.json` | 回执包含 `assignment_id`、`agent`、`task_id`、`spec_sha256`、`worktree`、`base`、`head`、`acs`、`tests`，保存在该分派的 `evidence_dir`。校验实际 HEAD、祖先关系和改动文件范围。 |
| `building-assignment-review STATE ASSIGNMENT --evidence REVIEW.json` | 独立 Reviewer 审查 BASE..HEAD 和 TDD 证据；绑定分派、任务、Spec、`head`、`acs`、`reviewer`、`verdict`（PASS / CHANGES_REQUIRED），写入对应 `evidence_dir`。 |
| `building-integrate STATE TASK` | 确认完整 AC、复审与合并条件，在独立 Git 对象中构造集成结果；冲突阻断，不部分推进主工作树。干净子工作树安全移除，保留分支及受审提交。单分派 Task 可以将独立审查合并到集成 Task Review。 |
| `building-task-review STATE TASK --evidence REVIEW.json` | 独立 Task Reviewer 审核集成 HEAD、全部 AC、集成测试；回执位于 `building/parallel-evidence/tasks/<TASK>/`，绑定 `task_id`、`spec_sha256`、`head`、`reviewer`、`verdict`、`acs`、`tests`。PASS 才完成 Task。 |

每条测试记录包含 `phase`（red / green / integration / regression）、`command`、`exit_code`、`log`（path、sha256）。Implementer 提供 RED/GREEN 或明确的 `tdd_exception` 与 GREEN；集成 Task Review 需要 integration 成功。日志与该角色的回执存入指定证据目录，不能复用其他分派或角色的文件。

分派 Review 指出 CHANGES_REQUIRED 后另建修复分派，沿用原 AC 和写入范围，追加 `repair_of` 指向失败分派。集成 Task Review 不通过时，在当前主工作树提交基础上继续修复。每 Task 最多五轮。独立审查、修复回执和复审结果均保留，其他不依赖该任务的工作仍可推进。

Building gate 核对每个 Task 集成 BASE..HEAD、Spec、独立审查和测试证据；progress.md 保留既有格式。完整建设范围的 Final Review 与 Building Audit 继续执行。Harness 校验路径、受审提交及登记的 Agent 身份；直接文件访问权限由执行平台控制。


### 并行返工与中断恢复

- 仅当协调者确认 Implementer 已停止时，使用 `building-abandon STATE ASSIGNMENT --evidence ABANDON.json`。回执位于分派证据目录，精确填写 assignment_id、agent、task_id、spec_sha256、worktree、base、confirmed_inactive=true 和 reason。Harness 将原注册分支工作树完整移动至同功能单元的隔离归档，保存 HEAD、状态和文件指纹。脏文件和未受审提交保留，不进入新任务。随后从当前绑定主 HEAD 创建 `repair_of` 原分派的替代任务，计入修复额度。
- 集成前登记完整 merge intent（主 HEAD、合并提交、分派 HEAD 和待退役工作树）。如果中断发生在快进提交或工作树退役期间，重试同一 `building-integrate` 即可按意图复核合并父链与树内容并补齐退役证据。未绑定的主工作树提交不得成为新的开发或审计基线。
- Final Review 为 CHANGES_REQUIRED 时，可使用一次 `building-reopen STATE --evidence REQUEST.json`。请求包含 `tasks`（Review 明确指出的已完成 Task ID）及 `overall_review`（path、sha256，绑定当前主 HEAD）。Harness 将这些 Task 返回返工，保留已审证据，仍须走分派、集成测试和复审；重新完成后再执行 Final Review。修改后的代码不能绕过任务或整体审查。
