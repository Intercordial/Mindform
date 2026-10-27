# 进度

## 当前：M11 模块工具与模块管理，完成，待合并（2026-10-27，分支 `worktree-m11-modtool`）

- 报告：`docs/reports/M11.md`。验收 `scripts/accept_m11.py` 全过；独立审查的全部问题已修复；测试 1156、node 38、规范 118 条。
- 工具已发布：https://claude.ai/artifact/Me7LoaE8WiNepnSTK4KSHs

- 设计：`docs/design/M11.md`；决策：`docs/DECISIONS.md` 2026-10-27 "M11"。
- 内容：分析工具（VisualProof 风格、闭包、what-if、diff、导出；TypeScript + Vite 单文件）；模块包清单、`Catalog.load`、五级检查、能力声明；签名分发（publish / install）；最小进程外模块宿主（`library` 示范）；报告 v2；规范 [S-9..14]。
- 顺序：W1 后端 ∥ W2 工具 → W3 分发 + 宿主 → W4 规范、验收、审查、报告。
- W1 后端已完成（未提交）：`packages.py`（清单、`load_package`、`manifest_of`、`allowed.toml`）、`Catalog.load` +
  `Functor.origin/manifest`、`assembly.catalog()`（内置 + entry points + `var/modules`）、`modcheck.py`（五级检查）、
  `mindform module list | check | manifest`、报告 v2（`report_v2`、`genomes` 历史、house `/modules.json`、
  `mindform modules [<mind>...] [--json] [--open]`）、黄金集 `testdata/modules_golden.json`（`MINDFORM_UPDATE_GOLDEN=1`
  重写）、示例包 `testdata/packages/{hello,badsig,greedy}`；决策见 DECISIONS 2026-10-27 "M11 W1"。测试 1113。
  留给 W4：`spec/module.md` [S-9..14] 与 `spec` 标记（这一波的测试未标）。
- W2、W3 已完成并提交（工具页、签名分发、进程外宿主、规范 [S-9..14]、`scripts/accept_m11.py`）。
- W4 进行中：独立审查的发现已全部修复（未提交；决策见 DECISIONS 2026-10-27 "M11 review fixes"）：归档读取先验头部、
  安装后检查在新解释器里跑、包内 Python 包按位置导入到 `mindform_modules.<dir>` 命名空间、`RemoteEnv` 校验子进程签名并
  对超时 / 超长行 / 非 JSON 行按协议失败处理（`[host] timeout_s`、`budget_reset_s`）、`SystemExit` 算加载失败、publish 只扩展
  自己签的索引、stderr 经脱敏、Origin 精确比较、`--trust-new-key`、未构建时 `/modules` 给说明页、`plan_minds` 原位报错。
  下一步：`docs/reports/M11.md`，提交。

## 并行：M7 Xirang，第 3 波进行中（main 上，Xirang-impl 会话）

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
