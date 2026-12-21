# Studio Android 调试流程与参数

## 目录

- [使用顺序](#使用顺序)
- [通用参数与结果](#通用参数与结果)
- [进程与调试会话](#进程与调试会话)
- [Android 运行配置](#android-运行配置)
- [断点](#断点)
- [执行控制](#执行控制)
- [栈、线程、变量与源码](#栈线程变量与源码)
- [表达式安全与验证范围](#表达式安全与验证范围)

后端选择与表达式/变量修改前先读取 [独立 JDI 与 Studio 的差异](backend-capabilities.md)。同名工具的参数、等待策略、安全模式和验证状态不能跨后端套用。

本文件自包含 Android Java/Kotlin 的 Studio MCP 使用规则。工具由已运行的 IDE Debugger MCP 插件提供，本 Skill 的 CLI 只转发请求；安装本 Skill 不会安装插件或启动 IDE。以下参数来自已验证的插件 5.5.2，服务版本变化时以实际 tools/list schema 为准。

## 使用顺序

1. 读取实际 App 版本、设备与源码；确认安装包可调试，目标 PID 已出现在 list_android_processes 中。
2. 设置源码可执行行断点，再附加目标 PID；需要冷启动时在用户授权范围内启动 App。已有本任务会话时直接使用，避免重复 attach。
3. 调用 wait_for_pause；以 state、当前位置、线程与 breakpointHit 核对命中。verified 或 started 不能替代真实暂停。
4. 优先使用 wait_for_pause 的完整暂停快照；需要重新观察才用 get_debug_session_status。不同帧或分页使用专项工具；重复查询为空时单独报告，不能用旧快照证明新查询成功。
5. 用局部变量、简单字段或算术验证假设。修改变量仅限用户授权范围，写入后独立求值读回；响应中的 undefined 不算修改成功。
6. step_over、step_into、step_out、run_to_line、resume_execution 返回的是请求结果；随后 wait_for_pause，核对相同会话和线程的实际位置。
7. 移除本任务创建的断点，stop_debug_session 后回读会话清单；保留其他人的会话和断点，恢复临时等待调试器设置。

源码路径必须绝对；行号从 1 开始，帧索引从 0 开始。库源码可用 `/absolute/library-sources.jar!/package/Example.java`，这属于 Studio 分支能力。源码映射、内联与 APK 版本可能影响位置；不匹配时明确报告。

## 通用参数与结果

全部工具支持可选 project_path，多工程打开时必须传实际工程路径。调试会话工具支持可选 session_id；本流程始终携带已取得的精确 ID。省略 ID 可能选择当前/唯一会话。

本 Skill CLI 返回 backend 与原始 MCP result。读取 structuredContent 或解析 content[].text；isError=true 与 result.error 均须检查，不能以 CLI 退出码或 success 文本代替功能验收。

## 进程与调试会话

| 方法 | 参数（除通用 project_path） | 返回与完成判据 |
| --- | --- | --- |
| list_android_processes | device_serial 可选，字符串 | processes 含 deviceSerial、processId、processName、debuggerAttached。名称可为空，此时用 PID；空清单不代表工具失败 |
| attach_android_debugger | process_id 整数或 process_name 字符串至少一个；device_serial 可选；debugger_id 默认 Java | status、session、message。同时提供名称和 PID 时两者都须匹配；保存 session.id 和实际 processId |
| list_debug_sessions | 无 | sessions、currentSessionId、totalCount；以清单确认会话存在或停止 |
| start_debug_session | configuration_name 必填，精确名称 | status、session、message；最长等待约 30 秒，starting 仍需后续确认 |
| stop_debug_session | session_id | status、sessionId、message；异步窗口后回读清单 |
| get_debug_session_status | session_id；include_variables 默认 true；include_source_context 默认 true；source_context_lines 默认 5、范围 0–50；max_stack_frames 默认 10、范围 1–200 | 综合状态，见下方字段 |
| get_console_output | session_id；lines 默认 100、范围 1–1000；offset 默认 0、非负；max_chars 默认 20000、范围 1–100000 | 保留的调试控制台文本，包括日志断点输出；不发送控制台输入 |

attach 只选择 IDE 暴露的 Android 进程；目标缺失、歧义、插件/API 不兼容或被其他客户端占用时保留错误，不自动抢占或切换后端。附加使用默认 Java/Kotlin 调试设置。

get_debug_session_status 返回 sessionId、name、state、pausedReason、currentLocation、breakpointHit、stackSummary、variables、sourceContext、currentThread、threadCount。未暂停时位置为空。当前服务的暂停原因采用位置启发式，手动暂停可能报告 step；不能仅凭 pausedReason 判断根因。className、methodName 或变量 type 在实际 Android 会话中可能为空或 unknown。

get_console_output 返回 output、totalLines、startLine、endLine、hasMore、truncated、hasDeferredOutput、outputPaused。offset 跳过最近保留行，向旧记录分页；行号不是持久游标。控制台清理、循环缓冲区或新输出会改变分页；hasDeferredOutput 表示还有异步文本。没有可读文本的控制台会明确失败；不要把空文本当成启动成功。

## Android 运行配置

仅选择用户授权的 Android App/附加配置或其配套运行配置，不为其他语言创建示例项目。

| 方法 | 参数（除通用 project_path） | 返回与限制 |
| --- | --- | --- |
| list_run_configurations | 无 | configurations 含 name、type、canRun、canDebug、isTemporary、folder，另含 activeConfiguration |
| execute_run_configuration | name 必填精确名称；mode 为 run 或 debug，默认 debug | status、configurationName、mode、message、sessionId；Run 返回 run: ID，starting 需观察实际生命周期 |
| list_run_sessions | 无 | sessions、trackingLimitReached、maxSessions；包含运行/退出/失败元数据，最多跟踪 128 条 |
| get_run_console_output | session_id 必填且为 run: ID；lines 默认 100、上限 1000；offset 默认 0、非负；max_chars 默认 20000、上限 100000 | session 诊断及 console 或 consoleError；文本分页同调试控制台 |
| stop_run_session | session_id 必填且为 run: ID | stopping 或 not_running；回读 list_run_sessions 确认，不能据此取消仍等待启动的任务 |

Run ID 与 Debug ID 分开保存。调试工具不接受 run: ID；停止运行按精确 ID，不按焦点、名称或 PID猜测。标签关闭/复用、历史输出被清除后不能恢复原控制台。运行配置可能触发构建和安装，先遵守目标仓库的构建入口与用户授权。

## 断点

| 方法 | 参数（除通用 project_path） | 返回 |
| --- | --- | --- |
| list_breakpoints | 无 | breakpoints、totalCount、enabledCount；每项含 id、type、file、line、enabled、condition、logMessage、suspendPolicy、temporary |
| set_breakpoint | file_path、line 必填；condition 可选；log_message 可选；suspend_policy 默认 all，可选 thread 或 none；enabled 默认 true；temporary 默认 false | breakpointId、status、verified、file、line、message |
| remove_breakpoint | breakpoint_id 必填，精确 ID | breakpointId、status、message |

condition 使用当前 Android Java/Kotlin 上下文的布尔表达式。log_message 的 `{expression}` 由服务转换成 Java 拼接或 Kotlin 模板；两者均受求值安全设置约束。suspend_policy=none 配合日志消息可形成日志断点，这种断点不会成为 breakpointHit。当前服务的 hitCount 固定为 0，不能用它断言从未命中。

Studio 重启可能重建 ID，需重新列出断点并按源码位置和属性识别；保留原有 enabled、条件、暂停策略等设置。

## 执行控制

下面的工具除特别注明外仅使用 session_id 与 project_path。

| 方法 | 前置与附加参数 | 验证 |
| --- | --- | --- |
| pause_execution | 会话运行中 | 读取实际 paused 状态；返回成功后仍运行时不能宣称暂停成功 |
| resume_execution | 会话暂停 | 随后 wait_for_pause 或读取 running |
| step_over | 会话暂停 | 随后 wait_for_pause，确认同线程后续行 |
| step_into | 会话暂停 | 确认进入预期被调用方法，行号变化本身不足以验收 |
| step_out | 会话暂停 | 确认返回调用方 |
| run_to_line | 会话暂停；file_path、line 必填 | 确认目标可执行行与线程，不能把右花括号或注释当成可靠目标 |
| wait_for_pause | timeout 必填正整数秒；breakpoint_ids 可选字符串数组 | 返回 waitResult 为 paused、timeout 或 session_stopped，附完整状态 |

CLI 对长等待有传输时间上限；优先使用不超过 60 秒的分段等待。超时后读取原会话状态，不重复发送修改变量、attach 或 step 请求。

breakpoint_ids 会自动恢复未匹配的断点暂停；只在本任务授权的会话和复现范围内使用，否则可能改变用户的暂停现场。检测到没有断点的暂停时会直接返回；命中关联使用文件/行号启发式。

Java/Kotlin 的跳过代码不作为本 Skill 能力；不调用 jump_to_line。需要执行到某行用 run_to_line。

## 栈、线程、变量与源码

| 方法 | 参数（除 session_id、project_path） | 返回与前置 |
| --- | --- | --- |
| get_stack_trace | max_frames 默认 50、范围 1–200 | 暂停；frames、threadId、totalFrames |
| select_stack_frame | frame_index 必填，0 起始 | 暂停；frameIndex、frame、message |
| list_threads | 无 | 暂停；threads、currentThreadId。实际会话可能只暴露暂停线程，不宣称能列出全部线程 |
| get_variables | frame_index 可选，默认 0 | 暂停；frameIndex、variables，含 name、value、type、hasChildren |
| set_variable | variable_name、new_value 必填字符串 | 暂停；variableName、oldValue、newValue、type、message；new_value 为表达式，写后独立读回 |
| get_source_context | file_path、line 可选，省略时使用当前位置；lines_before、lines_after 默认 5 | file、startLine、endLine、currentLine、lines、breakpointsInView |
| evaluate_expression | expression 必填；frame_index 可选，默认 0 | 暂停；frameIndex、result 含 expression、value、type、hasChildren、error |

切换帧后按实际工具 schema 传目标 frame_index；不要假定所有工具的默认值跟随已选帧。get_source_context 在显式传入文件与行号时可不依赖暂停。

## 表达式安全与验证范围

Studio 可提供 Java/Kotlin 表达式上下文，包括部分方法调用；能否执行取决于当前调试器、暂停帧及服务设置，不能把文档能力列表当成全功能已验证。

- Unrestricted 不执行插件侧过滤；仍只执行用户授权的检查或修改。
- Default blocklist 拒绝进程执行、终止 VM、文件/网络访问、反射绕过、native 加载及环境/系统属性访问。
- Read-only 包含上述规则并拒绝赋值、增减、代码片段、构造器及无法证明只读的方法调用。

自定义正则规则在后两种模式中生效。Kotlin 插值模板、未闭合字符串或超过 10000 字符的表达式可能被直接拒绝；使用裸变量、简单字段或无插值的表达式。安全拒绝后缩小检查范围，不自动关闭安全设置或换后端绕过。

真机已取得 Java 行断点与局部变量读取证据，另有历史飞书 Kotlin 初始化断点证据。set_variable 的 undefined 响应、复杂求值、单步进入/退出及运行到行等能力仍需按具体目标验证；本 Skill 不承诺所有参数组合都能工作。
