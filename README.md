# 个人 Agent Skills

共享技能在这个仓库维护。各台电脑通过 [Vercel skills CLI](https://github.com/vercel-labs/skills/blob/main/docs/commands.md) 从 GitHub 安装，独立选择要启用的技能。只在本机使用的内容放在仓库外。

## 新电脑

使用 Node.js 22.20+、Git 和 npx。先在仓库外运行以下命令，检查可用技能。

```sh
cd "$HOME"
npx skills@1.13.1 add windanti1997/skills --list
```

按需将下列项目合并到 `~/.config/skills/config.yaml`。这个排除表对本机其他仓库的同名技能也生效。要保留某项，删掉对应行即可。

```yaml
exclude:
  - grill-me
  - anti-overfit-collaboration
  - route-lock-guardian
  - agent-cli-delegation-partner
  - trellis-task-contract
```

```sh
npx skills@1.13.1 config validate -g
npx skills@1.13.1 add windanti1997/skills -g -s '*' -a codex claude-code gemini-cli cursor --symlink
npx skills@1.13.1 list -g
```

可调整 `-a` 后的名单。Codex、Gemini CLI、Cursor 共用 `~/.agents/skills`，Claude Code 使用 `~/.claude/skills` 下的链接。其他客户端见[官方目录表](https://github.com/vercel-labs/skills/blob/main/docs/agents.md)。安装后重新打开 Agent 会话。

## 发布与更新

在 Git 工作区修改共享技能，执行 `npx skills@1.13.1 add . --list --no-config` 检查全部入口。检查差异后手动提交并推送。安装目录是分发副本，直接修改可能在更新时丢失。

```sh
npx skills@1.13.1 check -g --source windanti1997/skills
npx skills@1.13.1 update -g --source windanti1997/skills
```

- 自动更新可在各机登录时及每 30 分钟运行上面的 update 命令，追加 `-y`。仅对信任的源开启。更新只作用于已安装的技能，Git 工作区保持独立。
- 新增技能时重跑上面的 add 命令，或把 `'*'` 换为指定名称。1.13.1 的 `update --discover` 不按本机排除表筛选，按需安装时避免使用。
- 要停用已安装的技能，先加入排除表，再用 `npx skills@1.13.1 remove 技能名 -g` 核对并移除。上游删除后也需要本机清理。

## 本机独占

在 `~/Projects/skills-local/<独有名称>/SKILL.md` 编写，名称避免与共享技能重复。私有源目录应放在 Git 和云盘同步范围外。以下命令只在有本机技能时执行，修改后重跑。

```sh
npx skills@1.13.1 add "$HOME/Projects/skills-local" -g -s '*' -a codex claude-code gemini-cli cursor --symlink --no-telemetry
```

本地路径没有远程更新源。技能内容会被使用它的 Agent 读取，凭据请保存在系统钥匙串等独立位置。

## 安装范围

| 范围 | 技能 | 使用边界 |
| --- | --- | --- |
| 全局 | diagnosing-bugs、android-debugger | 难复现故障与 Android 专项操作分别处理 |
| 全局 | technical-solution-design、grilling | 复杂技术方案与主动要求的逐题访谈 |
| 全局 | anti-overfit-reviewer、handoff | 深度证据审查和跨会话交接 |
| 项目 | trellis-task-contract | Trellis 任务验收 |
| 项目 | route-lock-guardian | 明确要求的长期项目边界核查 |
| 项目 | agent-cli-delegation-partner | 已获授权的外部委派 |

在目标项目根目录执行以下示例。按名称选择项目技能，使用 --no-config 避开全局排除表。项目安装独立更新。

```sh
npx skills@1.13.1 add windanti1997/skills -p -s trellis-task-contract -a codex claude-code gemini-cli cursor --no-config --symlink
npx skills@1.13.1 update -p --source windanti1997/skills
```

如需仅在本机试用本地开发版，可把源改成仓库绝对路径并加 --no-lockfile --no-gitignore。此时更新需重新安装。依赖 Git 跟踪的安装应在发布后使用 GitHub 源。

## 维护

- [全局偏好](docs/global-preferences.md) 可合并进各客户端规则文件，保留原有项目规则。旧版 anti-overfit-collaboration 和 grill-me 已归档，原访谈入口由 grilling 承担。
- [任务选择](workflow/workflow.md) 说明何时使用专门工具。入口只保留决策和边界，把条件性细节放入各自的 references。
- [评测记录](evals/README.md) 区分结构检查、选择模拟和实际回答。调整描述时同时检查应触发和不应触发的场景。
