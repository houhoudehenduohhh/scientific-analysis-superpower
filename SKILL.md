---
name: scientific-analysis-superpower
description: Route one scientific-analysis functional unit through Proposal, Building, independent audits, Runtime, and result delivery with user-approved scope, independent review gates, and automatic or manual execution modes.
---

# Scientific Analysis 总调度器

本文件只判定当前状态、调用下一个模块并守住门禁。阶段方法由链接的 Skill、`references/` 和 `templates/` 定义。`docs/` 只供人工审阅，不是执行依据。

## 每次启动先定位状态

1. 确定本次**一个最小功能单元**及用户当前目标。若路径未确定且无法从上下文得出，只询问必要的路径或范围。
2. 按用户目标和现有绑定定位本次 Proposal。前轮完成后开展独立补充研究时，走新一轮 Proposal。每个对话窗口同一时间只推进一个 Proposal 的写入。进入 Building 或 Runtime 前确认计划、绑定的 Git 工作树和 `state.json`，并用该绑定派发任务。恢复或返工时沿用原绑定。若有多轮且无法判断要继续哪一轮，只确认轮次。读取该轮 Build Plan、拟执行 Task MD 的批准身份及 Runtime 步骤／验收节点图；Git 代码提交和 SDD 账本；最新 Building Audit 的版本与用户裁决；当前执行模式、Proposal 授权、各节点的运行记录、`run_hash`、审计版本与用户裁决。只读取判断当前阶段所需的文件，不把历史报告的批准沿用到新版本。
3. 先检查最早未通过的门禁，再按下表选择**唯一当前阶段**。若记录冲突或缺失，停在该门禁补证据；用户说“继续”“运行”，或在一条消息里同时要求计划和执行，都不能代替初始授权。
4. 完成当前阶段后，依据 Harness 状态、审查结论与已批准执行模式决定下一步。manual 保留各人工门禁；auto 在当前 Proposal 授权内自动登记通过的审查与技术返工，持续推进到 Runtime Finish。阶段间进度使用简短 commentary，继续等待并回收已派发的子 Agent，核对 Harness 下一步。需改变获批方案、取得额外许可、用户暂停、返工耗尽或遇不可恢复阻塞时再交用户裁决。

Building 只能通过 SDD 入口完成。任何代码改动、编译检查或单次测试都不能单独标记为“Building 完成”。在路由到 Building Audit 前，必须存在当前计划的 SDD 账本、每个已执行任务的完整 ID、Task brief 快照、实现报告、提交范围、Task Review/Re-review 结论和整体 Review 证据。缺任一项就停留在 Building，继续调用 SDD。

进入 Building 后，按[前置与工作区规则](references/build-stage.md#前置与工作区)在获批功能单元内建立或复用独立 Git，记录基线和 SDD 工作区。Building 完成后按 [Build 门禁检查](references/build-gates.md)登记审计证据。

SDD 状态由 [Harness](references/sdd-harness.md) 管理。协调者依据 Harness 返回的就绪任务、合法动作和分派绑定，持续派发及回收可以同时进行的实现、测试和审查。每次分派必须有明确的 Proposal、Task、Spec、Agent、工作树与证据路径绑定；多个并行写入 Agent 使用独立登记的工作树。协调者在每个任务和每轮修复前后使用 `sdd-harness.py` 检查状态。提示词不能单独改变阶段状态。

到达 Runtime 交接后，按[运行规则](references/runtime-stage.md)调用同一个 Harness 的 Runtime 命令，从当前版本已接受的 Building Audit 和已登记的运行授权开始；根据合法就绪步骤并行运行，对各完成尝试及时派发独立步骤审查；auto 由 Harness 根据本轮 Proposal 授权登记，manual 取得独立用户裁决。节点审计和交付也由该入口推进。

状态必须按 Task 与其分派显式记录。实现 Agent 中断、失败或返回非 DONE 时，对应任务保持未完成；其依赖任务及当前范围 Final Review、Building Audit 和 Runtime 仍受门禁阻断。相互独立的就绪任务可以继续。Task Reviewer 缺失时任务不能完成，Final Review 缺失时不能生成正式 Building Audit。最终回复必须列出当前状态、账本、任务 ID、提交范围、Task Review、Final Review 和 Building Audit 证据状态。

Task Review 返回 `CHANGES_REQUIRED` 或存在 Critical/Important finding 时，对应任务进入修复循环“派发修复 Agent → 修复报告和测试证据 → 修复差异 → 独立 Re-review”。按 Harness 管理每个任务的五轮上限，受影响的依赖任务不得推进。独立就绪任务继续执行。当前范围的任务未全部验收集成前，禁止宣称 Building 完成、进入 Final Review、生成 Building Audit 或进入 Runtime。

## 阶段路由

| 当前证据 | 当前阶段 → 调用模块 | 本阶段产物与停止点 |
|---|---|---|
| 首次规划、规格缺失、尚待完成规格审查或裁决、补充分析或需实质修订科学方案/数据资格 | **Proposal** → [阶段规则](references/proposal-stage.md)；使用 [Build Plan](templates/build-plan.md) 和 [Task Spec](templates/task-spec.md) 模板，并通过 Harness 格式校验与 Proposal 独立规格审查 | 本轮 `specs/proposal-<序号>-<主题>/` 内的 Build Plan、Task MD 及 Harness 生成并校验的执行流程图；**停在 Spec Gate**，呈现实际流程图及默认 auto／可选 manual 后等待批准。 |
| 当前版本已通过格式校验和独立规格审查，但尚无用户批准 | **Spec Gate 等待** → 呈现本轮规格、未决事项与执行模式选项；若用户提出修改则返回 Proposal | 等待用户对最终版本及执行模式明确批准。 |
| 当前总览与拟执行任务已获批准；计划任务未完成，或审计要求修改代码 | **Building** → [科研边界](references/build-stage.md) → [subagent-driven-development](skills/subagent-driven-development/SKILL.md)；其中按任务调用 TDD、实现 Agent、独立 Task Reviewer 与修复复审 | 代码、测试、提交及任务审查证据。SDD 任务全完后按其流程衔接整体 Review；遇方案/计划实质变更或五轮后仍有实质缺陷则停下交用户裁决。 |
| 任务均完成，但当前提交尚无 Building Audit；或代码修复后旧报告已失效 | **Building Audit** → [SDD 最终 Review](skills/subagent-driven-development/references/final-review.md) → [Building Auditor Prompt](templates/building-auditor-prompt.md)；使用 [Building Audit 模板](templates/building-audit-report.md) | 先完成整体审查及最多一次实现缺陷修复与复审。计划正式运行时，按拟运行环境核实并审查 Runtime 合同，再将正式报告与合同登记到同一门禁；登记 Building Audit Gate，依执行模式取得用户接受或自动接受和运行授权。已完成的任务不重新派发。 |
| 当前 Building Audit 已生成，尚缺接受或运行授权 | **Building Audit Gate** → [运行规则](references/runtime-stage.md) | auto 对通过报告按授权登记并进入 Runtime，manual 呈现问题、限制与审计编号后等待用户裁决。需要修订规格或耗尽修复上限时交用户。 |
| Building Audit 已接受，且本次节点／步骤已获授权；该节点步骤尚未全通过 | **Runtime 步骤循环** → [运行规则](references/runtime-stage.md)、[事实记录](templates/runtime-report.md) 与 [自动步骤审查](templates/runtime-task-reviewer-prompt.md) | 按批准的无环步骤图执行、独立审查及最多五轮运行条件修复；未通过的步骤不解锁下游。需改代码或科学方案时分别返回 Building／Proposal。 |
| 已有独立步骤审查通过的成果，用户决定取消尚未启动的范围 | **Runtime 提前结案** → [裁决与验收](references/runtime-stage.md#提前结案) | 登记 `runtime-close-scope`，对保留节点做独立审计并按执行模式完成验收，然后交付并关闭本轮账本。 |
| 当前节点步骤均通过，尚无该节点正式审计 | **节点 Runtime Audit** → [审查规则](references/runtime-audit.md)、[独立 Reviewer](templates/runtime-auditor-prompt.md) 与 [报告模板](templates/runtime-audit-report.md) | 整体初审、最多一次允许范围内集中修复及复审后形成绑定节点 `run_hash` 的正式报告，在对话展示主要结果、结论及限制；按执行模式登记验收或返工。 |
| 当前节点正式审计已生成但尚未接受 | **节点审计门禁** → [Runtime Audit](references/runtime-audit.md) | auto 在授权内登记通过或技术返工，manual 等用户裁决。依赖节点只在本节点验收后解锁。 |
| 当前建设批次的节点均获接受，计划还有后续批次 | **下一建设批次** → [批次交接](references/sdd-harness.md#建设批次) | 先检查用户暂停指令、批准终点及返工裁决。auto 仅在 Harness 明示 `next_command: auto-advance` 时立即交接并继续 Building；manual 按批次取得新批准。 |
| 当前 Runtime 合同已登记，目标步骤属于该合同、依赖已满足，但尚未获运行授权 | **运行授权登记** → [Harness](references/sdd-harness.md#runtime-命令) | auto 由 Harness 登记授权，manual 等待用户批准。 |
| 全部计划节点已获接受，结果仍对应各节点的受审版本 | **Runtime Finish** → [交付规则](references/runtime-finish.md) 与 [交付模板](templates/runtime-finish-report.md) | 只整理已审结果、复现信息与解释限制；交付后完成本轮 Proposal。 |

SDD 在当前建设范围内的任务全部完成后执行整体 Review。初审及最多一次自动修复、复审属于 Building Audit 形成前的内部证据，不设正式 `audit_id`。含任务验收索引的正式报告写入获批功能单元根目录的 `audits/building/` 并登记后，manual 停在审计报告等待裁决，auto 按已批准范围进入后续阶段。已有正式 Building Audit 后的修复仍须遵守整体修复上限和返回路由。Runtime 尚未开始且需修订规格时，经用户裁决使用 [Harness](references/sdd-harness.md#runtime-命令)的 `building-return`，归档后回 Proposal 再重绑。会话中断时依据 SDD 账本恢复未完成的审查，不重做已完成任务。

## Auto 持续推进与恢复

- 先读绑定账本的 `status`。按 `next_allowed_actions` 主动执行、等待、回收、复核并重查状态。节点通过后继续本轮授权内的下一步。阶段进度仅用简短消息汇报。用户指定暂停、触达批准终点或确有阻断时才结束当前轮。
- 遇到 `next_command: auto-advance` 时立即执行 `python sdd-harness.py auto-advance <STATE>`，由 Harness 沿用原 Proposal 批准并进入下一批 Building。绑定成功立即查询 Building 的合法动作并派发就绪任务。新会话、压缩恢复和旧版已归档交接均先读 `status`；有自动交接命令就继续，无需用户重述批准消息。
- 批准范围以原回执绑定的完整计划、Task MD 和用户指定终点为准。当前 `spec_approval` 只列本批任务。Auto 默认到 Runtime Finish；用户明确指定的 `stop_after_node` 达到后停止，不自行扩大范围。
- 阻断时列出执行命令、实际错误、受影响对象和已完成证据。分别说明是规格实质变化、技术故障还是平台另需操作权限。只有授权范围变化或缺少必要用户裁决时申请相应决定。无法取得命令退出记录时说明未能核实原因，禁止推断用户只批准了首批。

## 执行模式与门禁

- **Spec Gate：**新 Proposal 默认 auto，用户可选择 manual；在规格批准时一并确认执行模式。auto 逐批审查全部 Task MD，取得用户对完整规格、范围及执行模式的一次明确批准。manual 按当前范围逐批批准。旧账本默认 manual。 已独立审查的新版获用户明确批准后自动换绑；旧周期回退和新版批准在同一确认中均已明确时，使用 [Proposal 联合授权](references/sdd-harness.md#proposal-联合授权)。
- **Building Audit Gate：**两种模式均要求正式报告和 Runtime 合同绑定当前审查版本。auto 由 Harness 根据 Proposal 授权接受 `PASS` 或 `PASS_WITH_NOTES`，登记运行授权。manual 等待用户接受本版报告及限制，再取得运行授权。
- **Runtime 节点门禁：**两种模式均要求当前节点独立审计。auto 对 `PASS` 或 `PASS_WITH_NOTES` 自动登记验收，技术缺陷按审查路由限额返工。manual 取得用户裁决。通过的节点才能归档发布并解锁后续节点。所有限制随最终交付说明提供。

auto 裁决由原始授权派生，记录 `decision_source: proposal_authorization` 和独立的证据身份。改变获批规格、扩大授权范围或取消未获准取消的任务仍需真实用户决策。

## 返工路由与总规则

同一未审计节点内，已通过独立步骤审查且仍有未启动步骤时，用户可以按[运行规则](references/runtime-stage.md)绑定通过步骤并退回 Proposal。

科学问题、源数据资格、概念算法或关键假设改变 → Proposal；代码偏离批准方案或需要工程改动 → Building，随后重新 Building Audit；运行环境、获准配置、缓存或可恢复失败且代码与方案仍适用 → Runtime。 已退回 Building 且确认仅需修改 Runtime 合同环境变量时，按 [Harness 环境修复路径](references/sdd-harness.md)复用原受审代码并重新审计合同。结果“不理想”按已批准的决策条件处理，Runtime Audit 区分证据缺陷与符合方案的结果。Runtime Report 只是事实记录，不等于 Runtime Audit。

只围绕一个功能单元工作。正式文档默认中文；`specs/`、`reports/`、`audits/` 只存 Markdown。一次性探查文件用毕删除；SDD 临时工作区留存供 Agent 复查与恢复。`scripts/profile_data.py` 是可选的只读数据概况工具，不能代替源数据资格和科学判断。每次回复说明**当前阶段、所用依据、产物、门禁状态、下一步模块**，不把测试通过或进程退出码当作科学结果可信的证明。
