# 交付包与维护检查

## 目录

- [交付范围](#交付范围)
- [随包资源用途](#随包资源用途)
- [统一检查与打包](#统一检查与打包)
- [开发与回归](#开发与回归)
- [失败处理](#失败处理)

## 交付范围

[package-manifest.json](../package-manifest.json) 是唯一交付文件清单。[.gitignore](../.gitignore) 防止缓存、临时文件、IDE 配置与本地产物进入版本管理；ZIP 打包独立执行文件清单检查，不依赖 Git 是否跟踪或是否忽略某个路径。

所有发布包通过 [package_skill.py](../scripts/package_skill.py) 生成，不直接压缩整个目录。打包器逐文件读入已登记正文，检查文档后写入 ZIP，并回读目录、CRC 和内容；只发布通过检查的压缩包。

`.DS_Store`、`._*`、`__pycache__`、`.pyc/.pyo/.class`、IDE 配置、测试缓存、虚拟环境、日志、临时文件、build/dist、旧 ZIP 和运行时状态均自动排除，适用于任意目录深度。未知文件默认阻止交付，不自动删除或加入包；维护者确认用途后才能补清单及可追溯文档引用。

## 随包资源用途

| 文件 | 用途与调用关系 |
| --- | --- |
| [debugger.py](../scripts/debugger.py) | MCP/CLI 入口、后端路由、私有服务与 ADB 转发管理 |
| [JdiDebugger.java](../scripts/JdiDebugger.java) | 独立 JDWP/JDI 引擎；debugger.py 首次使用时编译并启动 |
| [JdiExpression.java](../scripts/JdiExpression.java) | 表达式入口与严格类型转换；由 JdiDebugger 调用 |
| [JdiParser.java](../scripts/JdiParser.java) | 受限 AST、变量/字段/数组读写；由 JdiExpression 与 JdiDebugger 使用 |
| [setup_studio.py](../scripts/setup_studio.py) | 受控 Studio/插件计划、安装和回滚入口，操作仍需任务授权 |
| [test_debugger.py](../scripts/test_debugger.py) | 后端隔离、清理、真实 JVM/JDI 回归 |
| [test_enhanced_jdi.py](../scripts/test_enhanced_jdi.py) | 赋值、条件/日志、等待和展开等真实 JVM 增强回归 |
| [test_setup_studio.py](../scripts/test_setup_studio.py) | 临时假 IDE/插件与 mock 安装事务回归，不操作真实 Studio |
| [package_skill.py](../scripts/package_skill.py) | 清单、杂项过滤、链接/目录/资源引用门禁和原子打包 |
| [test_package_skill.py](../scripts/test_package_skill.py) | 污染目录、漏登记/漏引用、目录链接、缺失资源、压缩包读回回归 |

参考文档同样由主入口可达：[后端能力差异](backend-capabilities.md)、[独立 JDI 契约](standalone.md)、[Studio Android 参数](studio-android.md)、[Studio 环境准备](studio-setup.md)。Java 文件是运行必需源码，不应按文件扩展名当成无关资源删除。

三个 Java 源文件使用默认 package，与 debugger.py 的编译清单和 `java ... JdiDebugger` 启动类匹配。资源引用检查中的 package-convention 不构成修改 Java 包名的理由；需要调整命名空间时必须同步编译、启动和测试契约。

## 统一检查与打包

在 Skill 目录执行离线检查：

```bash
python3 -B scripts/package_skill.py check
```

期望输出包含以下字段；files 为清单中的实际文件数，excluded 列出本地存在但不会交付的杂项：

```json
{
  "status": "passed",
  "files": 18,
  "documents": 6,
  "referencedFiles": 18,
  "linksAndToc": "passed",
  "excluded": []
}
```

输出位置必须在 Skill 目录外，且不得覆盖已有文件：

```bash
python3 -B scripts/package_skill.py build --output /absolute/delivery/android-debugger.zip
```

build 的输出另含 archive、sha256、archiveReadback=passed。ZIP 只包含 `android-debugger/` 下的清单文件，不携带缓存、操作系统扩展属性、IDE 元数据或本地环境。SHA-256 用于核对这次交付的完整内容，不代表运行时验证通过。

## 开发与回归

执行 Python 入口使用 `python3 -B` 或 `PYTHONDONTWRITEBYTECODE=1`，避免测试在源码目录生成字节码。引擎编译、服务日志与安装暂存继续放在私有缓存或临时目录，不放进 Skill 正文目录。

新增脚本、源码或参考文档时，必须同时更新清单，并从 SKILL.md 或其可达文档提供 Markdown 链接；仅代码 import 或文件名文本不替代资源用途引用。超过 100 行的 references 文档必须包含 `## 目录`，覆盖各二级章节，所有锚点均能跳转。

维护回归入口：

```bash
cd scripts
python3 -B -m unittest test_package_skill -v
```

需要验证运行时改动时再执行对应 JDI/安装回归。打包检查和临时目录测试不要求设备、不连接 Studio，不替代 Android 真机验证。

## 失败处理

未登记文件、缺少资源、符号链接、失效链接、缺目录/锚点、孤立资源或缺输入输出示例都会返回 status=failed 和具体原因，并退出非零。先处理门禁原因再打包，不绕过清单或将所有文件一并纳入。

已知杂项可以在源目录清理，也允许保留在本地但被打包器排除。清理只针对确认的缓存/临时内容，不删除未登记的未知正文。打包失败会清理自己的临时 ZIP；已有交付文件保持原样。
