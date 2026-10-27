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

## 上一个状态：M8 模块系统，已交付并合并（2026-10-26）

- 种子 `docs/SPEC-SEED/Module.md`，设计 `docs/design/M8.md`，报告 `docs/reports/M8.md`。
- 真实验收 ALL PASS（$0.0463）。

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
