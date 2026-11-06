# 进度

## 当前：清理完毕；协议包以 InteractionGraph 为底，设计未定，不动工（2026-11-06，标签 `pre-protocol` = ca5e961）

- 本地残留、`var/`、`runs/` 已删，书库搬到 House，House 的模块网站删除（DECISIONS 2026-11-06「清理本仓库」
  「清理（续）」）。pytest 420 过，ruff 干净；untested 只剩 kit 的 26 条（其中 [S-15] 描述的模块网站已不存在）。
- 做法（用户 2026-11-06 同意）：新的协议包从零写，不迁就旧结构；旧的 kit 与 mind 只当材料，需要的文件整个搬过去
  再改，没人导入时删掉。`packages/` 在协议包起来之前不动。
- 协议 v1 以 InteractionGraph（反应式图，草案 1）为底（用户的决定，DECISIONS 同日）。用户明确：设计决定还没完全
  定下来，先不要开始做。下一步是和用户把设计谈定（草案 4 的条目哪些留、星形在图里是什么、构造层、第 11 节其余
  问题），之后才写 M13 的设计与实现。
- 待用户：House 分支 `remove-module-site`（9a4e61f）要不要快进进 House 的 main。

## 上一个状态：拆成三个仓库，下一步做 AgentProtocol（2026-11-06，分支 `worktree-split-2`）

- 息壤改名为环屿 / Atoll（DECISIONS 2026-11-06）。Atoll 与 House 已作为快照搬出（`/data/Atoll`、`/data/House`，各一个导入
  提交，都不保证能跑）；本仓库只剩 kit 与 mind。
- 本仓库：pytest 423 过，ruff 干净，`spec/lean` 的 `lake build` 通过。因 house 离开没有测试的 27 条在 `spec/untested.txt`。
- 远程：`Intercordial/Atoll`（`import` 分支，02fa93f）、`Intercordial/House`（`import` 分支，77421e1），都是私有。
- 待用户：把两个新仓库的 `import` 分支设为 main；把本分支快进进 main。
- 下一步：AgentProtocol。需要用户先定设计说明第 11 节的待定问题，以及 v1 以草案 4（星形）为准、InteractionGraph 搁置、
  恰好一个 agent（2026-11-06 讨论里的建议）。
- 已知：kit 与 mind 里还有 xirang 字样（签名域、`xirang_signers()` 等），随重构去掉；`modules_golden.json` 暂无回放测试。

## 上一个状态：AgentProtocol 设计与协议独立成仓库的准备（2026-11-04，分支 `worktree-m12-lean` 提交 b505d15；用户 2026-11-06 指示快进合入 main）

- 模块系统母版 `docs/design/ModuleSystem.lean`：D1–D4（只用显式绑定、去掉 many、内核接口走上下文、搜索只是写作工具），
  Lean 检查通过。主检出的同名文件仍是旧版，需要复制过去。
- 协议规范 `docs/design/AgentProtocol.md`（草案 4，59 条）：心智体 = 运行时 + 一个 agent + 一组环境；agent 对外
  只是感知流到动作流；类型、来源、组合检查、接收与至少一次的投递、动作派发、`mindform-agent/1` 与
  `mindform-env/1`、MCP 映射。设计说明 `docs/design/AgentProtocol-notes.md`：信任、binary、媒体压平、唤醒的取舍，
  回合制适配层，参考 agent，迁移，待定问题。
- 拆分准备 `docs/design/SPLIT-PROTOCOL.md`：新仓库装什么、kit 怎么切、名字与依赖方式、P0–P4 步骤。P0 完成。
- 交互规范 `docs/design/InteractionGraph.md`（草案 1，48 条）：反应式图，节点、端口、边、值、保证与 `mindform-graph/1`；构造层之后另写。
- 观测信号接口 `docs/design/GraphSignals.md`（草案 1，25 条）：与库无关，报告一阶视图与活动，供实时可视化与录制回放。
- 查看器项目 Reacting：私有仓库 `Intercordial/Reacting`，本地 `~/vault/assets/1-projects/Reacting`（首个提交 7232d6b，设计与信号接口，尚无代码）。
- 待用户：AgentProtocol 设计说明第 11 节的待定问题；新仓库的名字、规范语言、许可证；之后做 P2（工作区包 `packages/protocol`）。
- 决定：`docs/DECISIONS.md` 2026-11-04 各条（模块系统简化、AgentProtocol 与拆分、信任、binary、唤醒、媒体压平、交互层与构造层、可视化信号接口）。

## 上一个状态：M12 Lean 规范，待用户审陈述（2026-10-28，分支 `worktree-m12-lean`；用户 2026-11-06 指示随分支合入 main）

- 报告 `docs/reports/M12.md`；陈述摘要 `docs/reports/M12-statements.md`（546 定义、330 定理、0 sorry、2 公理）；验收 `scripts/accept_m12.py` 7/7。
- 独立审查的全部问题已修复（`f8f70cc`）。待用户：审定义与定理陈述；决定 canon 大小数的界、`verify_sound` 措辞、是否投入进展 / 保持定理。

- 设计：`docs/design/M12.md`；决策：`docs/DECISIONS.md` 2026-10-28 "M12 Lean 规范"。
- 内容：`spec/lean/`（Module、Definition、Canon、Xirang/Registry、Xirang/Plot、Golden 导出）；黄金集差分（pytest、node）；Markdown 条文链接到 Lean 声明；`docs/reports/M12-statements.md` 给用户审。
- 顺序：L1（项目、Module、Definition、黄金集框架）∥ L2（Canon、Registry）→ L3（Plot）→ L4（陈述审定、独立审查、报告）。

## 上一个状态：SPLIT-1 一个仓库里的四个包，已合入 main（2026-10-28，分支 `worktree-split-1` 快进）

- 仓库已转到组织 Intercordial（心际穿越）：`Intercordial/Mindform`，私有；本地 `origin` 已改。本地 main 领先远程
  10 个提交，没有推送 main。
- 布局：`packages/kit`（模块系统）、`packages/mind`（心智体）、`packages/xirang`（息壤，导入名 `xirang`）、
  `apps/house`（演示和 `mindform` 命令），`world/plots` 是世界实例。`uv sync` 装全部。
- 边界由 `tests/test_boundaries.py` 强制；每个包的测试能在只装它和它的依赖的环境里通过；规范按包拆开，
  `tests/test_spec_coverage.py` 加上每包的 `spec/covered-downstream.txt`（棘轮）。
- 设计 `docs/design/SPLIT.md`；决定 `docs/DECISIONS.md` 2026-10-28 两条；报告 `docs/reports/SPLIT-1.md`；
  验收 `scripts/accept_split1.py`。
- 已有的 worktree 和分支要按新布局变基（`src/mindform/x.py` 现在在某个包的 `src/mindform/` 下，
  `mindform.xirang` 改名 `xirang`）。
- 用户决定：先不做独立项目，第二步（搬成独立仓库）暂缓；边界硬化已合入 main。还待定：许可证。
- 合入后要做：在主检出里 `uv sync`（包布局变了）；之前起的模块网站（`mindform modules serve`）要重启。

## 上一个状态：三个分支合入 main（2026-10-28，集成分支 `integrate-1028`）

- `fix-xirang-tz`：主人的地块用主人的时区（原来模板写死 UTC+8）。
- `config-sonnet-heartbeats`：demo 的心跳改用 Sonnet 5.5、effort high，后台每次唤醒上限 $0.5（用户的要求；DECISIONS 里估算常开每天约 $10–20）。
- `worktree-m11-modtool`：M11 第 5 波，模块网站（`mindform modules serve|export`、SSE、Agent API、`guard.py`）及页面端。
  合并前做了独立审查，成立的问题在集成分支上修复（4df5161，见 `docs/reports/M11.md` 第 5 波一节）。
- 做法与结果：见 DECISIONS "2026-10-28 三个分支合入 main"。

## XR（Vision Pro）已合入 main（2026-10-27，分支 `xr-into-main` 快进，f9e806e）

- XR-1 在分支 `xr`（基于 M7 之前的 a98c1d6）上完成：WebXR 沉浸模式、目光加捏合、3D 标签和面板、空间音频、主人在场、遥测、IWER 测试。报告 `docs/reports/XR-1.md`。
- XR-2 把它移植到 Xirang 之后的 main（合并提交 a4ef162，做法同 R1 合入 main）。报告 `docs/reports/XR-2.md`；设计 `docs/design/XR.md` 第 11 节；决定 `docs/DECISIONS.md` 2026-10-27 "XR 合入 main" 和 "XR-1 的自主决策"。
  - 服务器：`xr.py`（Gateway 里的 `XRHub`：主人的 XR 身体、`xr_pose` / `point` / `gesture`、遥测 `runs/xr/`、`reload`），`presence.py`（纯逻辑：追踪、点名 [R-3]、附注），`env/presence.py`（M8 函子 `presence`）；规范 `spec/presence.md` [R-1..R-7]。
  - 网页：`web/src/xr/` 接到 `PlotView` / `WorldView` 上；`web/e2e/xr.mjs`；`tests/test_xr_browser.py`（要主动打开：`MINDFORM_BROWSER=1`）。
  - 独立审查（服务器、网页各一位）：14 条成立，全部修复（ab98f33）。
- 测试：pytest 1439 个通过（浏览器测试默认跳过），node 70 个；浏览器测试单独跑通过（约 3 分 20 秒）。
- 合入 main 前另一个会话独立复验：pytest 1439 通过、ruff 干净、node 70、tsc 与构建通过、`accept_xr.py` 假后端 7/7（含浏览器端到端），$0。
- 需要主人做的：戴上 Vision Pro 试一次（`docs/GUIDE.md` 4b 节，XR-1 报告第 10 节的清单）；已经出生的心智体要在 `mind.toml` 的 `[envs] enabled` 里加上 `"presence"`。要决定的事见 XR-2 报告第 4 节。

## M11 模块工具与模块管理，已合入 main（2026-10-27，分支 `worktree-m11-modtool`）

- 第 5 波（网站工具，设计 §10，2026-10-28 合入 main）：`src/mindform/modsite.py`（`HomeSource` 轮询 + `HouseSource` + `Site` + SSE + Agent API + 静态导出）、`src/mindform/guard.py`（从 Gateway 抽出的 [W-10] 守卫，Gateway 行为不变）、`mindform modules serve|export`（`--open` 是 `serve --open` 的别名）、规范 [S-15]、`tests/test_modsite.py`（11 个）、验收第 8 项。页面端（路由、首页视图、SSE 客户端、导出模式）在 `web/src/modules/`；服务器与页面的契约见 `modsite.py` 模块文档和 `/api/docs`。决策：DECISIONS "M11 W5 site"。
- 报告：`docs/reports/M11.md`（末尾一段记录合入 main 时的适配）。验收 `scripts/accept_m11.py` 全过；独立审查的全部问题已修复。
- 工具已发布：https://claude.ai/artifact/Me7LoaE8WiNepnSTK4KSHs
- 设计：`docs/design/M11.md`；决策：`docs/DECISIONS.md` 2026-10-27 "M11" 各条，以及 "M11 合入 main：genome → definition"。
- 内容：分析工具（VisualProof 风格、闭包、what-if、diff、导出；TypeScript + Vite 单文件）；模块包清单、`Catalog.load`、五级检查、能力声明；签名分发（publish / install）；最小进程外模块宿主（`library` 示范）；报告 v2；规范 [S-9..14]。
- 合入 main 时的适配（R1 + R2 + M7 第 4–5 波之后）：报告 v2 里的 `genome` / `genomes` 改为 `definition`（R2 的 `definition_of`）和 `definitions`（每个存储版本的定义求值出的静态计划，v0 是运营者的设计）；`kernel.design` 改为 `mind` 接口；`native` 编码不复存在（钉住计划的 codec 是 `meta`）；网页工具接受新旧两种报告（历史标为 "design v<n>"）；验收第 5 项改为 R2 的 `design.propose(add=["board"])` + commit。
- 合并后：pytest 1400、node 41、ruff 干净；`accept_m11`、`accept_r2`、`accept_m8`（第 6 项改读 schema 2）、`accept_r1` 假后端全过。

## M7 Xirang，已交付（2026-10-27）

- 报告：`docs/reports/M7.md`。规范：`spec/xirang.md`（M9/M10 的部分在 `spec/draft/xirang.md`）。设计：`docs/design/M7.md`，实现记录在第 18–22 节。
- 决策：`docs/DECISIONS.md` 的 2026-10-26 "Xirang" 各条（和用户确认过的），以及 "M7 Xirang 实现中的自主决策"。
- 验收：`scripts/accept_m7.py`，假后端 9/9，真实（Sonnet 5.5）10/10，$0.0632，日志在 `runs/accept_m7/20261027-050014`。
  旧验收（m4–m6、m8）已移植到新架构，假后端全部通过。
- 测试 1311 个（含 M8、R1、R2），全部离线；规范 172 条，每条都有一致性测试。
- 合并：M8、R1、R2 都已按用户的确认合进 main（main = 5cf75be 加 M7 报告）。
- 已知问题和需要用户决定的事：见报告的最后两节。

## R2 高阶函子与不动点：已合入 main（2026-10-27，分支 `r2-fix` 快进，5cf75be）

- 设计：`docs/design/R2.md`（第 13 节是设计审查）；报告：`docs/reports/R2.md`；决定：`docs/DECISIONS.md` 2026-10-27 的 R2 各条。
- 内容：心智体是其定义的不动点（`def mind(me: Self) -> Mind`，内核打结，[D-1..10]）；高阶函子（`Fn[A, B]`）；
  design 环境 `Redesign : Fn[Self, Env]`（show / propose / trial / commit / rollback）；试运行；只用 meta 编码；
  组织器策略属于设计（`organizer.toml` 为只读镜像）；`mindform design`。
- 验收：`scripts/accept_r2.py` 假后端 10/10；真实（Sonnet 5.5）全部通过，天野自己 show → propose → trial → commit，$0.10。
  其余验收（m0–m8、r1）假后端全部通过。测试 1283 个。
- 独立审查：设计审查 17 条、代码审查 21 条，全部处理（`tests/test_review_r2.py`）。
- 合并：Xirang-impl 审阅它对 Xirang 文件的改动、在独立检出上跑通全部测试后，按用户的确认快进 main。

## 上一个状态：M8 模块系统，已交付并合并（2026-10-26）

- 种子 `docs/SPEC-SEED/Module.md`，设计 `docs/design/M8.md`，报告 `docs/reports/M8.md`。真实验收 ALL PASS（$0.0463）。

## R1 运行时：已合入 main（2026-10-27，分支 `r1-into-main` 上的合并提交，`r1-m8` → main）

- 设计：`docs/design/R1.md`（移植到 M8 见 §12.1，搬到 Gateway 见 §8.4.1）；报告：`docs/reports/R1.md`；决定：`docs/DECISIONS.md` 2026-10-26/27 的 R1 各条，以及"R1 合入 main"。
- 内容：
  - 对话会话（跨唤醒复用上下文，按策略重组，长度触发前 flush）；
  - 可打断的激活与后台让出；
  - 用保护条件代替步数上限；
  - 思维即独白；
  - 内核提供 `context@1`；
  - 模块上下文段（`module:<m>/<s>`）；
  - 免提注意力与打断（假设戴耳机）。
- M7 第 3 波删掉了 `World`，R1 在 `world.py` / `env/world.py` 里的改动搬到了：
  - 注意力：`Gateway.attention`，`Gateway.dispatch_utterance(text, hands_free)`、`voice(text, mode)`、`user_say`、`_on_said`（`spoke`）；`user_say(..., to=)` 变成 `Gateway._to(text, plot, minds, strict)`；
  - 名字匹配：`Gateway._calls` / `_addressed(strict)` / `_named_minds(strict)`，心智体一侧 `XirangEnv._named`、`_addressees`；
  - 打断：`Gateway.barge_in`（`_lines` / `_on_air` 在 say 广播之后登记），地块服务器新的会话请求 `cut`（`PlotServer._rq_cut`，只有 operator 能发；排队的话返回 `speech_cut`），`PlotClient.cut`；
  - 被打断的提示：`XirangEnv.cut_off` / `take_note`（格式在 `attention.interrupted_note`），由语音模块或 `_on_said` 带给心智体；
  - 主人的 say 带 `to` 时心智体只看 `to`；`to: []` 表示对谁都不说。
- 验收：`scripts/accept_r1.py` fake 10/10（第 10 项改用 house 的 Gateway）；`accept_m0`…`m6`、`accept_m8` fake 全部通过；网页类型检查、构建和单元测试通过。
- 已知问题：别的 house 的观看者收不到 `speech_cut`（地块服务器不推送打断）；地块服务器不支持 `cut` 时，观看者照样停下，但发言权不归还。
- `XirangEnv` 如果想在换地块后让对话重新组织，可选依赖 `context@1`（`NEEDS_CONTEXT` + `ask_reorganize`），还没做。
- 需要主人做的：按 R1.md §9 更新宪章的措辞（宪章由主人手写）。

## 更早：M0–M6，已交付（2026-10-25/26）

- M0–M5 的报告在 `docs/reports/`，总结在 `docs/reports/FINAL.md`。
- M6 报告在 `docs/reports/M6.md`：春庭、主动性、表现力、热插拔、deep embedding 与 Redesign 函子、Claude Code 环境。真实验收 7/7。
- 成本设置：对话用 Sonnet 5.5（不开 fast mode，effort medium），后台（心跳等）也用 Sonnet 5.5，effort high（2026-10-27 起，之前是 Haiku 5.5 low）。

## 需要用户做的

- 如果还没改：更新 vault 记录 `~/vault/assets/1-projects/Mindform.md` 的 `remote` 和 `backed-up` 两个字段。
- 可选：
  - 在 macOS 上实测桌宠；
  - 铃的声线要不要换（见 M6 报告的"需要你决定的"）。

## 花费

`uv run mindform cost`（账本 `var/ledger.jsonl`）。截至 2026-10-27：$9.73 / $50。
