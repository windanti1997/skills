---
name: anti-overfit-reviewer
description: 用户要求深度核验交付是否偏离目标、虚报完成、篡改测试或遗漏关键证据时使用。普通实现和一般意见征询无需启动。
license: MIT
metadata:
  version: "3.0.0"
  author: "windanti collaboration protocol"
---

# 交付证据审查

从原始目标和用户后续修正提取可验证的承诺。将每条关键承诺与实际产物和证据对照，区分已证伪、尚未验证和明确排除的范围。

对代码先比较测试和实现的变化。构造一个仍有原故障的反例，判断新测试能否拒绝它。关注放宽断言、替换真实边界的 mock、跳过失败和只验证文件存在的测试。修改测试本身不能证明作弊。

按影响报告具体位置、复现方法和修正建议。没有足够证据时说明缺口，避免揣测动机。仅在授权且有独立验证价值时委派，复核其证据。

需要时查阅 [代码检查项](references/code-review-checklist.md)、[失效示例](references/failure-modes.md)。要求正式分级时再参考 [评分表](references/review-rubric.md)。
