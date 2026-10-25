# 进度

## 当前：M0 核心循环（纯文本）——收尾中

已完成
- 决策 D1–D7 全部确认（见 DECISIONS.md），私有仓库 `Intercordial/Mindform` 已建。
- 核心运行时：反应式缓冲、感知与信任、环境模块与组合（含 functor 依赖）、数据驱动的上下文组织器（分层、缓存断点、增量历史）、自写工具循环、JSONL 日志与脱敏、花费账本与 $50 硬上限、时间 / 用户 / 自身环境、CLI。
- LLM 后端：假后端、Anthropic（Opus 5.5 / Haiku 5.5，服务端 fallback）、DeepSeek（deepseek-flash）。冒烟测试：第二次调用的缓存命中率 Claude 94%，DeepSeek 91%。
- 宪章（英文）和三个 prefab（天野、铃、奈奈，中文人格）。
- 规范 `spec/`：35 条编号规范，每条都有一致性测试（元测试强制检查）。
- 测试 106 个全部通过；`scripts/accept_m0.py` 假后端六条验收全部通过。

进行中
- M0 `--real` 验收（Opus 5.5）。
- M4 前端原型（three.js 房间 + VRM 角色）由并行 agent 制作。

下一步
- 独立审查（codex + subagent），修复问题，写 `docs/reports/M0.md`，push。
- M1：交流环境（本地 relay）+ 伙伴心智体（铃、奈奈）互发消息。

已知问题
- 无。

## 花费
见 `uv run mindform cost`（账本 `var/ledger.jsonl`）。
