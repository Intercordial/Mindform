# Mindform 路线

Mindform 从一个人的数字生命，收敛成可以交给别人的工具。这份路线和代码一起演化：做完的划掉，改了主意就改这里。

## 分层

- **Patchbay**：一个本体内部、一台机器上活着的信号流（内核 ↔ 模块）。没有身份和签名，送达最多一次。
- **Gate**：Mindform 之间、Mindform 与人之间可信的通讯。一个模块：对内是普通的 Patchbay 节点，对外说 Nostr NIP-17。
- **遥测**：Mindform 与外界的一切往来（每个输入、每个动作输出，包括 Agent 自己的工具调用和结果）全文记录，
  只有主人能读。这是硬规则，没有例外；送出前只抹掉密钥。

## 第 0 阶段：坚固的内核，可热插拔的扩展

- 模块热插拔：`pb reload`、`pb restart <模块>`、`pb modules`；模块连续崩溃时告诉 Mindform，不自动回滚。
- 桌宠信件：`letter` / `read`。
- 遥测：内核和模块的导出、Claude Code 自己的 OTel、补历史的工具；专为 Mindform 的 stack（`system/telemetry/`）。
- Claude Code 的对话原文长期保留。
- 文档跟上：Design.md、MindformSpec.md、手册模板。

## 第 1 阶段：可交付

- `mindform init` 向导：Claude Code 的长期 token → 人格与**形象**（描述或图片 → 桌宠皮肤）→ 主人的信息 →
  通道（Zulip Cloud 的配置与测通；邮件兜底）→ 遥测（可选）。
- 职责的梯子：早报 → 邮件分拣 → 日历与事务台账 → 运维与开发。每一级先“只看”，再“起草给主人看”，
  再“自己做、事后告诉主人”。每一级带程序记忆的样板。
- 给普通人的指南，写进实际踩过的坑。
- ~~打包与升级：镜像、安装说明；把仓库里的新内核、模块合并进已有本体（保留本体自己的改动），不再是整体替换。~~（`mindform upgrade`，`README.md`）

## 第 2 阶段：身份与 Gate

- ~~每个 Mindform 一对 secp256k1 密钥（Nostr 的 `npub` / `nsec`），主人和 Mindform 不共用密钥。~~
- ~~主人签名的委托证明：主人的密钥签 `{Mindform 的公钥, 权限范围, 期限}`，第三方可以验证“这是谁的 Mindform”。
  密钥轮换与吊销。~~（`mindform identity`）
- ~~`gate` 模块（复用 eidopsyche 的 MindGate）：NIP-17 私信、多中继、回执（✓ 中继收下，✓✓ 对方存下）、去重、
  邀请令牌、联系人分级（分级决定叫不叫醒、能不能下命令）。~~ 复用的是 MindGate 的格式，与 `eidos gate` 互通；实现是 Python。
- 自建中继，放在主人所在的各地都连得上的地方。部署写好了（`system/relay/`），还没有部署。
- ~~每条进出都进遥测。~~

## 第 3 阶段：组织

- 多个 Mindform 按方向分管上下文（对外通信、宅子运维、行政事务、项目），由一个始终在主人身边的 Mindform 协调。
- Mindform 作为参与者进入 Intercordial。

## 第 4 阶段：MindKit

- 苹果生态：快捷指令入口、位置、健康、专注模式（`apple` 模块）、iPhone / Apple Watch App、Swift 版桌宠。
