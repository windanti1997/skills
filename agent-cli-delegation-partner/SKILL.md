---
name: agent-cli-delegation-partner
description: 仅用于已获授权的外部 Agent CLI 委派与结果复核。文件数量、上下文长度或普通代码审查不构成委派授权。
---

# 外部 CLI 委派

确认用户或当前有效指令允许委派，并确认接收方、数据范围和写入边界。没有授权时自行处理。不要传递凭据、整段对话或无关源码。

- 查看项目约定，按需查 [工作流识别](references/workflow-detection.md)。明确谁可改变 Trellis 状态、提交或发布。默认由主执行者保留这些操作。
- 用 [任务简报](references/delegation-brief-template.md) 界定工作目录、可改文件、验收命令、停止条件和回传内容。防止多个执行者写同一文件。
- 根据 [CLI 适配](references/agent-cli-adapter.md) 核对环境和权限。可用 scripts/delegate-agent.py 的 dry-run 先检查命令。执行受阻时不扩大权限或无限重试。
- 用 [回传格式](prompts/executor-output-format.md) 汇总结果。按需用 scripts/collect-review-context.py 收集本地差异，按 [审查清单](references/review-checklist.md) 检查越界修改和验证证据，独立复验关键结论。
