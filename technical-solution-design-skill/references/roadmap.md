# 五、Roadmap 设计规则

Roadmap 不是把模块按周切开：

```text
Week 1 写 Schema
Week 2 写 Adapter
Week 3 写 Evaluator
Week 4 才第一次跑
```

这种路线禁止。

每周/每阶段必须形成：

```text
真实输入
→ 可运行系统
→ 真实输出
→ 评测
→ 结论
→ 下一阶段 Gate
```

例如：

```text
Week 1：建立 baseline 并验证核心价值
Week 2：扩第二平台并验证可复现
Week 3：针对真实瓶颈增加能力
Week 4：做 regression 和自动化
```

每周写：

- 本周核心问题；
- 实现内容；
- 完整闭环；
- 产出；
- 验收；
- Gate；
- 若失败下一步怎么调整。

---
