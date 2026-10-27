# 进度

## 当前：M7 Xirang，已交付（2026-10-27）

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
- 成本设置：对话用 Sonnet 5.5（不开 fast mode），后台用 Haiku 5.5。

## 需要用户做的

- 如果还没改：更新 vault 记录 `~/vault/assets/1-projects/Mindform.md` 的 `remote` 和 `backed-up` 两个字段。
- 可选：
  - 在 macOS 上实测桌宠；
  - 铃的声线要不要换（见 M6 报告的"需要你决定的"）。

## 花费

`uv run mindform cost`（账本 `var/ledger.jsonl`）。截至 2026-10-27：$9.73 / $50。
