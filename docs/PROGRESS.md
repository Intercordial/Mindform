# 进度

## 当前：M7 Xirang，已实现；第 1–4 波完成，下一步是第 5 波（2026-10-27）

- **范围**：规范草案 `spec/draft/xirang.md` 里标 (M7) 的条文。晋升后的规范是 `spec/xirang.md`，草案只保留 (M9)/(M10) 的部分。
- **设计**：`docs/design/M7.md`，是各模块之间的契约。实现记录在第 18–21 节。
- **决策**：
  - 和用户确认过的：`docs/DECISIONS.md` 的 2026-10-26 "Xirang" 各条；
  - 实现中自主做的：同一文件末尾的 "M7 Xirang 实现中的自主决策"。
- **已完成**（每个模块实现后都有独立审查和修复）：
  - 基础：canon、geometry、sky、ScopedSigner、[I-18]、`ManualClock`、地块模板。
  - 第 1 波：
    - 注册表（records / registry / node / regclient）；
    - 地块模型与标准词表（vocab / plotinfo / assets / `world/vocab/std`）；
    - 脚本宿主（QuickJS 子进程）；
    - 网页按类型渲染（观看者协议 v2）。
  - 第 2 波：地块接口（protocol / plotserver / plotclient），测试辅助 `tests/xirang/fixtures.py`。
  - 第 3 波：
    - Xirang 环境（`env/xirang.py`，M8 的函子形式）；
    - 主人窗口 Gateway、部署（seed）、house、CLI（`--registry-port`、`--plot-port`、`--xirang-public`，`mindform xirang plots|log`）；
    - W/V 测试和旧验收脚本移植到新架构；`World`、`world/studio.json`、`world/ambient.json` 删除。
  - 第 4 波：
    - 规范晋升（`spec/xirang.md`、world / identity / voice_vision 的改写），一致性测试改用 `@pytest.mark.spec("X-n")`；
    - `scripts/accept_m7.py`（假后端）；
    - 文档：GUIDE 换成 Xirang，`world-protocol.md` 标为历史，AGENTS.md 和 README 的布局与命令，DECISIONS。
- **测试**：1074 个（2026-10-27 第 4 波文档审查时 `pytest --co` 的计数；本波的一致性测试还在加，最终数以收尾时为准），全部离线。
- **下一步**：
  - 第 5 波：独立审查（几个不看结论的审查者）、修复、再审；
  - `accept_m7.py --real` 跑一次真实验收：主人请 Sora 去东边草地，在井边说一句话再回来；
  - 写 `docs/reports/M7.md`；
  - 在 MacBook 上看一遍多地块的观感和帧率。
- **已知问题**（细节见设计第 15、19.4、21 节）：
  - 探测证据：M7 里运行注册表节点的人（管家）能伪造，M9 的多方探测解决。
  - 发言权：一个访客用一句 2000 字的话，最多能占住一个区域的发言权约 9.6 分钟。
  - 跨世界重放：动作没有绑定 world id，M9 前要加。
  - 大批量建造：上千个元素的建造会阻塞事件循环 0.1–0.5 s。
  - 换手：资源包不随换手迁移；转让的内容以发起时的快照为准。
  - AI 标记：只在注册表登记、会话里不出示证书的 agent 没有"AI"标记。
  - 证书：运行中不会续期（有效期 365 天，每次 `up` 重新签发）。
  - 脚本 worker 只用 RLIMIT 限制资源，不是完整的操作系统沙箱。
  - 待查（第 5 波）：心智体的地失效后，感知里说"宽限期内可以 restore"，但环境没有 restore 工具。宽限期内她拿不回这块地，只有主人的地会在 `up` 时自动 restore。
  - 待查（第 5 波）：`seed.ensure_records` 只把主人的地指到地块服务器的当前 endpoint；换了 `--plot-port`（或改变绑定地址）后，心智体自己的地还登记着旧 endpoint，地块服务器不服务它们，7 天后失效。XirangEnv 没有发 `update` 记录的路径。

## 上一个状态：M8 模块系统，已交付并合并（2026-10-26）

- 种子 `docs/SPEC-SEED/Module.md`，设计 `docs/design/M8.md`，报告 `docs/reports/M8.md`。真实验收 ALL PASS（$0.0463）。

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
