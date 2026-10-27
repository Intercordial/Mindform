# 进度

## 当前：M7 Xirang，实现中（2026-10-26）

- 规范草案：`spec/draft/xirang.md`。标 (M7) 的条文是 M7 的范围；标 (M9)/(M10) 的是以后的设计（M8 是模块系统）。
- 设计选择已和用户逐项确认，记录在 `docs/DECISIONS.md` 的 2026-10-26 "Xirang" 各条；讨论背景在 `docs/SPEC-SEED/Xirang.md`。
- 设计：`docs/design/M7.md`。第二版吸收了三份独立审查；实现记录在第 18、19 节；第 3 波按 M8 接口的约定在第 20 节。
- 已完成（每个模块实现后都有独立审查和修复）：
  - 基础：canon、geometry、sky、ScopedSigner、[I-18]、`ManualClock`、地块模板；
  - 第 1 波：注册表（records / registry / node / regclient）；地块模型与标准词表（vocab / plotinfo / assets / `world/vocab/std`）；
    脚本宿主（QuickJS 子进程）；网页按类型渲染（观看者协议 v2）。
  - 第 2 波：地块接口（protocol / plotserver / plotclient），测试辅助 `tests/xirang/fixtures.py`。
  - certify 需要 agent 同意；只有失效的废墟会被暂停冻结并延长宽限期。
- M8（模块系统）已合并进 main（f1d7612，用户同意在第 2 波之后合并）。
- 进行中：第 3a 波，Xirang 环境（F）和主人窗口 Gateway / 部署 / house / CLI（G）。
- 之后：
  - 第 3b 波：移植 W/V 测试和旧验收脚本，删除 `World`；
  - 第 4 波：规范晋升（`spec/xirang.md`）、一致性测试、`scripts/accept_m7.py`、文档（含 AGENTS.md 的布局一节）；
  - 第 5 波：独立审查与修复，然后写报告。
- 已知风险（设计第 19.4 节）：访客可以独占发言权、动作没有绑定 world、大批量建造会阻塞、资源包不随换手迁移。

## 并行：R2 高阶函子与不动点，设计完成，语言核心已实现（2026-10-27，分支 `r2-fix`，worktree `.claude/worktrees/r2`）

- 设计：`docs/design/R2.md`（第 13 节是独立设计审查的 17 条及处理）；决定：`docs/DECISIONS.md` 2026-10-27 的 R2 各条。
- 已完成（W2）：`src/mindform/definition/`——语法子集与规范形式、类型（接口类型、交、`Fn`、`Mind` / `Self`、子类型）、
  类型检查、符号求值到计划、上下界（严格 / 宽松）、版本存储与旧基因组迁移；`spec/definition.md` [D-1..5, 8, 10]；
  `tests/test_definition.py`。
- 等待：M7 第 3a/3b 波提交（Xirang-impl 完成后通知）；R1（`r1-m8`）合入 main（需要用户同意）。之后基于 main 做
  W1（只留 meta）、W3（接入 Mind、内核 `mind v1`、design 环境重写）、W4（trial）、W5（验收、审查、报告），
  在 M7 两波之间合入 main。

## 上一个状态：M8 模块系统，已交付并合并（2026-10-26）

- 种子 `docs/SPEC-SEED/Module.md`，设计 `docs/design/M8.md`，报告 `docs/reports/M8.md`。
- 真实验收 ALL PASS（$0.0463）。

## 并行：R1 运行时，已移植到 M8（分支 `r1-m8`，worktree `.claude/worktrees/r1`），待合并

- 设计：`docs/design/R1.md`（移植结果见 §12.1）；报告：`docs/reports/R1.md`；决定：`docs/DECISIONS.md` 2026-10-26/27 的 R1 各条。
- `r1-m8` = M8 分支（含 main 的 M7 第 1 波）+ R1。合入顺序：先合 M8（快进），再合 `r1-m8`；也可以直接合 `r1-m8`，它已经包含 M8。
- 内容：
  - 对话会话（跨唤醒复用上下文，按策略重组，长度触发前 flush）；
  - 可打断的激活与后台让出；
  - 用保护条件代替步数上限；
  - 思维即独白；
  - 内核提供 `context@1`；
  - 模块上下文段（`module:<m>/<s>`）；
  - 免提注意力与打断（假设戴耳机）。
- 验收：`scripts/accept_r1.py`，fake 10/10；真实结果见报告。
- **与 M7 第 3 波的配合：**
  - `world.py` 里的注意力和打断要搬进 `gateway.py`，见 R1.md §8.4。要搬的东西：
    - `Attention` 的构造；
    - `_dispatch_utterance(text, hands_free)`；
    - `user_say(..., to=...)`；
    - `barge_in(agent)` 和 `_on_air`；
    - 只在 say 广播之后登记可打断的那句话；
    - `World.addressed(..., strict=...)`。
  - `XirangEnv` 如果想在换地块后让对话重新组织，可选依赖 `context@1`（`NEEDS_CONTEXT` + `ask_reorganize`）。
- 需要主人做的：按 R1.md §9 更新宪章的措辞（宪章由主人手写）。

## 上一个状态：M6 完成（2026-10-26），已交付

- M0–M5：2026-10-25 交付，报告在 `docs/reports/`，总结在 `docs/reports/FINAL.md`。
- M6（试玩反馈后的一轮）：春庭、主动性、表现力、热插拔与签名类型、deep embedding 与 Redesign 函子、Claude Code 环境。
  - 报告：`docs/reports/M6.md`；设计：`docs/design/M6.md`。
  - 真实验收（Sonnet 5.5）7/7。
- 测试 269 个，规范 103 条（每条都有一致性测试，编号不得重复）。
- 成本设置：对话 Sonnet 5.5（不开 fast mode），后台 Haiku 5.5。

## 下一步（可选）
- 在 MacBook 上确认春庭的帧率和观感（服务器没有 GPU）。
- 在 macOS 上实测桌宠。
- 铃的声线是否要换（见 M6 报告的“需要你决定的”）。

## 需要用户做的
- 更新 vault 记录 `~/vault/assets/1-projects/Mindform.md` 的 `remote` 和 `backed-up` 两个字段（如果还没改）。

## 花费
`uv run mindform cost`（账本 `var/ledger.jsonl`）。截至 M6 交付：$8.54 / $50。
