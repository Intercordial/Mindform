# 进度

## 当前：M7 Xirang，实现中（2026-10-26）

- 规范草案：`spec/draft/xirang.md`。标 (M7) 的条文是 M7 的范围；标 (M8)/(M9) 的是以后的设计。
- 设计选择已和用户逐项确认，记录在 `docs/DECISIONS.md` 的 2026-10-26 "Xirang" 各条。
- 讨论背景（链游调研、激励模型的推导）在 `docs/SPEC-SEED/Xirang.md`（规范种子，用户的文档）。
- 设计：`docs/design/M7.md`（第二版，吸收了安全、规范符合性、可实现性三份独立审查）。实现顺序见其第 16 节。
- 已完成：`src/mindform/xirang/` 的 canon（规范编码、按用途限定的签名能力）、geometry、sky；身份环境的 xirang 签名能力和 [I-18]
  声明的域分隔；`ManualClock`；地块模板 `world/plots/house.json`、`meadow.json`（`scripts/convert_studio.py` 生成）。
- 进行中：第 1 波（注册表、地块模型与标准词表、脚本宿主、网页），每个模块实现后有独立审查。
- 之后：第 2 波地块服务器；第 3 波 Xirang 环境、Gateway、house/CLI、移植 W/V 测试和旧验收脚本；第 4 波规范晋升
  （`spec/xirang.md`）、一致性测试、`scripts/accept_m7.py`、文档（含 AGENTS.md 的布局一节）；第 5 波独立审查与修复。

## 并行：R1 运行时（分支 `r1-runtime`，worktree `.claude/worktrees/r1`），已完成；等 M8 合入后移植（R1.md §12）

- 设计：`docs/design/R1.md`；报告：`docs/reports/R1.md`；决定：`docs/DECISIONS.md` 2026-10-26 的 R1 各条。
- 内容：
  - 对话会话（跨唤醒复用上下文，按策略重组，长度触发前 flush）；
  - 可打断的激活与后台让出；
  - 用保护条件代替步数上限；
  - 思维即独白；
  - Module 改名（分阶段）；
  - 内核模块 `context@1` 与模块上下文段；
  - `mindform modules` 可视化；
  - 免提注意力与打断（假设戴耳机）。
- 验收：`scripts/accept_r1.py`，fake 10/10；真实结果见报告。
- **与 M7 合并时注意：**
  - `world.py` 里的注意力和打断要搬进 `gateway.py`，见 R1.md §8.4。要搬的东西：
    - `Attention` 的构造；
    - `_dispatch_utterance(text, hands_free)`；
    - `user_say(..., to=...)`；
    - `barge_in(agent)` 和 `_on_air`；
    - 只在 say 广播之后登记可打断的那句话；
    - `World.addressed(..., strict=...)`。
  - M7 新写的模块（`env/xirang.py`）继承 `Module`（`Env` 仍是别名）；组织器来源用 `module:*`。
  - M7 改 `assembly`/`genome` 时保留内核模块 `context`（`genome.KERNEL`，assembly 忽略 `envs.enabled` 里的 `context`）。
  - M7 合入后，完成改名的剩余部分：包 `env/` 改为 `modules/`、具体类名、持久化键的迁移。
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
