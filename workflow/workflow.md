# 按任务选择工具

先读项目约定。简单修改可直接实现并验证，不因项目周期长而增加治理文档。

- 方案有待权衡时用 technical-solution-design。用户要求逐项质询时用 grilling。
- 故障难以定位时用 diagnosing-bugs。Android 断点等具体操作优先用 android-debugger。
- Trellis 项目需要定义任务和证据时用 trellis-task-contract。需要审查长期边界时再选 route-lock-guardian。
- 用户要求核对交付证据时用 anti-overfit-reviewer。只有已授权外部执行时才使用 agent-cli-delegation-partner。
- 跨会话交接时用 handoff。项目已有记录可直接引用。

[旧版 Trellis 示例](../docs/archive/trellis-workflow.md)仅供历史查阅。
