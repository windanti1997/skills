---
name: trellis-task-contract
description: 在采用 Trellis 的项目中制定或审查任务契约、验收条件和分阶段证据。普通实现、非 Trellis 项目和小修复无需启动。
---

# Trellis 任务契约

沿用当前项目的任务目录和状态流转规则。只审查时不改任务状态。先区分用户要求、建议与明确排除项，核对现有 PRD；不把完整交付默默降级成演示。

把关键场景写成可复验的输入、动作、可观察结果和证据来源。包含影响验收的失败路径。大任务按可独立验证的用户路径拆分，注明尚未覆盖的范围。完成声明应能回到实际测试或操作记录。

- 起草参考 [模板](references/02_task_contract_template.md)、[范围检查](references/03_anti_mvp_preflight.md) 和 [样例](examples/good_task_contract.md)。
- 验收参考 [证据](references/04_acceptance_and_evidence.md) 与 [测试契约](references/09_testing_contract.md)。
- 多阶段工作参考 [检查点](references/06_checkpoint_workflow.md)，正式评审参考 [评分](references/05_review_rubric.md)。无需自动启动其他技能。
