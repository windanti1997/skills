# 模块章节 Good Case 示例

## Knowledge Catalog

### 为什么存在

Infra Knowledge 可能以 Markdown、Anchor、Registry 或 API 形式提供。上层评测和 Agent 集成不应该依赖具体存储形式，因此需要一个只读运行时视图，把 Infra 当前知识统一为 `KnowledgeRecord[]`。

它不是第二知识库，不持久化正文，也不负责检索算法。

### 在整体流程中的位置

```text
Infra Manifest / File / API
        ↓
Knowledge Catalog
        ↓
Context Builder / Evaluator
```

### 实现方案

MVP 先使用显式 Manifest：

```yaml
module: comment
files:
  - comment/module.md
  - comment/architecture.md
```

启动时：

```text
1. 读取 Manifest
2. 校验文件是否存在
3. 读取文件和 Infra metadata
4. 优先采用 Infra Knowledge ID / Anchor
5. 没有 Anchor 时才按 Markdown heading 作为 fallback
6. 计算 git blob/content hash
7. 构造 KnowledgeRecord
8. 建立 by_id / by_module 两个内存 Map
```

这样一轮运行期间不需要数据库。

### 数据设计

```yaml
id: comment/domain.md#回复状态
module: comment
source:
  file: comment/domain.md
  anchor: 回复状态
version: <git-blob-hash>
status: active
content_hash: ...
```

### 异常与降级

- Manifest 文件不存在：启动失败并指出配置错误。
- 重复 active ID：拒绝加载，不自动选一个。
- 单个非必须文件解析失败：记录 diagnostics；是否允许继续由运行模式决定。
- Infra 后续提供 Registry/API 后：替换 Loader，不改变上层 Catalog 数据模型。

### 测试与验收

Unit：
- Manifest 解析
- ID 冲突
- hash 稳定性
- anchor fallback

Integration：
- 真实 fixture Markdown → Catalog

DoD：
- 同一知识版本重复加载得到相同 ID/hash
- 上层无需知道知识来自文件还是 API
