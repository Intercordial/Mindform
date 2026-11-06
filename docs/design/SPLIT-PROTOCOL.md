# 拆分准备：AgentProtocol 独立成仓库

> 已被取代（2026-11-06）：协议留在 Mindform，搬出去的是息壤（改名 Atoll）和演示（House），见 `docs/DECISIONS.md`
> 2026-11-06 两条。本文作为记录保留；第 2 节 kit 的切法在 AgentProtocol 重构时仍可参考。

用户 2026-11-04 的决定：把 agent 协议的设计和实现从 Mindform 切出来，作为 Intercordial 组织里一个单独的仓库。
本文是准备：新仓库装什么、kit 怎么切、名字和依赖方式、分几步走、每步怎样验收。它接着 `docs/design/SPLIT.md`
（2026-10-28 的四包拆分）写；协议本身见 `docs/design/AgentProtocol.md`，模块系统的母版见
`docs/design/ModuleSystem.lean`。

本文不创建远程仓库。在组织里建仓库、推送都是对外操作，要用户点头（CLAUDE.md 的硬约束）。

## 1. 新仓库装什么

| 部分 | 内容 | 来源 |
|---|---|---|
| 规范 | `spec/protocol.md`：AgentProtocol 的规范条文 `[AP-n]`；`spec/ModuleSystem.lean`：模块类型系统的母版 | `docs/design/AgentProtocol.md`、`docs/design/ModuleSystem.lean` |
| 参考实现（Python） | 类型、缓冲、schema 检查、签名与组合检查、环境基类、环境面的宿主与客户端、agent 面的客户端、运行时核心（接收、投递与确认、派发）；回合制适配层（非规范的可复用组件：收件箱、触发、限速、重试、预算） | kit 的一半（第 2 节）加上 mind 里运行时的通用部分 |
| 互通 | MCP 桥：环境作为 MCP 工具（[AP-58]），MCP 服务器作为环境（[AP-59]） | 新写 |
| 一致性套件 | 脚本化的对方加录制的对话（JSON lines），一侧是被测实现；每条 `[AP-n]` 有剧本或测试 | 新写 |
| 示例 | 一个最小环境、一个最小回合制 agent，各几十行，跑通一致性套件 | 新写 |

不装：密钥与签名（`keys`、`canon`）、日志脱敏（`redact`）、模块包与签名分发（`packages`、`modpkg`）、息壤、
心智体参考 agent（组织器、编码、路由、工具循环、模型后端）、Claude Code agent、演示、任何天野相关内容。
新仓库因此不受 the character license 许可约束。

## 2. kit 怎么切

kit 现在有两半（2026-11-04 的导入统计）：

| 文件 | 去向 | 要改的 |
|---|---|---|
| `clock.py` | 协议 | — |
| `perception.py` | 协议 | 去掉 `Trust`，加上来源 `origin`；引号工具 `quoted`、`one_line` 是给模型看的排版，搬进 mind |
| `rx.py` | 协议 | 溢出策略只剩 `drop_old:N`、`latest`（[AP-17]） |
| `schema_check.py` | 协议 | — |
| `module.py` | 协议 | 去掉 `many`、按接口搜索、`Tunable`（ModuleSystem.lean D1、D2；[AP-41]） |
| `env/base.py` | 协议 | `Tier` 改为片段的 `stability`；`instructions`/`observe` 改为片段（[AP-21]）；去掉 `confirm` |
| `env/compose.py` | 协议 | 只组合环境，显式绑定（[AP-25]） |
| `catalog.py` | 协议 | 去掉对 `packages` 的导入：目录的来源由调用方注入 |
| `env/remote.py`、`modhost.py` | 协议 | 实现 `mindform-env/1`（§8）；`modhost` 去掉对 `packages` 的导入，清单加载由 Mindform 一侧的薄包装传入；`remote` 的脱敏改为注入的钩子 |
| `keys.py`、`canon.py`、`redact.py` | 留在 mindform-kit | 息壤用得最多（`canon` 在息壤里有 10 个文件导入） |
| `packages.py`、`modpkg.py` | 留在 mindform-kit | 依赖协议包 |

切完以后，依赖方向是：协议包什么都不依赖（只用标准库）；mindform-kit、mind、xirang、house 都可以依赖它。
现在 `catalog` 和 `packages` 互相导入，这是唯一要先解开的环。

## 3. 名字、语言、许可证

需要用户定，下面是默认建议：

- **仓库名和包名。** 建议仓库 `Intercordial/mindform-protocol`，发行名 `mindform-protocol`，导入名
  `mindform_protocol`（顶层名，像息壤那样，不进 `mindform` 命名空间包）。线上协议名 `mindform-agent/1`、
  `mindform-env/1` 不变。改回：换名字只影响导入路径和仓库地址，线上格式不受影响。
- **规范的语言。** 建议规范条文用英文（与仓库其余规范一致，也方便外部使用者），设计说明和讨论可以保留中文。
- **许可证。** 新仓库没有天野相关内容，可以用宽松许可（例如 Apache-2.0）。用户决定之前不加 LICENSE，仓库保持
  私有。

## 4. 依赖方式

- **过渡期**：协议包是工作区成员 `packages/protocol`，`uv sync` 一起装，边界检查强制它不导入 Mindform 的任何包。
- **搬出之后**：Mindform 用 git 依赖钉在标签上：

  ```
  [tool.uv.sources]
  mindform-protocol = { git = "https://github.com/Intercordial/mindform-protocol", tag = "v0.1.0" }
  ```

  仓库私有，开发机和 CI 需要能读它的 git 凭据（`gh auth` 即可）。两边同时改时，在开发分支上临时改成
  `{ path = "../mindform-protocol", editable = true }`，合并前改回标签。

## 5. 步骤

| 步 | 内容 | 验收 |
|---|---|---|
| P0 | 协议草案、模块系统母版、本文（已完成，2026-11-04） | 母版 Lean 检查通过；协议文档经独立审阅并修订 |
| P1 | 用户定：AgentProtocol 设计说明第 11 节的待定问题；本文第 3 节的名字、语言、许可证 | 决定记入 `docs/DECISIONS.md` |
| P2 | 在本仓库新建工作区包 `packages/protocol`，按第 2 节把协议的一半从 kit 搬进去，先不改行为；解开 `catalog`↔`packages`；kit 依赖它；边界检查加上它；`[AP-n]` 进它的 `spec/` | 边界检查通过；协议包单独测试通过；全部测试和既有验收在假后端下通过 |
| P3 | 实现新形状（一个里程碑）：协议包里的运行时核心和两个线上协议；mind 的参考 agent；Claude Code agent；定义语言改成 `compose(agent=…, envs=[…])`；母版 Lean 去掉 Kind | 一致性套件全过；参考 agent 和 Claude Code agent 各跑通一次验收；既有验收改写后通过 |
| P4 | 搬出：`git filter-repo --path packages/protocol` 带历史建新仓库；用户同意后在组织里创建私有仓库并推送，打 `v0.1.0`；Mindform 改用 git 依赖，删掉 `packages/protocol` | Mindform 在只有 git 依赖的情况下全部测试和验收通过；新仓库单独 CI 通过 |

P2 是机械的搬家，风险小，先做可以早一点把边界钉住；P3 的行为变化都在新边界里发生。

## 6. 什么时候搬（P4 的触发条件）

协议还会改。搬得太早，每次改协议都要跨两个仓库发版。建议的条件：AgentProtocol 被采纳，参考 agent 和
Claude Code agent 都通过一致性套件，并且连续一两周协议包没有和 mind 一起改。在那之前留在工作区里。
