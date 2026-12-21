---
name: android-debugger
description: 调试 Android Java/Kotlin App/SDK。用户要求 debug、断点/单步、附加进程、表达式求值或赋值、日志断点、变量/调用栈/线程检查，或排查崩溃、ANR、卡顿、空值、生命周期与并发异常且需运行时证据时使用；也用于 JDWP/JDI、Studio MCP 插件安装/验证。未指定后端时优先检查 Studio，版本/插件未就绪先询问；无 Studio 默认 JDI。明确选择独立 JDI 时跳过 Studio 检查。纯编译、纯静态、UI 自动化及其他平台不使用。
metadata:
  version: "1.1.2"
---

# Android Debugger

用实际暂停位置、调用栈、变量与线程状态回答 Android Java/Kotlin 运行时问题。先获取能证实或排除假设的证据，再解释原因；用户授权修复时，按目标仓库的构建与安装入口复验修复。

本目录独立包含 Studio MCP 与标准 JDI 两条路径，按后端读取目录内参考，不依赖其他 Skill。

选择后端、进行表达式求值或修改变量前，必须读取 [后端能力差异与边界](references/backend-capabilities.md)。按表区分独立实现、Studio 服务能力与当前现场验证状态；不把同名工具视为同参数、同语义或同验证结论。

Studio 版本要求、IDE 插件安装和环境准备决策统一见 [Studio 环境准备](references/studio-setup.md)。doctor 发现 Studio 未就绪时必须先读取该引用，再按用户选择处理；没有 Studio 时直接走独立 JDI，不询问是否安装或升级 Studio。

Studio 升级、插件安装/启用和启动只使用 [setup_studio.py](scripts/setup_studio.py)：先 plan，展示版本、来源、目标、关闭/重启选项，再取得用户确认后 apply。禁止 AI 自行拼接下载、brew upgrade、替换 .app、解压安装或修改兼容性/安全配置的命令；approvalDigest 只绑定计划，不能替代真人授权。失败按脚本事务回滚，安装后重新 doctor。

## 启用判断

结合当前工程、文件、App 和对话上下文确认 Android 范围，不要求用户每次重复写 Android。

| 请求类型 | 行动 |
| --- | --- |
| 明确要求 debug、设置/命中断点、单步、附加进程、看变量/调用栈/线程、JDWP/JDI 或无 Studio 调试 | 启用本 Skill，执行实际调试，不用静态猜测替代用户要求的运行时检查 |
| 排查 Android 崩溃、ANR、卡顿、空值、生命周期或并发异常，已有静态信息不能可靠确定原因，需观察真实执行或状态 | 启用本 Skill，先确定需要采集的运行时证据 |
| 验证 Android Debugger MCP、断点是否命中、变量修改或单步是否生效 | 启用本 Skill，以实际动作与读回结果验收 |
| 仅修复编译/依赖错误、可直接定位的静态问题、讲解代码或审查代码 | 沿用对应工作流，不为这些任务附加调试器 |
| 仅点按/截图/查找界面，或目标为 iOS、服务端 JVM、其他平台及 Native 调试 | 使用对应能力，不扩展本 Skill 的 Android Java/Kotlin 范围 |

模糊的“修一下/优化一下”本身不足以启用；先判断是否确实需要运行时证据。用户不想依赖 Studio 时按已明确的后端选择执行，未指定时才按下方流程探测。

## 1. 确定现场与证据

- 记录实际包名、版本、设备序列号、目标进程和源码位置；确认安装包可调试且 PID 在调试进程清单中，不能凭 debug 包名判断。
- 保留调用前已有会话、断点及临时调试设置。复用本任务会话；其他人的会话不抢占、原有断点不改动。
- 优先附加已运行进程；需捕获启动链路时，在用户授权范围内冷启动。源码、APK 与行号未核对时标记待确认。
- 明确本次要证实的值、分支、线程或调用关系。只准备对应断点，不扩展成整个 App 的无边界检查。

## 2. 选择并固定后端

`<skill-dir>` 为本文件所在目录。执行命令前替换路径与示例参数，使用绝对路径；JSON 参数使用结构化工具或正确 shell 引号，不插入未经转义的业务文本。

用户明确选择独立 JDI、指定 `--backend standalone`，或当前已有 jdi: 会话时，直接读取 [独立 JDI 契约](references/standalone.md) 并固定该后端，跳过 doctor 和 Studio 安装、进程、MCP 探测。不得为了独立调试而启动、停止或操作 Studio；附加失败时保留错误并检查当前会话及自己创建的转发。只有未指定后端的新任务才执行下面的 doctor。

```bash
python3 -B <skill-dir>/scripts/debugger.py doctor
```

期望输出的关键字段示例（精简示意，实际值取决于本机；此命令只用于未指定后端的新任务）：

```json
{"backend":"studio","requiresConfirmation":false,"nextAction":"use_studio","studio":{"available":true}}
```

这表示 Studio MCP 当前可用，可以按 Studio 参数继续；不代表已附加进程或命中断点。若 requiresConfirmation=true，读取 requiredActions 并遵守准备流程；若 backend=standalone，读取独立契约。明确选择独立 JDI 时跳过本次 doctor。

| doctor 结果 | 后续动作 |
| --- | --- |
| backend=studio、requiresConfirmation=false | Studio MCP 可用，读取 [Studio Android 参数](references/studio-android.md)，直接使用已有工具或本目录 CLI，不启动独立服务 |
| backend=studio、requiresConfirmation=true | 发现 Studio 但版本/插件/服务未就绪，按 [Studio 环境准备](references/studio-setup.md) 说明能力差异并询问。版本不满足先问是否升级，插件缺失问是否安装；用户选择 JDI 后才使用独立后端 |
| backend=standalone | 没有检测到 Studio，也没有有效 Studio MCP，直接按 [独立 JDI 契约](references/standalone.md) 使用 JDI，不询问是否安装 Studio |

doctor 只读检查 Studio 安装、Build、IDE 运行时、插件元数据，以及 MCP initialize 和 debugger 工具清单；传输失败最多探测两次，不启动、升级或操作 Studio。按 nextAction/requiredActions 处理，不把 backend=studio 当成服务已启动。非标准安装位置与完整版本要求见环境准备引用。

询问前说明 Studio 能提供更完整的 Java/Kotlin 表达式、方法调用和 IDE 运行配置，但受调试器与安全设置限制；独立 JDI 支持局部变量、字段、数组、赋值和常用表达式，不支持任意 Kotlin 代码或方法调用。用户已选择后端时不重复询问或 doctor；Studio 准备工作已获授权时完成对应动作并再次 doctor。

默认 MCP 地址为 `http://127.0.0.1:29191/debugger-mcp/streamable-http`，其他真实地址用 --studio-url 或 ANDROID_DEBUGGER_STUDIO_URL，仅接受本机回环地址。

选定后端后，每条 CLI 调用固定 `--backend studio` 或 `--backend standalone`，独立路径的 `--cache-dir` 保持一致。有 ID 时继续携带精确 session_id/breakpoint_id：jdi: 归独立后端，其他 ID 归 Studio。auto 只选择新任务，不锁定无 ID 的后续请求；服务状态变化不迁移现有会话。

业务调用的 isError、目标歧义、空进程清单、安全拒绝不触发自动换后端。Studio 未开启 MCP 但仍运行时，设备监控可能占用 JDWP；报告握手失败，先核对连接归属并按已有授权释放占用，不自动关闭用户 IDE。

## 3. 设置断点并附加

```bash
python3 -B <skill-dir>/scripts/debugger.py call list_android_processes --backend studio
python3 -B <skill-dir>/scripts/debugger.py call list_android_processes --backend standalone
```

以上是两种后端的互斥示例，只执行已选定的那条。按对应 schema 构造其余调用：

1. set_breakpoint：传源码绝对路径、1 起始可执行行和暂停策略；在启动/附加前设置。保存返回的 breakpointId。
2. attach_android_debugger：按精确 PID 或进程名称与设备选择目标，保存返回的 session.id。多工程传实际 project_path。
3. wait_for_pause：携带会话 ID，使用 1–60 秒的有界等待；核对实际 state、位置、线程与 breakpointHit。

Java/Kotlin 内部类和文件 facade 可能与文件名不同；独立后端需要时显式传 class_name。独立 pending_class_or_line 表示尚未绑定；verified、connected、started 都不等于真实命中。

变量检查优先采用 all 暂停；关注特定线程/并发时按证据需求选择 thread。历史 Studio 真机记录取得过 all 暂停证据，thread 暂停、重复变量查询曾不稳定；不把 all 视为所有问题的通用修复，也不忽略暂停对时序的影响。

Studio 的 breakpoint_ids 会自动恢复未匹配暂停，只在本任务授权的会话和复现范围内使用。没有准确命中关联时保留不完整结论，不因行号相同就认定成功。

## 4. 检查并验证假设

wait_for_pause 已返回完整暂停快照时，先使用其中的位置、栈、变量和线程；需要重新观察才调用 get_debug_session_status。不同帧或专门信息再用 get_stack_trace、select_stack_frame、get_variables、list_threads、get_source_context。

- 保存精确会话、线程、帧、源码与值。位置或断点关联不一致时先核对映射；重复查询变空或求值超时时记录不稳定，不用之前的快照冒充新查询成功。
- evaluate_expression 支持契约中的受限表达式，默认允许 `=`、复合赋值与 `++/--`；用 `read_only=true` 明确禁止写入。条件断点与日志模板始终只读。写入按目标声明类型检查并读回；验证时保存原值，继续执行前恢复。Studio 遵守其服务设置；独立 JDI 不执行方法或完整 Kotlin 代码。
- set_breakpoint 的 `log_message` 支持 `{expression}`；`suspend_policy=none` 在正常记录后自动恢复，条件或模板失败则暂停并明确报告 `condition_error/log_error`。`wait_for_pause.breakpoint_ids` 可等待指定 ID；遇到其他暂停默认保留，只有显式 `resume_unmatched=true` 才恢复普通非目标断点，手动、单步、错误暂停均保留。
- get_variables 可设置 `expand_depth=0..2`、`max_children=1..100`；完整保留已知根变量，最多展开 500 个子节点。检查 variablesComplete/localInformationAvailable 识别局部调试信息缺失，检查 expansionTruncated/expansionTruncationReasons 识别 node_budget、max_children、max_depth；对象级 childrenTruncated/truncationReasons 标明各自省略原因。select_thread 只选择已暂停且有栈的线程。get_console_output 支持 lines/offset/max_chars 并标明截断，仍只包含调试器事件。
- set_variable 只修改用户授权范围内的当前可见变量；修改后单独求值并核对读回。undefined、错误或超时不能当成修改成功。
- step_over、step_into、step_out、run_to_line、resume_execution 都先返回请求，再 wait_for_pause；核对同一会话/线程的实际后续位置及调用关系。
- 超时后检查原会话状态，不重放 attach、变量修改或单步。源码未知时显式提供已确认文件，不猜测本机 JDK 映射。

CLI 输出包含 backend 与原始 MCP result；解析 structuredContent 或 content[].text，同时检查 isError 与内部 error。进程退出码、工具清单或 success 文本不能替代功能证据。

独立服务一次只支持一个活动 VM；进程退出后先读会话清单并清理本任务转发，再附加新 PID。Studio 的 Run 与 Debug ID 分开使用；Android 运行配置、控制台分页和额外参数仅按对应参考执行。

## 5. 清理与交付

1. 删除本任务创建的断点，stop_debug_session 后回读确认本任务会话结束，保留原有会话/断点。
2. 冷启动使用过 am set-debug-app -w 时恢复调用前设置，确认 App 不再等待调试器。Studio 重启会改变 ID，重新按位置和全部配置属性核对断点。
3. 独立后端只删除自己创建的转发；不再使用时执行下方 stop。原进程已经退出的崩溃残留可由 stop 恢复，清理失败保留记录并明确报告。
4. 报告后端、设备/版本/进程、真实命中位置、变量或执行证据、未通过项与清理结果。断点命中不替代修复后构建、安装和业务回归。

```bash
python3 -B <skill-dir>/scripts/debugger.py stop --cache-dir <本任务缓存目录>
```

## 客户端接入与能力边界

本 Skill 的脚本独立可运行。`python3 -B <skill-dir>/scripts/debugger.py stdio` 仅提供独立 JDI 工具，不自动代理 Studio。已明确使用独立后端时无需 doctor。CLI 会管理本地 HTTP 服务与私有凭证，不打印 token。

独立工具 schema 用 `python3 -B <skill-dir>/scripts/debugger.py tools` 查询；Studio schema 以实际服务为准。独立后端不提供 IDE 运行配置、APK 构建安装、Native/LLDB、jump_to_line 或任意 Kotlin 代码执行。App 日志用按实际 PID 过滤的 ADB logcat，JDI 控制台只有调试器事件。

开发自检使用 [test_debugger.py](scripts/test_debugger.py) 与 [test_enhanced_jdi.py](scripts/test_enhanced_jdi.py)，包含路由隔离与真实 JVM/JDI 测试。JVM 测试不能替代 Android 真机验证；现有 Java 真机结果不能扩大为全部 Kotlin/MCP 能力通过。

安装脚本自检使用 [test_setup_studio.py](scripts/test_setup_studio.py)，使用临时 IDE/插件目录，不修改真实 Studio；整包升级的模拟测试不能作为真实安装通过证据。

## 典型输入与期望输出

下面的输出是契约示例，不是当前设备的实测结果。`<skill-dir>` 替换为本文件所在目录；所有调用使用同一个任务缓存和后端。

### 离线查询工具参数

```bash
python3 -B <skill-dir>/scripts/debugger.py tools
```

期望返回包含 24 个工具的 JSON 数组，其中 evaluate_expression 的参数包含 expression 与可选 read_only。精简示例：

```json
[{"name":"evaluate_expression","inputSchema":{"type":"object","required":["expression"],"properties":{"expression":{"type":"string"},"read_only":{"type":"boolean"}}}}]
```

该命令只展示独立工具 schema，不探测 Studio、不附加设备。工具清单不是断点或求值成功证据。

### 修改变量并读回

前提：同一独立任务已附加并暂停在匹配的 Java/Kotlin 帧，当前可见 int 变量 count=7，缓存为 `/tmp/android-debugger-example`。输入：

```bash
python3 -B <skill-dir>/scripts/debugger.py call set_variable --backend standalone \
  --cache-dir /tmp/android-debugger-example --args '{"variable_name":"count","new_value":"9"}'
```

期望输出：

```json
{"backend":"standalone","result":{"content":[{"type":"text","text":"{\"variableName\":\"count\",\"oldValue\":\"7\",\"newValue\":\"9\",\"type\":\"int\",\"verified\":true}"}],"isError":false}}
```

先解析 content[].text 再核对 oldValue/newValue/type/verified。随后独立读取 count，应仍为 9；验证后写回原值 7，读回确认再继续执行。对象字段与数组的 variable_name 分别使用实际存在的 `box.count`、`values[0]`。

### 只读求值拒绝写入

在上述相同暂停现场输入：

```bash
python3 -B <skill-dir>/scripts/debugger.py call evaluate_expression --backend standalone \
  --cache-dir /tmp/android-debugger-example --args '{"expression":"count = 99","read_only":true}'
```

期望输出：

```json
{"backend":"standalone","result":{"content":[{"type":"text","text":"IllegalArgumentException: Writes are forbidden in read_only expressions"}],"isError":true}}
```

这表示写入被拒绝，count 应保持调用前的值；必须独立读回，不能把 CLI 退出码当成业务调用成功。普通 evaluate_expression 默认允许赋值，方法调用等超出受限语法的表达式仍会失败。

## Skill 维护与交付

发布前必须读取 [交付包与维护检查](references/packaging.md)，通过 [package_skill.py](scripts/package_skill.py) 的 check/build 生成清单限定的 ZIP。新增资源要登记并提供可达文档引用；禁止直接压缩整个工作目录。缓存和临时文件保存在私有缓存/临时目录，运行 Python 使用 `-B`；交付门禁还会独立排除本地杂项，避免直接打包时漏带排除参数。
