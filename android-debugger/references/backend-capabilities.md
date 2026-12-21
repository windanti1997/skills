# 独立 JDI 与 Studio MCP：能力差异与使用边界

## 目录

- [AI 使用前必须确定](#ai-使用前必须确定)
- [能力对照](#能力对照)
- [变量修改：已支持的准确范围](#变量修改已支持的准确范围)
- [不可直接当作语言编译器](#不可直接当作语言编译器)
- [失败与后端选择](#失败与后端选择)
- [验证口径](#验证口径)

适用基线：本 Skill 1.1.2 的独立实现，以及目录内 Studio MCP 5.5.2 参数契约。工具的实际 schema 和现场结果优先于本表。使用前先区分“已有实现”“当前目标实测通过”和“尚待验证”，不把工具存在当成功证据。

这里比较的是本 Skill 的独立 JDI 实现与 Studio 调试器。Studio 也使用 JVM 调试能力；差异主要来自 IDE 的表达式编译器、源码上下文、映射和会话管理，不代表 JDI 协议本身不能扩展。

## AI 使用前必须确定

1. 任务是否只需要局部变量、字段、数组、受限表达式与行级执行控制；这些可以使用独立 JDI。
2. 是否需要方法调用、构造器、完整 Kotlin/Java 表达式、复杂内联/协程源码映射或 IDE 运行配置；独立实现不提供这些，Studio 也须确认实际服务支持和安全设置。
3. 用户是否已选择后端。明确 standalone 或已有 jdi: 会话时直接走独立路径，跳过 Studio 检查；没有指定的新任务遵守 SKILL.md 的 Studio 优先规则。
4. 当前源码、APK、PID 和暂停帧是否匹配。任何后端都需要真实命中、读回与位置证据；不能用历史验证代替当前目标验证。

## 能力对照

| 项目 | 独立 JDI 1.1.2 | Studio MCP |
| --- | --- | --- |
| 依赖 | Python 标准库、独立 JDK 17+、ADB；无需 IDE 或插件 | 已运行且兼容的 Studio 与 Debugger MCP 插件，依赖 IDE 工程/源码上下文 |
| Android 附加 | ADB 转发连接可调试 PID，一实例仅一个活动 VM | 附加 IDE 暴露的 Android 进程；按实际项目与会话选择 |
| 读取变量 | 当前暂停帧的局部变量、this、直接字段、数组 | IDE 求值与变量视图；可用性受暂停帧和调试信息影响 |
| 修改变量 | 已支持局部变量、对象字段、数组元素；严格类型转换并读回验证 | set_variable 或可用的表达式求值；受安全模式和实现限制，undefined 不能视为成功 |
| 求值时赋值 | 默认允许 `=`、复合赋值、前后置 `++/--`；read_only=true 禁止所有写 AST | 是否允许赋值由插件安全模式和 IDE 求值器决定，不能照搬独立参数 |
| 表达式语法 | 受限共享 AST：算术、比较、短路、位运算、字符串拼接、三元、Elvis、安全成员读取、字段/数组 | 更完整的 Java/Kotlin 上下文求值；具体语法、类型推导和复杂表达式需要现场确认 |
| 数值语义 | 整数运算使用 long，浮点使用 double；写回时转换到目标声明类型 | 由 IDE 的语言求值器处理；不承诺任意语言特性或优化代码均可求值 |
| 方法调用/构造器/语句 | 不支持，不调用 getter、setter、toString 或目标方法 | 部分可用，取决于语言、暂停帧和安全设置；仍限用户授权范围 |
| 行断点 | 条件、enabled、temporary、thread/all；类加载后绑定 | IDE 行断点及条件/日志/暂停策略，精确参数以 tools/list 为准 |
| 日志断点 | 只读 `{expression}` 模板；none 正常记录后恢复，条件/模板错误明确暂停 | IDE 日志表达式/模板，受语言和安全设置限制；需实际输出证据 |
| 命中次数 | hitCount 为收到的断点事件数，包含条件过滤事件 | 当前参考版本 hitCount 固定 0，不能用于断言没有命中 |
| 等待指定断点 | breakpoint_ids；默认保留非目标暂停，显式 resume_unmatched=true 才恢复普通非目标断点 | 参考版本 breakpoint_ids 会自动恢复未匹配断点；有改变现场的风险，不能混用默认语义 |
| 暂停原因 | 区分 breakpoint、step、manual、condition_error、log_error、thread_selected | 参考版本部分原因和断点关联使用位置启发式，手动暂停可能报告 step |
| 单步/运行到行 | step_into/over/out、run_to_line；必须有可执行行及正确线程/栈 | 对应 IDE 控制；请求成功后仍须核对实际位置和线程 |
| 线程选择/对象展开 | select_thread 仅选择已暂停且有栈的线程；字段/数组有界展开及循环检测 | 以实际 schema 为准；本参考接口不提供独立端的 select_thread/expand_depth/max_children，list_threads 也可能只暴露暂停线程 |
| 源码定位 | 已登记的文件与类映射；可显式 class_name，不自动处理 SMAP/混淆/跨 APK 版本映射 | IDE 工程和库源码上下文较丰富；内联/协程/优化/混淆映射仍可能失败 |
| 控制台 | 最近 200 条调试器事件和日志断点输出，支持分页；不采集 App stdout/logcat | 保留的 IDE 调试/运行控制台文本与日志断点输出，分页及异步输出按服务规则；不等于完整 logcat |
| IDE 运行配置 | 不支持；App 启动、构建、安装使用任务授权的外部入口 | 提供运行配置相关接口，可能触发构建安装，先遵守目标仓库规则 |
| 重连/热替换 | 不提供自动重连、HotSwap 或热重载 | 不把 IDE 本身的能力推断成 MCP 已暴露能力，逐项查 schema 和实际结果 |
| Native/跳过执行 | 不支持 Native/LLDB；不调用 jump_to_line | 本 Skill 同样只处理 Android Java/Kotlin，不调用 jump_to_line 跳过代码 |

## 变量修改：已支持的准确范围

以下均为独立后端的表达式示例，名字必须替换为当前暂停帧真实存在的变量：

```text
evaluate_expression(expression="count = 9")
evaluate_expression(expression="count += 2")
evaluate_expression(expression="count++")
evaluate_expression(expression="box.count = 6")
evaluate_expression(expression="values[1] += 3")
set_variable(variable_name="box.count", new_value="8")
set_variable(variable_name="values[0]", new_value="12")
```

evaluate_expression 默认允许修改；read_only=true 会在执行前拒绝整个表达式中的写操作，即使写操作位于短路未执行分支。set_variable 的 new_value 始终只读。条件断点与日志模板始终只读，不能利用它们改变业务状态。

支持实例字段，以及通过对象解析出的静态字段；不提供任意 `ClassName.field` 类名解析、完整访问控制模拟或反射修改。拒绝 final 字段、数组 length、非法下标、boolean/numeric 混写、整数小数/越界和 primitive null。引用类型的兼容性还受目标 VM 的 JDI 写入检查约束。

写入前保存原值，写入后查看读回值，并在验证结束、继续执行前恢复原值。完整语法解析保证尾部非法语法不会提前触发写入；含多个写操作的表达式没有运行期事务回滚，后续错误可能保留先前已完成的写入。

## 不可直接当作语言编译器

独立语法支持常用字面量和 F/D/L 后缀，但不模拟完整 Java/Kotlin 的 Int 位宽、溢出、提升、泛型、重载、智能类型转换、lambda、扩展函数或协程状态机求值。例如独立求值的 `1 / 2` 使用整数除法，移位按 long 位宽处理，不能据此声称完全复现某段 Kotlin Int 代码。

表达式上限为 2048 字符、512 token、64 层嵌套；对象展开深度最多 2，每个对象最多 100 子项，子节点预算 500。全部已知根变量独立于子节点预算保留。截断是正常边界，不能把未展开的字段、日志或栈解释为不存在。完整参数、日志窗口及分页限制见 [独立契约](standalone.md)。

1.1.2 修复了大型 this 展开耗尽预算后省略后续局部变量的问题。get_variables 的 variablesComplete/localInformationAvailable 表示根变量与局部符号信息是否完整；expansionTruncated/expansionTruncationReasons 及对象级 childrenTruncated/truncationReasons 分别说明全局和直接子项的 node_budget、max_children、max_depth 限制。expandedNodeCount 只统计子节点。未请求展开时不计为截断；局部符号缺失不能当成完整的空变量列表。

## 失败与后端选择

- 语法或能力不支持：说明具体不支持项，改用当前支持的读取方式；确需 IDE 求值能力时遵守用户的后端选择，不能私自迁移已有会话。
- Studio 安全拒绝：保留错误，不能换到独立后端绕过安全设置或自动降低模式。
- JDWP 握手超时：先记录 PID、连接和自己创建的转发；超时不是表达式失败。其他调试客户端占用只是可能原因，没有证据不指定占用方。独立路径不自动操作 Studio、抢占会话或删除他人的转发。
- 当前 JDK 24 的 SocketAttach 将连接 timeout 传给 TransportService.attach，但握手 timeout 固定传 0；连接参数的 5 秒不约束握手。独立 worker 的外层超时保护仍会关闭本轮连接并清理转发。该事实解释等待时长，不证明目标不回应的原因或占用方。
- 写入或单步超时：先查询原会话现场，不能盲目重发可能已经执行的修改。worker 已关闭时应报告无法读回，不假称恢复成功。

## 验证口径

1. 独立 1.1.0 的真实 JVM 回归覆盖局部/字段/数组修改、类型拒绝、只读、短路、日志断点、等待、线程选择和展开。JVM 通过证明该实现可运行。
2. 2026-12-18 后续使用临时 Android 测试 APK 在运行中附加：1.1.1 的 Java 70 项、Kotlin 13 项断言通过。1.1.2 修复展开预算后续验，24 个独立工具全部通过，Java 73 项与 Kotlin 15 项断言通过，并确认预算耗尽仍保留全部根变量及截断原因。证据限于该设备、版本与测试现场，不扩大为完整语言编译器或全部业务路径通过。
3. 同日实际 App 对接仍有阻塞：豆包 16.3.0 的运行中附加超时；飞书 8.13.0-alpha1 的初始化断点冷启动等待路径在 JDWP 握手阶段受阻，但运行中进程曾成功附加。独立测试 APK 的通过不能替代这两款 App 的启动路径验收，也不能据此认定握手占用方。
4. Studio 的文档契约不等于所有参数组合已验证。每次仍需真实暂停、当前变量读回、断点/线程关联和清理证据。本轮真机验证未操作 Studio。

使用明细继续读取 [独立契约](standalone.md) 或 [Studio Android 参数](studio-android.md)。本比较文档用于决定可做什么；具体调用只采用所选后端的实际 schema。
