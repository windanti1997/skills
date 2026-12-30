# 六、评测设计规则

## 1. 先定义 Gold

没有真值，就不要讨论“方案更好”。

Gold 优先来自：

- 真实历史任务；
- 测试；
- Review；
- 正式规则；
- 业务 Owner。

---

## 2. 结果评测优先于过程指标

优先级：

```text
Task Outcome
> Behavior / Scope / Validation
> Context / Retrieval
> Token / Latency
> 调用次数
```

不要用“召回更多”“读了更多知识”“调用更多 Agent”证明业务价值。

---

## 3. 区分事实与推断

例如：

```text
Delivered：可观测事实
Accessed：有 Hook/Tool 才可观测
Used/Influenced：通常只能实验推断
```

不要记录无法直接观测的伪精确字段。

---

## 4. 新能力必须和强基线比较

如果当前已有：

```text
Module Full Load
```

新方案必须比较：

```text
Full Load
vs
Task-aware Selection
```

而不是拿“无知识”作为唯一对照。

---
