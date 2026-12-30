---
name: technical-solution-design
description: 为明确要求的复杂技术方案、架构取舍或跨模块设计提供可实施的方案和验收依据。普通修复和局部实现无需展开方案。
---

# 技术方案设计

先给出建议和改变选择的关键条件。沿一条真实用户路径追踪输入、状态变化、失败恢复和可见结果。标明已知约束与待验证假设，比较已有做法和备选方案的维护成本。

根据风险选择深度。接口争议可以用一次请求与重试说明，跨服务方案需明确状态归属、幂等边界和失败后的恢复责任。把关键承诺对应到可观察的验收结果。

按问题查阅资料，章节可以裁剪。

- 边界与取舍见 [架构推演](references/architecture.md) 和 [设计原则](references/design-principles.md)。
- 关键路径需要落地时参考 [模块设计](references/module-design.md) 和 [模块示例](examples/module-good-case.md)。
- 分期交付见 [路线图](references/roadmap.md)，效果比较见 [评测](references/evaluation.md)。
- 完整文档可选用 [模板](templates/solution-template.md) 和 [复核清单](references/review-checklist.md)。
