---
name: route-lock-guardian
description: 项目明确要求建立或复核长期架构边界、已否决路线、自动化权限或发布门槛时使用。维护长期项目本身不触发。
---

# 长期边界核查

从项目现有决策、用户最新授权和真实行为还原预期路线。找出谁拥有状态、谁可以修改、失败如何恢复。沿用户路径核对配置、脚本、生成指令与运行时，特别留意旧默认值让已废弃方案重新生效。

只报告有证据的偏差、影响及修正选择。若用户主动改变方向，指出受影响的旧决策，避免将历史约束永久冻结。

- 评审可查 [偏移信号](references/drift-smells.md)、[阶段门槛](references/review-gates.md) 和 [示例](examples/review-output-example.md)。
- 优先维护已有记录。需要建立文档时，从 templates/ 挑选路线、权限矩阵或用户旅程等对应模板。仅在明确要求初始化时运行 scripts/init_route_lock.py，先核对目标和覆盖行为。
- scripts/check_route_drift.py 仅适合采用该目录布局的项目。缺少可选文档不等于发生偏移。
