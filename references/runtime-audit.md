# Runtime Audit：独立结果审查

Runtime Report 是执行者的事实记录。本阶段由**一名未负责该次正式运行的独立 Reviewer** 审查运行及正式结果，形成可追溯的独立审查结论，接受来源由已批准执行模式决定。

Runtime 按 Build Plan 的验收节点开展独立审计。全部节点获接受后直接进入 Runtime Finish。节点内每步另有自动 Task Review，最多五轮修复复审。节点审计获接受后，后续步骤仍须登记运行授权。auto 的接受与运行授权由 Harness 根据 Proposal 授权生成，manual 由用户裁决。

## 审查输入与范围

对照批准、Building Audit 和运行清单，核对实际执行及复用结果引用的 Task MD 身份。变更使相关旧批准失效时，按依赖范围重审。

读取当前已批准的 Build Plan、Task MD、已接受的 Building Audit、运行工作区 `reports/` 中当前 Runtime Report、实际配置与日志、输入身份、正式结果和既往相关 Runtime Audit。审查范围以 `runtime-scope` 返回和 Manifest 绑定为准。用 [审查提示词](../templates/runtime-auditor-prompt.md) 和 [报告模板](../templates/runtime-audit-report.md)。Reviewer 只写审计报告。

节点审计先核对该节点全部步骤的独立审查、五轮内返工记录、逐 AC 状态、前置节点身份及跨任务交接。初审及最多一次针对已批准运行条件的集中修复与局部复审保存在运行工作区的 `reviews/`。代码或科学方案修复按返回阶段及其门禁处理。技术初审结束后形成正式节点报告并登记审计门禁。未关闭实质问题记 `CHANGES_REQUIRED` 或 `BLOCKED`。


至少核对：运行的 `run_hash`、代码提交、Building `audit_id`、实际输入、配置与输出清单能否一一对应；运行是否完整，有无失败、重试、旧缓存或混合版本；输出 schema、单位/分母、数量、缺失、数值界限及适用的诊断是否符合批准方案；结果解释是否超出 Build Plan 和 Task MD 的结论边界。只对适用项作判断，并明确未验证范围。进程退出码或 pytest 通过不能代替结果审计；结果出乎预期也不能自动认定为错误。

## 发现分类与返回

| 核实后的原因 | 返回路径 |
|---|---|
| 运行环境、获准参数范围内的配置、缓存、输入绑定或部分失败；代码与科学方案仍适用 | Runtime：修正条件、重新运行，形成新 `run_hash` 并再次审计。 |
| 算法转代码、接口、调度、性能或恢复逻辑需要代码改动 | Building：补测试并修复；新提交重过 Building Audit，获准后重跑。 |
| 源数据资格、目标量、统计方法、概念算法或结论边界需要改变 | Proposal：修订 Build Plan 和受影响 Task MD，重新获批后再推进。 |
| 结果符合方案、证据完整，虽不理想但没有已证实缺陷 | 明确限制或解释边界，可提出新的 Proposal；不为迎合预期静默改分析。 |

重大未证实问题记为 `BLOCKED` 或 `CHANGES_REQUIRED`，不得用“以后再看”放行；非阻断限制列入 `PASS_WITH_NOTES`。auto 接受全部限制并保留至交付报告，manual 由用户裁决。审计建议与已核实的技术修复方向按 `finding_id` 逐条关联；auto 按已批准范围和返工上限登记执行，涉及规格变更的建议须取得用户批准。

## 产物与门禁

用 Harness `runtime-scope` 取得当前节点 的审查范围及哈希。独立审查完毕后用 `runtime-audit` 登记正式报告。auto 调用不带人工回执的 `runtime-accept <node_id>` 登记当前通过版本的接受记录；manual 用户看过验收摘要后取得明确裁决，通过 `runtime-accept --evidence` 登记。详见 [Runtime Harness 命令](sdd-harness.md#runtime-命令)。

在获批功能单元根目录的 `audits/runtime/` 直接生成与节点 `run_hash` 绑定的 Markdown 报告，例如 `audits/runtime/runtime_audit_<node>_<sequence>_<date>.md`。标明 `audit_scope: milestone`、节点与步骤集合、完整 `runtime_audit_id`、上游审计 ID、获批规格版本、发现与返回阶段、审查结论和 `audit_user_decision: pending`。完整范围和报告文件指纹登记到运行工作区的审计 JSON，由 Harness 接入现有 Manifest。多轮审计用序号和日期区分；旧报告保留，不能把新运行写成旧报告的结果。

第六节用可读文字汇总任务、步骤、节点、阶段结果、AC 判定、未覆盖范围及当前状态。尝试、审查和逐文件指纹由 Manifest 及绑定证据提供。节点接受时 Harness 核对受审候选字节，并在 `results/{data,plot,smoke_test}/<run_id>/` 发布已接受的结果。已发布节点若在本轮获准复跑并再次通过审计，冲突结果以 `<run_id>-rNN` 发布，既有结果继续留存。交付核对发布路径及真实字节。


登记正式报告后，manual 在对话展示本版验收摘要并等待用户裁决。摘要包含节点、审计编号、结果及限制、需人工决定的事项和报告入口。auto 对 `PASS` 或 `PASS_WITH_NOTES` 自动登记接受，对独立审查确认的技术缺陷自动登记合规返工。需要修改已批准方案、达到修复上限或遇不可恢复阻塞时交用户裁决。执行下一步前按已批准的前序实验决策条件核对推进范围。所有已接受限制随最终交付报告呈现。新 `run_hash` 使受影响节点及其下游许可失效，未受影响上游可核验后复用。后续步骤仍须登记授权。

正式审计登记后发现产物缺失或内容变化时，核实差异并依获批执行模式处理。manual 等待用户裁决，auto 在独立审查明确技术返回方向且符合授权时按 Harness 接口登记恢复。`runtime-return` 绑定原审计、受影响步骤和 `artifact_loss` 清单。每项填写 `step_id`、原 `step_run_hash` 和产物逻辑路径 `output`。Harness 核实实际缺失或指纹变化，保留原审计与损坏记录。获准在 Runtime 重跑时，按批准范围启动新尝试并重新审查；获准返回上游时，归档旧证据并进入相应阶段。
