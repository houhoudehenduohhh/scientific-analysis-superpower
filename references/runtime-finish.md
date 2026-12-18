# Runtime Finish：已审结果交付

所有获授权计划节点获接受后直接交付（提前结案按已批准取消范围执行）。Harness 核对各节点当前版本的验收记录、上游引用和已发布结果指纹。缺失、变更或尚有后续节点时，停止交付并按受影响范围处理。

按 [Runtime Finish 模板](../templates/runtime-finish-report.md)在 `reports/` 生成中文 Markdown 交付说明，例如 `reports/runtime_finish_<sequence>_<date>.md`。正文包含「阶段性结果」和「结果局限」两节，说明本轮完成情况、所得结果及结论范围，必要时链接 `results/data/`、`results/plot/` 或 `results/smoke_test/` 的已发布文件。Harness 在 Manifest 留存节点验收身份、逐文件指纹与结果清单。在对话直接展示主要图表、发现和局限。auto 汇总本轮所有节点接受的 Building Audit 与 Runtime Audit 限制，连同实际授权范围、执行结果及决定规则，写入最终报告供用户判断科研意义。

本阶段不新增计算、不改模型、不修复代码、不重跑、不改写正式数据或图件。若整理时发现结果不完整或解释冲突，暂停交付并返回 Runtime Audit 分类。临时预览、PID 和进度状态不进入交付清单；临时 SDD 工作区留存供 Agent 复查与恢复。

使用 Harness `runtime-finish` 登记当前交付说明和节点验收证据。命令成功后再报告交付完成。
