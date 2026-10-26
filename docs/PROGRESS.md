# 进度

## 当前：M7 Xirang，规范草案已完成，待实现（2026-10-26）

- 规范草案：`spec/draft/xirang.md`。标 (M7) 的条文是 M7 的范围；标 (M8)/(M9) 的是以后的设计。
- 设计选择已和用户逐项确认，记录在 `docs/DECISIONS.md` 的 2026-10-26 "Xirang" 各条。
- 讨论背景（链游调研、激励模型的推导）在 `PRIVATE/Xirang.md`，被 gitignore，只在本机。
- 下一步（交给实现 agent）：
  1. 写 `docs/design/M7.md`：注册表与地块协议的线格式、`World` → 地块服务器、`WorldEnv` → Xirang 环境、网页按类型渲染、QuickJS 脚本宿主。
  2. 实现 (M7) 条文；每实现一条，就把它移到 `spec/xirang.md` 并加一致性测试，编号不变。
  3. `scripts/accept_m7.py`：至少覆盖申领与相邻规则、转让需接受、失效成废墟并被继承、两块地之间切换、脚本限额与原子性、管家权力边界、心智体在陌生地块不被唤醒。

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
