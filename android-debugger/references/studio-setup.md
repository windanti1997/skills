# Studio 版本要求与 IDE 插件安装

## 目录

- [优先 Studio 的准备决策](#优先-studio-的准备决策)
- [版本与依赖](#版本与依赖)
- [脚本是唯一自动准备入口](#脚本是唯一自动准备入口)
- [固定插件来源](#固定插件来源)
- [启用并连接 MCP 服务](#启用并连接-mcp-服务)
- [安装后验证](#安装后验证)
- [常见未就绪状态](#常见未就绪状态)

本说明只适用于 Studio MCP 后端。独立 JDI 后端只需本 Skill、Python、ADB 与标准 JDK，不依赖 Studio 或 IDE 插件。说明安装步骤不等于已经安装或启动服务。

## 优先 Studio 的准备决策

先运行本目录 debugger.py doctor。doctor 同时查安装与服务：backend 是优先选择，studio.available 表示 MCP 实际可用；有 Studio 但未准备好时 requiresConfirmation=true。按 nextAction 先处理一项，再重查，不连续追问已获授权的事项。

| 状态/nextAction | 行动 |
| --- | --- |
| 没有 Studio，use_standalone | 默认使用独立 JDI，不询问是否安装/升级 Studio |
| Studio 与 MCP 已就绪，use_studio | 优先使用 Studio，直接开始调试 |
| 版本或 IDE 运行时不满足，ask_upgrade_studio | 说明要求，询问是否升级到兼容版本，或选择独立 JDI；选择 JDI 后不再追问插件安装 |
| 找到 Studio 但无法读到 Build，ask_check_studio_version | 告知版本未确认，询问是否核对并准备 Studio，或选择 JDI；不假定版本满足 |
| 未发现 IDE 插件，ask_install_ide_plugin | 询问是否安装 Debugger MCP Server，或选择独立 JDI |
| 插件被禁用，ask_enable_ide_plugin | 询问是否启用现有插件，或选择独立 JDI，不重复安装 |
| 插件已启用但 MCP 不可达，ask_start_studio_mcp | 询问是否启动 Studio/启用 MCP，或选择独立 JDI；不自动把不可达当成没有 Studio |

在升级、安装或启用的询问中，同时告知：Studio 的调试器能提供更完整的 Java/Kotlin 表达式求值、方法调用和 IDE 运行配置，受当前调试器与安全设置限制；独立 JDI 支持契约中的局部变量/字段/数组读写、默认赋值与常用受限表达式，不能执行任意 Kotlin 代码或方法调用。方法存在不代表所有表达式都已验证。

可按当前状态问“检测到 Studio，但版本不满足要求。是否升级兼容版本，还是使用独立 JDI？”或“检测到 Studio，但没有 Debugger MCP Server 插件。是否安装插件，还是使用独立 JDI？”不要把两个待准备项误当成必须全部批准；用户选择独立路径即可继续。

先生成下方脚本计划，展示具体变更，再取得用户对升级/安装和关闭/重启的确认后 apply；用户已有授权覆盖这些具体动作时不重复确认。普通调试请求不自动授权升级、安装或关闭 IDE。CLI auto 在发现 Studio 但需决策时返回明确错误，不启动 JDI；用户明确选择独立路径后固定 --backend standalone。

doctor 检查 macOS /Applications 与 ~/Applications 中的 Android Studio、Linux 常见目录、Windows 默认目录和 PATH。自定义/Toolbox 安装用 ANDROID_DEBUGGER_STUDIO_HOME 指向 IDE 根目录（macOS 为 .app）；自定义插件位置用 ANDROID_DEBUGGER_STUDIO_PLUGIN_DIR 指向 plugins 根目录。未在检测范围中找到不等于穷举证明机器上不存在 Studio；已知自定义路径时先传入实际路径。

## 版本与依赖

以下以已实测的 Debugger MCP Server 5.5.2 为基准。升级插件时重新核对该版本的兼容范围与工具 schema，不把当前要求用于所有历史或未来版本。

| 项目 | 要求或已验证信息 |
| --- | --- |
| IDE 插件名称 | Debugger MCP Server，作者 hechtcarmel |
| 插件 ID | com.github.hechtcarmel.jetbrainsdebuggermcpplugin |
| 已验证插件版本 | 5.5.2 |
| 最低 IntelliJ 平台 | plugin.xml 的 since-build=252，即平台 2025.2 起 |
| IDE 运行时 | Java 21+；5.5.2 插件 class major version 为 65 |
| Android 能力 | IDE 的 Java/Kotlin 调试支持与 org.jetbrains.android 插件须可用，并连接可调试的 Android App |
| 本机已验证组合 | Android Studio AI-262.10968.63.2623.17128235，内置 JBR 25，插件 5.5.2，豆包真机 Java 断点与求值已验证 |

打开 Help → About（macOS 也可通过 Android Studio → About Android Studio），查看完整 Build 与 Runtime。Build 如 AI-262.x，其平台主版本为 262；5.5.2 的最低要求是 252，243 或 251 不符合。平台 252 对应 IntelliJ 的 2025.2，不能直接拿 Android Studio 的营销年份或名称做相同比较。

达到最低 Build 只是兼容性前提，不保证每个 Android 调试 API 都正常；仍需服务工具发现和真实附加验证。本机 AI-262 有实测证据，其他组合按实际结果判断。

IDE 运行时与 Android 项目的 Gradle JDK、JAVA_HOME、独立 JDI 的 ANDROID_DEBUGGER_JAVA_HOME 是不同配置。项目使用 JDK 11 不代表 Studio 用 JDK 11；优先使用兼容 Studio 发行版内置 JBR，不为安装插件随意更改项目构建 JDK。

低于最低平台时，选择兼容 Studio 或走独立 JDI。修改 since-build 不能补齐平台的 Kotlin/协程 API，不作为兼容修复方法；历史插件版本也不能未经检查就视为支持当前 Android 附加接口。

## 脚本是唯一自动准备入口

macOS 使用本目录 scripts/setup_studio.py；Windows/Linux 当前没有自动安装实现，明确报告后可选择独立 JDI，不让 AI 临时编造安装流程。脚本只升级已检测到但不满足要求的 Studio；没有 Studio 时拒绝安装新 IDE。

doctor 的 studioSetupScript/studioSetupAction 给出脚本和准备动作。未知 Build 或运行时先核对安装，不能跳过校验。每次处理一项，升级后重新 doctor、重新生成插件计划，因为新版本的数据目录可能不同。

| 动作 | plan 参数 | 固定行为 |
| --- | --- | --- |
| 版本不满足 | studio-upgrade | 通过 Homebrew 官方 homebrew/cask/android-studio 元数据锁定当前架构的 DMG、版本和 SHA-256；下载后验证 Google 签名及 Build/JBR；已满足 Build 252/Java 21 则 noop，不追求最新版本 |
| 插件缺失/需要已验证版本 | plugin-install | 固定 Marketplace 5.5.2、ID、since-build 和 SHA-256；防 ZIP 越界/符号链接；不降级已安装的更高版本 |
| 插件被禁用 | plugin-enable | 只移除 disabled_plugins.txt 中本插件 ID，保留其他插件状态；插件必须已安装 |
| Studio 未运行 | studio-start | 只请求打开检测到的 .app，不改 MCP 服务开关、端口或安全配置；启动请求成功仍需 doctor |

Studio 打开后停在欢迎页时，插件可能要等工程打开才启动 MCP。启动计划可用 --project-path 指定当前任务已有的工程目录，脚本要求其中存在 .idea，并将路径写入待确认计划；不会创建工程、修改工程信任或猜测其他项目。已授权启动并验证当前工程的场景，不重复询问；使用 `plan studio-start --project-path '<当前工程绝对路径>'`，再按已有授权 apply。安装后启动时也可配合 --restart-studio 使用该参数。

先准备计划，以下 action 只选择 doctor 对应的一项：

```bash
python3 -B <skill-dir>/scripts/setup_studio.py plan plugin-install
```

输出 plan 路径、approvalDigest 和 details。plan 仅在 ~/.cache/android-debugger-setup 暂存下载、校验和计划，不关闭或替换 IDE。Studio DMG 可能较大，磁盘/下载/权限失败会报告错误，不自动安装 Homebrew、使用 sudo 或改用猜测的下载源。

如果该动作需要关闭运行中的 Studio，向用户说明保存工作和会话影响，把 --close-studio 写入计划；需要安装后启动时把 --restart-studio 写入计划。先生成包含这些选项的最终计划再确认，不能确认后偷偷添加。关闭只向检测到的精确 Studio 主进程发送 SIGTERM，30 秒不退出就停止，不使用 kill -9。

展示 details 中当前/目标版本、下载来源与 SHA-256、目标目录、closeStudio、restartStudio、noop/reason 和备份/回滚规则。用户确认执行此计划后，使用返回的真实路径与摘要：

```bash
python3 -B <skill-dir>/scripts/setup_studio.py apply --plan '<plan 路径>' --approve '<approvalDigest>'
```

apply 校验摘要、24 小时有效期、实际 Studio/目标/暂存文件是否变化；互斥锁阻止并发安装。先复制和验证，再保留旧目录并替换；失败恢复并校验原文件，恢复失败保留事务并明确报错。备份位于目标父目录的 .android-debugger-setup-backups/<事务 ID>/，不被当成插件加载。安装成功返回 transaction 路径；需要恢复时取得用户对回滚及关闭 Studio 的授权，调用：

```bash
python3 -B <skill-dir>/scripts/setup_studio.py rollback --transaction '<transaction 路径>' --approve '<原 approvalDigest>'
```

回滚时 Studio 正在运行且已获关闭授权才加 --close-studio。回滚拒绝覆盖安装后的新改动或使用损坏备份；进程被强制中断且目标状态无法确认时拒绝自动覆盖，先报告事务状态。摘要绑定具体计划，无法证明授权者是真人；Agent 必须遵守确认流程，不能自行把返回摘要当成许可。

**禁止自由安装命令**：Agent 不运行 brew upgrade/install、任意 curl/解压/复制 .app、修改 plugin.xml/since-build、手改 JBR 或 MCP 安全配置来绕过脚本。新的插件版本须更新脚本固定清单并重新验证，不能临时替换 URL/hash。Homebrew 在这里仅供读取官方 cask 元数据，脚本负责受控替换。

## 固定插件来源

官方来源：

- [JetBrains Marketplace 插件页面](https://plugins.jetbrains.com/plugin/29233)
- [Marketplace 版本列表](https://plugins.jetbrains.com/plugin/29233/versions)
- [5.5.2 官方说明](https://github.com/hechtcarmel/jetbrains-debugger-mcp-plugin/blob/5.5.2/README.md)

固定下载地址为 https://plugins.jetbrains.com/files/29233/1226531/jetbrains-debugger-mcp-plugin-5.5.2.zip，SHA-256 为 008b07397a54ea6018c4a78a7f8892a2b682f801ea924e74516853f58c4d90f8。脚本允许其官方 downloads.marketplace.jetbrains.com 重定向并再次校验完整包；不接受第三方镜像或修改后的 ZIP。

新 android-debugger Skill 已自包含，不需要安装插件中的 Companion Skill。安装不自动启用服务或放宽表达式安全限制；下一节是服务状态检查，不能误当成另一路自由安装流程。

## 启用并连接 MCP 服务

1. 插件安装并重启后，打开工程。官方默认行为是在工程打开时启动服务；实际状态以 Debugger MCP Server 工具窗口为准。
2. 打开 Settings/Preferences → Tools → Debugger MCP Server，检查 Server Host、Server Port 和 Exposed tools。
3. 保持本机连接使用 127.0.0.1；Android Studio 默认端口为 29191。若改过端口，使用工具窗口显示或复制出的实际 URL。
4. 本 Skill 使用 Streamable HTTP 地址：

   ```text
   http://127.0.0.1:29191/debugger-mcp/streamable-http
   ```

5. 按任务开放需要的调试工具。doctor 至少检查 attach_android_debugger、set_breakpoint、get_debug_session_status、wait_for_pause；变量、线程和单步请求还需开放对应工具。
6. 保留用户的 Evaluate Expression Safety Mode；表达式被拒绝时缩小检查范围，不自动关闭限制。

本 Skill 的 CLI 可以直接转发，无需修改宿主的全局 MCP 配置。希望让客户端原生显示 MCP 工具时，可从插件工具窗口的 Install on Coding Agents/Copy Configuration 获取配置，再按实际客户端支持的方式接入；TRAE 不使用其他客户端的安装命令冒充自己的配置。以本插件的 URL 和调试工具清单确认接入，不以任意 MCP 服务或端口开放代替。

## 安装后验证

使用本 Skill 自带脚本：

```bash
python3 -B <skill-dir>/scripts/debugger.py doctor
python3 -B <skill-dir>/scripts/debugger.py call list_android_processes --backend studio
```

doctor 返回 backend=studio、studio.available=true、requiresConfirmation=false，说明本次环境可继续使用；否则先按 nextAction 处理用户选择。环境就绪后再确认真实设备和 App PID。连接成功不等于断点成功，后续按 SKILL.md 执行设置断点、附加、等待暂停和变量检查。

自定义端口时，在上述命令中加入 --studio-url 与工具窗口的实际地址，或设置 ANDROID_DEBUGGER_STUDIO_URL。所有调用保持同一地址、后端及会话 ID。

## 常见未就绪状态

| 现象 | 检查与处理 |
| --- | --- |
| IDE 报插件不兼容 | 核对实际 Build、插件 since-build 与 IDE Runtime，选择兼容组合或独立 JDI |
| 插件已安装，但 29191 不可达 | 确认已重启并打开工程，查看插件工具窗口的服务状态、实际 Host/Port；读 IDE 日志，不先反复重装 |
| doctor 提示缺少 debugger 工具 | 核对 URL 是否属于本插件及 Exposed tools；开放本次需要的工具后重新发现 |
| 服务正常，Android 进程清单为空 | 检查 ADB 设备、实际包是否 DEBUGGABLE、PID 是否已发布；不能从包名含 debug 推断 |
| 独立 JDI 卡在握手，而 Studio 仍运行 | 核对 IDE 设备监控是否占用 JDWP，只按授权释放连接，不抢占别人的会话 |

证据基准：本机 5.5.2 JAR 中的 META-INF/plugin.xml、class major version、Studio product-info.json/内置 JBR，以及官方 5.5.2 README。声明的最低兼容范围与本机实际通过的组合分别记录。
