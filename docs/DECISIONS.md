# 决策记录

每条：日期、问题、选择、理由、怎么改回来。D 开头的是 `instruction.md` 第 4 节里必须问用户的决策点；其余是实现过程中自主做的非关键选择。

## 2026-10-25 D1 GitHub 仓库
- 选择：现在创建私有仓库 `Intercordial/Mindform`，每个里程碑结束时 push 一次作为备份。公开与否以后再问。
- 理由：备份；Mac 上可以直接 `git clone` 运行桌宠。
- 改回：`gh repo edit --visibility ...` 或删除远程 `git remote remove origin`。
- 提醒用户：去更新 vault 记录 `~/vault/assets/1-projects/Mindform.md` 的 `remote`、`backed-up` 字段（我不改 vault）。

## 2026-10-25 D2 LLM 后端分流
- 选择：测试用假后端（脚本化响应）；日常开发跑 DeepSeek（`deepseek-flash`，即 DeepSeek-V4.1-Flash）；里程碑 `--real` 验收和用户在场的对话唤醒用 Claude Opus 5.5（`claude-opus-5-5`）；常驻心跳、后台唤醒用 Claude Haiku 5.5（`claude-haiku-5-5`）。
- 理由：Opus 只在有人互动时花钱。按估算，3 个心智体、10 分钟心跳常驻一天约 $0.5 以内。
- 改回：改心智体配置里的 `llm.routes`。

## 2026-10-25 D2 修订：改用 Sonnet，关闭 fast mode（成本控制）
- 选择：对话路由（demo、accept）改用 Claude Sonnet 5.5（`claude-sonnet-5-5`），后台仍是 Haiku 5.5；语音参数去掉 `speed = "fast"`，effort 保持 low。Sonnet 5.5 同样走服务端拒答回退（`fallbacks="default"`，回退到 Sonnet 5）。
- 实测：语音往返稳态 5.7 秒（Opus fast 是 3.9 秒），仍在 3–6 秒的目标内；M5 真实验收一次 $0.06（Opus fast 约 $0.2）。
- 理由：用户要求控制成本。Sonnet 单价是 Opus 5.5 的一半，fast mode 又是标准价的 2 倍。
- 顺带：Sonnet 5.5 的缓存读价格按 skill 文档改为 $0.20/MTok（原来写的 $0.10），账本宁可多算。
- 改回：`mind.toml` 的 `[llm.profiles.*]` 和 `[llm.params.voice]`。

## 2026-10-25 D2 预算
- 选择：真实 API 总预算硬上限 **$50**（用户把默认的 $100 调低了）。累计 $25 时在报告里提醒；到 $50 时代码层面拒绝所有真实调用，并向用户提问。
- 理由：用户选择。
- 改回：改 `mindform.budget` 的上限配置（环境变量 `MINDFORM_BUDGET_USD`）。

## 2026-10-25 D2 MiniMax / ElevenLabs
- 选择：两者都不用，所以不需要轮换它们的 key。
- 理由：方案里 LLM 用 DeepSeek 和 Claude，语音用 Azure。

## 2026-10-25 D2 反应式框架（rxplus）
- 选择：不依赖 rxplus。在 Mindform 内写一个 asyncio 原生的精简反应式核心（流、Subject、溢出策略），移植 rxplus/dhproto 的思路（DropOld / DropNew / BufferK 等）。
- 理由：rxplus 基于 RxPY 加线程，依赖 OpenTelemetry、prompt-toolkit、pyaudio/portaudio（服务器上装 portaudio 需要 sudo）；harness 全程 asyncio，混用线程麻烦。以后可以把这层回馈成 rxplus 2.0。
- 改回：把 `mindform.rx` 换成 rxplus 的适配层。

## 2026-10-25 D4 身份与加密协议（M2）
- 选择：自己用 libsodium（PyNaCl）做最小协议：Ed25519 签名加 X25519 加密，身份就是公钥，走本地 relay。Nostr 适配器作为以后的可选项。
- 理由：简单、好测试，规范里好写清楚。
- 改回：在身份环境上加 Nostr 适配器模块（接口不变）。

## 2026-10-25 D5 虚拟世界与伙伴（M4）
- 选择：一间工作室分几个区域：电脑桌（沙箱电脑的入口）、窗户（显示真实昼夜）、书架、键盘乐器、沙发。心智体共 3 个：天野空（主角）、白石结衣、水濑奈奈，正好是常驻上限。
- 动作：移动、看、说话（气泡）、表情或动作。感知：谁在场、谁说了什么、物体状态变化。
- 理由：用户选择。伙伴能否使用，取决于 D6 的模型和许可证。
- 改回：伙伴列表和房间布局都是配置。

## 2026-10-25 D7 语音（M5）
- 选择：对话用中文。Azure STT 转写；TTS 用 Azure 中文年轻女声，三个角色用不同声线。不克隆藤田咲的声音。延迟目标 3 到 6 秒。
- 改回：改心智体配置里的 `voice` 字段。

## 2026-10-25 D7 视觉输入（M5）
- 选择：两种都做，**分成两个独立的环境模块**：
  1. 按需视觉环境：用户在网页或桌宠上点“让她看看”，发一帧摄像头画面或屏幕截图。
  2. 持续视觉环境：开启后每 30 秒左右一帧，作为背景感知；溢出策略只保留最新一帧（DropOld K=1），不单独唤醒。
- 理由：用户选择。分成两个环境，可以各自插拔。
- 改回：在心智体配置里去掉对应的环境。

## 2026-10-25 D3 核心接口形状
- 选择：按 `instruction.md` 第 6 节的草图推进，增加两点：环境模块额外提供“使用说明”（稳定段）和“状态快照”（动态段）；对外的一切行为都是动作，不调用工具的纯文本是内心独白，只记日志。
- 细节见 `docs/design/M0.md` 和 `spec/`。

## 2026-10-25 D6 角色模型
- 选择：gasl 的 VRM 1.0 模型：天野空 ver4.5、白石结衣 ver2.5、水濑奈奈 ver2.8（VRoid Hub）。
- 许可：不可再分发（所以不进仓库），允许修改，不要求署名。角色本身受 the characters' license 约束：非商业、免费；界面显示 PCL 署名和“非官方同人作品”声明；不暗示官方背书；宪章里加内容护栏（不损害角色形象、不涉及色情暴力）。
- 获取：VRoid Hub 下载需要 pixiv 登录，由用户手动下载后放到 `assets/models/{sora,yui,nana}.vrm`（已加入 gitignore）；脚本校验元数据。用户放好之前，开发和测试用 pixiv 的 `VRM1_Constraint_Twist_Sample.vrm`（VRM Public License 1.0，可再分发，无需登录）作为占位。
- 改回：改 `web` 配置里的模型路径。

---

# 实现过程中的自主决策（非关键，可改）

## 2026-10-25 宪章与纲领拆开
- 选择：框架宪章（`src/mindform/assets/constitution.md`）在本体之外，心智体改不了，永远是第一个分段；心智体自己的纲领是 `self/charter.md`，可以改。
- 理由：v0 在“纲领能不能改”上，规范和提示词互相矛盾。拆成两个文件后，两条规则都能成立，也都有测试。
- 改回：组织器策略里去掉 `charter` 段即可。

## 2026-10-25 系统提示只放稳定段
- 选择：系统提示只包含稳定段（宪章、身份、人格、纲领、环境说明）；半稳定段（记忆索引、近几天的日记、历史）和动态段放进第一条 user 消息。缓存断点照常放置。
- 理由：伙伴说过的话会通过历史进入上下文，不能让外部文本获得系统提示的权威（审查发现的问题）。
- 改回：`llm/anthropic.py`、`llm/deepseek.py` 里按 tier 分配的那一行。

## 2026-10-25 增量历史与 1 小时缓存
- 选择：每条历史 episode 是一个独立分段，窗口锚定（每 12 次唤醒才整体滑动一次），时间戳用绝对时间；稳定段和半稳定段的断点用 1 小时 TTL。
- 理由：心跳间隔 10 分钟，超过 5 分钟的 TTL。实测第二次心跳的缓存命中率 95%。
- 改回：`organizer.toml` 的 `[cache]` 和 `history:recent` 的 `min` / `max`。

## 2026-10-25 工具超过 20 个时不用 strict
- 选择：工具不超过 20 个时全部用 strict schema；超过时全部改为非 strict，由环境模块自己校验参数并返回错误结果。
- 理由：Anthropic 每个请求最多允许 20 个 strict 工具，天野启用全部环境后有三十多个工具。
- 改回：`llm/anthropic.py` 的 `MAX_STRICT_TOOLS`。

## 2026-10-25 语音唤醒的参数
- 选择：由语音触发的唤醒用 `[llm.params.voice]` 这组参数：effort 设为 low，开启 Opus fast mode（价格是标准的 2 倍），后端仍是 interactive 那个。语音片段的合并窗口是 0.7 秒，最长等 8 秒。
- 理由：D7 的延迟目标是 3 到 6 秒。实测：标准模式的稳态延迟 6.7 秒，fast mode 加短回复后是 3.9 秒。
- 改回：在 `mind.toml` 里删掉 `[llm.params.voice]`，或者去掉其中的 `speed`。

## 2026-10-25 房间里“谁被叫到谁醒”
- 选择：主人在房间里说话（打字或语音）时，点到谁的名字（包括别名）就唤醒谁；没点名默认唤醒宿主天野；其他人收到不唤醒的 `overheard` 感知。心智体之间说话也按同样的规则。
- 理由：避免三个心智体每句话都同时回答、花三倍的钱，也避免她们之间无休止地聊下去。
- 改回：`world.py` 的 `addressed` / `host_agent`。

## 2026-10-25 沙箱
- 选择：每个心智体一个 Docker 容器：默认没有网络，去掉全部 capabilities，以 uid 1000 运行，根文件系统只读。破坏性命令需要二次确认，执行前拍快照；如果这次唤醒里没有主人的感知，破坏性命令一律拒绝。只有天野有电脑（工作室里只有一台）。
- 改回：`mind.toml` 的 `[computer] network = true`；给其他人的 `[envs]` 加上 `computer`。

## 2026-10-25 语音识别在浏览器，语音合成在服务器
- 选择：浏览器用 Azure Speech JS SDK 做识别，所用的 10 分钟 token 由服务器签发；语音合成在服务器上调 Azure REST，只在有观看者打开声音时才合成。
- 理由：延迟最低，服务器不用装原生库，key 不出服务器。

## 2026-10-25 服务器只监听本机
- 选择：3D 工作室和 relay 默认绑定 127.0.0.1，Mac 上通过 SSH 端口转发访问。
- 理由：浏览器只在 localhost 或 HTTPS 下允许使用麦克风和摄像头；也不把一个能指挥心智体的接口暴露到网络上。
- 改回：`mindform up --host 0.0.0.0`（不推荐）。