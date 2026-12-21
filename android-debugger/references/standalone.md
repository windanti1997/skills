# 独立后端契约

## 目录

- [实现与依赖](#实现与依赖)
- [支持的 24 个工具](#支持的-24-个工具)
- [明确边界](#明确边界)
- [路由的可执行约束](#路由的可执行约束)
- [成功与退出](#成功与退出)

后端选择与能力评估先读取 [独立 JDI 与 Studio 的差异](backend-capabilities.md)，尤其核对变量修改、语言语义、等待策略和现场验证边界。

## 实现与依赖

Python 标准库提供 MCP Streamable HTTP、stdio 和 CLI；标准 JDK JDI 连接 ADB 转发后的 JDWP。Java 源码首次调用时编译到私有缓存。没有 Gradle、IDE 插件、Studio 进程或第三方 JAR 依赖。

JDK 选择依次为 ANDROID_DEBUGGER_JAVA_HOME、JAVA_HOME、macOS java_home、PATH 中 javac。指定独立 JDK 可用 `ANDROID_DEBUGGER_JAVA_HOME=/absolute/jdk`。编译错误记录在缓存 compile.log，JDWP 事件和异常记录在 jdi.log，HTTP 服务日志在 server.log。

默认缓存 `~/.cache/android-debugger`，可用 ANDROID_DEBUGGER_CACHE 或 --cache-dir 覆盖。缓存目录权限 700，server.json 权限 600。HTTP 仅绑定 127.0.0.1，要求私有 bearer token，拒绝 Origin；无需公网、登录或安装 IDE。

## 支持的 24 个工具

进程/会话：list_android_processes、attach_android_debugger、list_debug_sessions、get_debug_session_status、stop_debug_session。

断点：set_breakpoint、remove_breakpoint、list_breakpoints。

执行：pause_execution、resume_execution、wait_for_pause、step_over、step_into、step_out、run_to_line。

检查：get_stack_trace、list_threads、select_thread、select_stack_frame、get_variables、get_source_context、evaluate_expression、set_variable、get_console_output。

运行 `debugger.py tools` 获取准确参数 schema。Studio 的额外参数不能直接用于独立后端；未知参数被明确拒绝。

## 明确边界

- evaluate_expression 默认支持赋值；`read_only=true` 会先检查完整语法树，拒绝所有写入，包括短路未执行的分支。支持局部变量、this、对象字段、数组下标/length、括号、算术/字符串拼接、比较、布尔短路、位运算/移位、三元 `?:`、Elvis `?:` 与只读安全成员 `?.`。赋值支持 `=`、`+=`、`-=`、`*=`、`/=`、`%=`、`&=`、`|=`、`^=`、前后置 `++/--`；目标为可见局部变量、字段或数组元素。
- 字面量支持十进制/十六进制/二进制整数、下划线、指数和 F/D/L 后缀，以及带常见转义/Unicode 转义的字符串和字符、boolean/null。这里是共享受限语法：整数运算使用 long，浮点运算使用 double，不模拟完整 Java/Kotlin 的溢出、Int 移位位宽、类型推导或编译语义；不支持方法调用、构造器、语句、泛型编译上下文或协程语义。
- 表达式最多 2048 字符、512 token，嵌套最多 64。完整解析后才执行；运行期多个写入不提供事务回滚。修改变量时保存原值并在恢复执行前还原。`set_variable.variable_name` 也支持字段和数组，new_value 始终只读；写入按目标声明类型转换并读回，拒绝 boolean/numeric 混写、整数小数/越界、primitive null、final 字段、越界下标和 array.length，不调用 setter、反射或目标方法。
- 行断点支持只读 condition、enabled、thread/all 暂停、temporary；类未加载时注册 pending，ClassPrepare 后绑定。`log_message` 用 `{expression}` 插值，`{{/}}` 输出字面花括号，最多 2048 字符模板、8192 字符渲染结果。`suspend_policy=none` 必须配 log_message；引擎短暂停住事件线程读取栈，记录后立即恢复，不报告普通暂停。条件或日志求值失败会暂停并报告 condition_error/log_error，不能当成 condition=true。hitCount 是该断点实际收到的事件次数，包含被条件过滤的事件。
- wait_for_pause 支持 1..64 个字符串 breakpoint_ids；非目标暂停默认返回 non_target_pause 并保留现场。显式 resume_unmatched=true 仅恢复普通非目标断点，手动、单步、线程选择及条件/日志错误暂停均保留；temporary 删除后仍可匹配本次 hit ID。timeout=1..60 秒。
- select_thread 只接受已暂停且有栈的线程，重置 frameIndex 并报告 thread_selected，不保留旧断点关联。get_variables 支持 expand_depth=0..2、max_children=1..100；先收集并保留全部已知根变量，只有子节点消耗 500 节点预算；直接读取字段/数组，检测祖先循环，不执行 getter。
- get_variables 返回 variablesComplete/localInformationAvailable，调试符号缺失时为 false，不将空局部变量列表视为完整。expansionTruncated/expansionTruncationReasons 标明 node_budget、max_children、max_depth；expandedNodeCount/maxExpandedNodes 标明实际子节点用量与上限。对象级 childrenTruncated/truncationReasons/childCount 表示直接子项的省略与数量；全局标志也包含后代截断。expand_depth=0 不请求展开，不报告展开截断或消耗子节点预算。
- 单步与 run_to_line 使用 JDWP 行事件。内联、协程状态机、优化代码和缺失行号表可能影响源码语义；必须检查真实位置。run_to_line 必须有已加载的可执行位置。
- 源码路径只通过已登记的源码/类映射确认。不会遍历整个 monorepo 猜源码，也不自动映射本机 JDK。只有显式文件读取与已确认映射，SMAP、混淆、跨 APK 版本映射尚未实现。
- get_console_output 只返回最近 200 条调试器事件日志；lines=1..200（默认 50）、offset>=0、max_chars=1..100000（默认 20000），返回 nextOffset/totalLines/hasMore/truncated。offset 以当前日志窗口计数，窗口滚动后不保证跨页快照一致；字符截断时增大 max_chars 重读本页。App 日志用 ADB logcat 按实际 PID 读取，stdout/logcat 不是 JDI 自带功能。
- 不提供 IDE 运行配置、APK 编译安装或 Native/LLDB；jump_to_line、list_run_configurations、execute_run_configuration、start_debug_session、list_run_sessions、get_run_console_output、stop_run_session 被明确拒绝。启动 App 用用户授权的 ADB 流程，再 attach。
- 当前实现是单活动 VM 的可运行基础版本，不能宣称与 Studio 功能等价或达到生产级长期稳定性。默认表达式写入限于上述语法，仍受用户本次调试授权范围约束；不支持自动重连、热替换或完整编译器求值。

## 路由的可执行约束

未指定后端的新任务先 doctor：有 Studio 时优先准备 Studio；版本、插件或服务未就绪时先说明能力差异并询问用户，不因 MCP 不可达自动转 JDI。没有检测到 Studio 且 MCP 不可用时直接 standalone，不询问安装 Studio。用户明确选择 JDI、显式 --backend standalone 或已有 jdi: 会话时跳过 doctor 和所有 Studio 检查，直接固定独立后端；业务错误直接保留，附加失败也不操作 IDE。

有 ID 的 auto：jdi: ID -> standalone；其他 session/breakpoint ID -> studio。即使 Studio 恢复也不迁移现有 jdi 会话；Studio 失联时不复制其会话到独立后端。显式 --backend 表示已选择的路径；已有 ID 应保持原归属。没有 ID 的 auto 遇到需要用户决策的 Studio 环境会报错，不启动独立服务。

Studio 分支使用本目录 studio-android.md 中的参数与规则，CLI 完整保留 MCP 的 isError 与 structuredContent。独立分支的 CLI 也保留 MCP isError；工具业务失败不一定对应 CLI 非零退出码。

## 成功与退出

attach 返回 connected 是 JDI socket attach 完成；仍需 wait_for_pause 或实际状态验证断点。pending/bound/paused 分开报告。

停止通过 VirtualMachine.dispose 恢复并释放 VM，删除本后端 ADB forward。Python 服务退出或 stdin EOF 关闭 JDI worker；收到 SIGTERM 走清理流程。工具超时会关闭 worker、防止重放，并报告失败。服务停止只向经过私有 token 校验的本实例 PID 发信号。

每个实例独立持有 engine.lock 和 forward 所有权，不读取并接管其他实例的转发。start.lock 串行化同缓存的服务启动/停止；存活但无响应的旧服务不会被替换。forward.json 记录创建实例及其 PID，删除失败会保留记录。stop 对已退出的旧实例可重试精确删除，残留转发时不会报告清理成功。

在 Studio 仍运行而 MCP 不可用的场景中，DDMS/设备监控可能先占用目标 JDWP；独立 socket 握手会超时。该 Skill 不自动关闭 IDE 或抢占连接。先取得用户允许并释放占用，再独立附加；真实无 Studio 路径与 Studio MCP 路径分别验证，不把关闭某个 URL 当成 IDE 已退出。

Studio 断点独立存储在 IDE；独立后端不会读取、删除或修改这些断点。
