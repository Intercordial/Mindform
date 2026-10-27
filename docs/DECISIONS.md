# 决策记录

每条：日期、问题、选择、理由、怎么改回来。D 开头的是最初的工作说明 `instruction.md`（2026-10-26 删除，见 git 历史；仍有效的工作规则已并入 AGENTS.md）第 4 节里必须问用户的决策点；其余是实现过程中自主做的非关键选择。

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
## 2026-10-26 Xirang：默认世界改为居民自建、自服务的开放世界
- 选择：默认世界命名为 Xirang（息壤，出自《山海经·海内经》）。规范草案在 `spec/draft/xirang.md`，M7 实现其中标 (M7) 的条文：本机单节点注册表、地块接口、由 `World` 演化来的地块服务器、Xirang 环境、两块地之间切换、网页显示相邻地块；Sora's house 成为创世地块 (0,0)。服务挑战和镜像放 M8，多机共识放 M9。
- 理由：链游失败在代币投机、空城和由公司承担的运营成本上。Xirang 只保留全局地籍，成本由地主承担，心智体是常住居民，agent 降低了建造和运维的门槛。
- 改回：不装 Xirang 环境，心智体照常运行（[E-5]）。

## 2026-10-26 Xirang：链只做地籍
- 选择：不发币、不卖地、不做边玩边赚。注册表只记地块归属、服务地址、失效和管家暂停记录，不存任何自由文本或媒体。自建链，地主即节点：M7 由管家运行单节点，M9 换成 BFT 共识（候选 CometBFT + Python 应用），状态机不变。
- 理由：成本按地块分摊给地主，公司倒了世界还在；链上内容删不掉（Matzutt 等 2018），所以链上只放定长字段；角色授权要求非商业。
- 改回：`spec/draft/xirang.md` §1、§4、§11。

## 2026-10-26 Xirang：地块、内容与移动
- 选择：2.5D，地块水平 128×128 米、高度无限，地块网格是二维的。不用体素：地块内容和现在的工作室、庭院一样，由区域、地面、站位和元素组成，玩家自由搭建。位置是连续坐标，站位组成导航图：人可以自由走，心智体按站位走，地块只接受地面上的位置。
- 理由：小地块让持有者更多、空地更少，大庄园靠合并相邻地块；切换由客户端发起，加上提前订阅 3×3 邻居，负担很小。3D 堆叠会制造头顶和地下的产权纠纷，固定高度又偏矮。
- 改回：`spec/draft/xirang.md` §2、§5.1、§7。

## 2026-10-26 Xirang：土地规则
- 选择：申领只要求与已有地块（在役或废墟）相邻，不设每人上限；转让必须由对方接受；失效后成为废墟，宽限 30 天内原主可恢复，之后任何人可以申领并在废墟上继续建造，作者署名保留；任何密钥（包括管家）都不能夺走在役的地。
- 土地保有：M7 由注册表节点定期探测，7 天都探测不到就失效；M8 换成伪装成普通访客的服务能力挑战（固定门槛、验证便宜的内存密集型谜题，接受为必要之恶），加上持续的合成访客基线负载，防止一台机器分时守多块地；镜像保存别人的快照。
- 改回：`spec/draft/xirang.md` §4、§9、§12。

## 2026-10-26 Xirang：外观、行为与权限
- 选择：信息与外观分离。外观由共享类型词表加地块自带的资源包提供，资源包默认加载，受管家屏蔽名单和大小上限约束，观众可以切到"只用词表"模式。行为的底层是脚本：JavaScript，在地块服务器的 QuickJS 沙箱里运行；标准类型自带标准脚本，和自定义类型走同一个脚本宿主。权限按土地、元素定义、角色三类拆分；元素不稀缺（签名的设计，可以复制）；心智体的密钥带主人签发的 agent 证书。
- 理由：风格由渲染器统一，又留出自定义空间；脚本是可编程世界的基础，JavaScript 是心智体和人都最会写的语言；"地主不能做"的事靠签名保证。
- 改回：`spec/draft/xirang.md` §5.3、§6、§8。

## 2026-10-26 Xirang：管家
- 选择：由我们担任管家。管家可以暂停地块和密钥（附固定的理由代码），发布签名的屏蔽名单和标准词表；不能夺地、不能改内容和签名、不能改创世规则；所有操作都上链留痕。M9 起持有三分之二以上在役地块的地主可以否决管家的操作或更换管家密钥。
- 理由：先例是 Bluesky 的默认审核加可叠加的标注服务；若在中国大陆运营，《区块链信息服务管理规定》要求具备对违法信息的应急处置能力。
- 改回：`spec/draft/xirang.md` §10。

## 2026-10-26 文档重组：规范种子
- 选择：用户把规范的种子文档放进 `docs/SPEC-SEED/`：`PRODUCT.md`（从 `docs/` 移入）、`Xirang.md`（原 `PRIVATE/Xirang.md`，现在纳入版本库）、`XRSupport.md`（原 `PRIVATE/VisionProSupport.md`）、`ArtStyle.md`（新）。`docs/instruction.md` 删除，仍有效的工作规则并入 AGENTS.md 的 "Working rules"；`docs/PROGRESS.md` 保留。
- 理由：种子是用户自己的文档，规范（`spec/`）从它们生长出来；最初给实现 agent 的说明已经完成了使命。
- 改回：`git show <commit>^:docs/instruction.md`。

## 2026-10-26 M8 模块系统：范围与语义
- 选择：模块系统推广到全部核心组件——Kernel、Organizer、Codec、LLM 后端、Router、Harness 和环境都是同一个组合的成员，`Mind` 是这个组合的求值器（唤醒循环不是模块）。函子类型由 `requires -> provides` 从结果类导出，不另设声明，不做高阶函子和 sharing 约束。函子语义纯 generative：每次应用造新实例，共享靠组合里的实例引用（显式绑定消歧，`many` 的 requirement 绑定全部提供者）。模块到模块的感知流只写规范草案（`spec/draft/streams.md`），实现等音频环境出现。设计：`docs/design/M8.md`。
- 理由：种子 `docs/SPEC-SEED/Module.md` 要求把签名/函子/实例推到极致；requires/provides 已经就是函子类型，命名它即可做无实例化的静态检查和可视化；generative 最简单，Python 里共享就是传同一个对象。
- 改回：`Env` 子类表面不变，`build_mind` 签名不变，所以退回 M6 的装配只需恢复 `assembly.py` 的工厂分支。

## 2026-10-26 M8 模块系统：里程碑编号与外部服务
- 选择：模块系统占用 M8；Xirang 草案里标 (M8)/(M9) 的服务挑战和共识顺延为 (M9)/(M10)。house 级别的共享世界 / Gateway / relay 不是模块，是函子参数里的外部服务（`Args.services`），可视化画在组合外；Gateway 的心智体登记改为显式的 `attach_mind / detach_mind`。
- 理由：心智体组合描述的是一个心智体的视角；把 house 也做成组合是另一个层次，这次不做。
- 改回：`spec/draft/xirang.md` 的里程碑标签；`docs/design/M7.md` §8。

## 2026-10-26 M8 模块系统：内核接口一分为三
- 选择：独立审查指出 `KernelProto` 远宽于"design 环境的权力"（world 只要事件流，却拿到可写的配置、本体、账本和基因组存储）。改为同一个 Kernel 成员提供三个接口：`kernel.events`（事件流；world 等表现层可选依赖）、`kernel.services`（时钟、本体、历史、日志、账本、只读配置；organizer 和 harness 用）、`kernel.design`（基因组读写、dry-run、planned_envs、tunable 边界、成员签名；design 环境只依赖这一个）。[S-5] 的措辞相应改为"design 环境的权力 = `kernel.design` 接口"。
- 理由：接口就是权限声明；一个成员声明的 requires 应当恰好等于它用到的东西，可视化上也才诚实。
- 改回：三个接口合并回一个 `kernel`，各成员的 `requires` 改名即可。

---

# M7 Xirang 实现中的自主决策（2026-10-26/27，非关键，可改）

设计的第二版（吸收三份独立审查）和第 1–3 波的实现记录在 `docs/design/M7.md`（第 0、17–21 节）。这里只记选择本身。

## 2026-10-26 失效记录由创世指定的探测密钥签名，证据为紧凑形式
- 问题：lapse 由谁签，证据要放多少？
- 选择：创世写明一把 prober 密钥，它必须和 steward 不同，lapse 只能由它签。证据是摘要 `{first, last, count, max_gap, codes, probes, snapshot}`，其中 `probes` 是完整探测列表的哈希，完整列表存在节点上，用 `probes` 请求查询。节点自己停机造成的探测空档会让证据无效，偏向安全的一方。prober 永远不会被暂停或屏蔽名单拒绝。
- 理由：
  - 管家不能借 lapse 夺地 [X-14]；
  - 带上完整列表，记录会超过 2 KiB 的上限。
  - 剩下的限制：运行节点的人仍能伪造探测，M9 的多方探测解决这个问题。
- 改回：`records.py` 的 lapse 语法、`registry.py` 的资格和证据检查、`node.py` 的探测轮次。日志格式一变就需要新的创世。

## 2026-10-26 暂停冻结失效计时
- 问题：被暂停的地块或地主，会不会因为暂停期间没有被服务而失效？
- 选择：
  - 暂停期间不探测，也不会失效；
  - 解除暂停时 `tenure_reset = now`；
  - 前任被暂停期间，因失效而成的废墟按"宽限中"处理，解除暂停时宽限期延长到 `now + grace_s`。主动 release 的废墟不适用。
  - `update` 和 `accept` 不重置失效计时。
- 理由：否则"暂停 7 天"就等于夺地。`update` 不重置，是为了防止只发记录、不服务，也能一直保有土地。
- 改回：`registry.py` 的 `tenure_reset`、`status()` 和 unsuspend 的效果。

## 2026-10-26 certify 需要 agent 同意
- 问题：任何密钥都能把别人登记成自己的 agent 吗？
- 选择：
  - `certify` 记录带 `consent` 字段：agent 用 `cert` 用途对 `{agent, operator, issued, expires}` 的签名。
  - 已登记的 agent 只能由原 operator 续期；证书过期后，别的 operator 才能重新登记。
  - 心智体在 `XirangEnv.start` 时签同意，由 house 提交记录。
- 理由：没有这一条，抢注者可以先把受害者登记成自己的 agent，再让自己被暂停。operator 被暂停时它的 agent 一并被拒，受害者就被冻结了。
- 改回：`records.py` 的 certify 字段、`registry.py` 的 certify 检查、`protocol.sign_consent`。

## 2026-10-26 脚本在子进程里运行，用墙钟超时
- 问题：怎样给地块脚本（QuickJS）限时、限内存？
- 选择：
  - 进程：一个专用的 worker 子进程（`python -m mindform.xirang.scriptworker`），`RLIMIT_AS` 512 MiB，`RLIMIT_CPU` 60 s。
  - 超时：父进程给每次调用设 `script_ms + 100 ms` 的墙钟超时，超时就杀掉 worker 并重启。
  - 串行：每个地块服务器一个 worker，事务一个接一个执行。
  - 停用：同一类型连续 5 次失败就被停用。由访客触发的失败不计入，防止访客故意把别人的类型弄到停用。
- 理由：实测 `set_time_limit` 拦不住正则回溯，计的又是整个进程的 CPU 时间。在进程内运行，一个坏脚本就能卡住整个 house。
- 改回：`script.py` 的 worker 管理，换回进程内的 `quickjs.Context`（不推荐）。已知：RLIMIT 不是完整的操作系统沙箱。

## 2026-10-26 标准词表只追加
- 问题：已发布的 std 类型能不能修改？
- 选择：新版本的词表必须逐字节包含旧版本的每一个类型。要改一个类型，就发布 `@N+1`，旧的 `@N` 继续有效。`world/vocab` 里一个已发布的类型变了，启动时报错。
- 理由：已放置的元素引用 `std/x@N`。类型内容一变，别人地块里已签名内容的含义就跟着变，管家就能借此改动别人的内容 [X-38]。
- 改回：`vocab.check_successor`（节点的 `put_doc` 和 `seed.ensure_records` 调用它）。开发时想改一个已发布的类型，就重置本地世界（`rm -rf var/xirang`，见 GUIDE）。

## 2026-10-26 地块接口只绑本机，并拒绝浏览器 Origin
- 问题：注册表和地块服务器绑定在哪里，谁能连？
- 选择：
  - 注册表（8772）和地块服务器（8773）一律绑 127.0.0.1，与 `--host` 无关；只有 `--xirang-public` 才会绑到 `--host`。
  - 两者都拒绝带 `Origin` 头的 WebSocket 握手，允许列表默认为空。
  - [W-10] 只约束主人窗口（8770）。
- 理由：
  - 地块接口靠签名会话认证，谁都能以访客身份连上来；
  - 本机浏览器里的恶意网页也能连 localhost，拒绝 Origin 堵住了这条路；
  - M7 是单机部署，不需要对外开放。
- 改回：`mindform up --xirang-public`；Origin 允许列表是 `RegistryNode(allowed_origins=...)` 和 `PlotServer(public_origins=...)`。

## 2026-10-26 说话的私密性：在场者和地主一方
- 问题：一块地里的说话推送给谁？
- 选择：
  - `said` 和 `played` 只推送给两类会话：在该地块有 presence 的会话，以及地主一方的会话（holder、holder 的 agent、holder 的 operator）。
  - 只订阅、不在场的会话看得到地块，听不到说话。
  - 心智体只感知同一区域的话，以及主人窗口那种整块地都能听到的话。
- 理由：订阅不要求在场，不加这条限制，任何人都能远程旁听。地主一方本来就能看自己服务器的日志，瞒也瞒不住，所以照实写进指南。
- 改回：`plotserver.py` 里 said / played 的推送对象。

## 2026-10-26 主人的窗口 presence
- 问题：主人看着一块地时，他在那块地里是什么？
- 选择：
  - 在 holder 是主人、或 holder 的 operator 是主人（即本 house 心智体的地）的地块，Gateway 用 `window: true` 进入：没有位置，不画出来，说话不排队，整块地都听得到。
  - 在别人的地块，作为普通 presence 进入：画成通用人形，站在主心智体旁边。
  - 最后一个观看者离开时签名 leave，心智体由此感知主人关上了窗口。
- 理由：让 [W-2] 和 [W-6] 在地块里继续成立；在别人的地上，主人不享受特权。
- 改回：`gateway.py` 的 `_open_window`，以及 enter 动作的 `window` 字段（`protocol.py`、`plotserver.py`）。

## 2026-10-26 内容信任取因果链上的最低值
- 问题：地块内容（事件、标签、元素上的文字、状态）以什么信任进入心智体？
- 选择：取以下各方信任的最低值：
  - holder 和行为者；
  - 事务 `chain` 里每个元素的作者，签名无效的按 STRANGER 计；
  - 这些元素的地块类型的作者，已发布的 std 类型不降低信任；
  - 显示状态里的文字时，加上最后一次写入状态的人。
  低于 KNOWN 的文字一律引用、截断，并标注作者。
- 理由：元素可以复制。一个陌生人复制主人的元素定义，配上自己地块类型的脚本，如果只看元素作者，陌生人的文字就会以主人的信任唤醒心智体。
- 改回：`env/xirang.py` 的 `lowest`、`XirangEnv._judge` 和 `_state_judged`。

## 2026-10-26 本机部署：主人的一把钥匙身兼三职
- 问题：本机部署里谁是管家、谁是地主、谁是心智体的 operator？
- 选择：主人密钥 `var/owner/keystore/identity.key` 同时担任三个角色：
  - 管家；
  - (0,0) 和 (1,0) 的地主；
  - 本 house 心智体的 operator。
  它以 `{"*": "auto"}` 策略加载，因为这是 house 自己的钥匙，没有审批者；但只通过按用途限定的签名能力使用（`seed.owner_signers`）。prober 用另一把钥匙（`var/xirang/registry/keystore/`）。
- 理由：单机部署只有一个人，分开的钥匙只会增加要备份的文件。按用途限定的签名能力已经保证了一个调用方签不了别的用途。
- 改回：`seed.owner_signers` 改为从几把钥匙加载。换钥匙就是换世界（创世写着 steward 的公钥）。

## 2026-10-26 网页的渲染原点固定在 home 地块
- 问题：多块地的渲染坐标以哪里为原点？
- 选择：渲染坐标 = local − (64, 0, 64) + 128·(plot − home)。焦点只决定相机目标和订阅中心，不平移坐标。
- 理由：
  - home 是 (0,0) 时，Sora's house 的坐标和 M6 完全一样，`plan.ts`、导航、视角和池塘着色器都不用改；
  - ±192 m 在 float32 里精度足够。
- 改回：`web/src/world/plot-math.ts` 的 `plotCentre` 和 `localToRender`。世界大到几千米时，再改成以焦点为原点。

## 2026-10-27 土地动作的来源规则
- 问题：心智体什么时候可以不经询问就签土地记录（申领、放弃、转让、接受、授权）？
- 选择：
  - 唤醒原因里有 OWNER 或 SYSTEM 的感知（主人的话、心跳、闹钟）时，她的工具调用就是批准，在 `mind_initiated()` 里签名。
  - 唤醒只由 KNOWN 或更低的感知引起时，动作在后台签名，不带 `mind_initiated()`，于是 `xirang_land` 的 `ask` 策略生效：她收到 `identity.sign_request`，结果作为 `xirang.land` 感知到达。
  - 策略是 `deny` 时一律拒绝。
  - 一个等待批准的动作占着锁时，新的土地调用立即失败，并说明怎样批准或拒绝那个等待中的动作。
- 理由：
  - 与 [I-10] 和 DesignEnv 的来源检查一致；
  - 伙伴或陌生人的一句话不能直接让她转让土地，又不必事事打扰主人；
  - 立即失败而不是排队，避免死等。
- 改回：`env/xirang.py` 的 `_land` 和 `_initiated`；策略在 `mind.toml` 的 `[identity] policy`，例如 `xirang_land = "deny"`。

## 2026-10-27 "known" 指联系人的 key
- 问题：Xirang 里谁的话算 KNOWN？
- 选择：
  - 主人的 key → OWNER；
  - 心智体联系人的 key（通过身份目录按名字解析，和 social 环境一致）→ KNOWN；同一个 house 的伙伴是联系人；
  - 其他一切 key → STRANGER：进 pending，永远不唤醒。
  自称的名字和 avatar 不影响信任。
- 理由：key 是 Xirang 里唯一可靠的身份，名字和 avatar 谁都能声明。晋升规范时，[X-21] 照此措辞。
- 改回：`env/xirang.py` 的 `bind`（`known` 表）和 `_key_trust`。

## 2026-10-27 主人窗口的 /ws 要求 Origin
- 问题：除了 [W-10] 的守卫，主人窗口还要不要别的检查？
- 选择：`/ws` 还要求请求带 `Origin` 头，没有就返回 403。地块接口正好相反：拒绝带 Origin 的请求。
- 理由：
  - 浏览器和桌宠总会带 Origin；
  - 注册表里的 endpoint 由地主自己写。心智体或 prober 被一个指向 8770 的 endpoint 引过去时，不带 Origin 的程序化连接因此冒充不了主人的观看窗口，而这个窗口是以主人身份签名的。
- 改回：`gateway.py` 里 `/ws` 处理函数的 Origin 检查。

## 2026-10-27 遗留名字 world → xirang 的迁移
- 问题：已有心智体的 `mind.toml` 和 genome 历史里还写着 `world`，怎么办？
- 选择：加载时把环境名 `world` 规范化为 `xirang`，文件本身不改写：
  - `mind.toml` 的 `envs.enabled` 和 `envs.available`；
  - `[world]` 节作为 `[xirang]` 的后备；
  - genome 的 `envs_added`、`envs_removed` 和 tunables；
  - `without` 参数。
  replan 对旧配置是空操作，有测试保证。没有 identity 的旧配置得不到 xirang，心智体照常运行 [X-43]。
- 理由：只在内存里迁移，不改用户的文件；回滚到旧的 genome 版本也照样能用。
- 改回：`genome.LEGACY_ENVS` 和 `config.migrate`。

## 2026-10-27 证书有效期与部署目录
- 问题：agent 证书的有效期设多长？脚本和测试的部署放在哪里？
- 选择：
  - 证书有效 365 天（`seed.CERT_DAYS`），每次 `up` 重新签发；
  - 每次启动时，house 把主人的地块指回当前的地块服务器，宽限期内失效了的就 restore；
  - house 的部署目录放在心智体目录旁边（`House._var`）：`var/minds/*` 用 `var/xirang`，脚本在自己根目录下诞生的心智体用自己的部署。
- 理由：
  - 运行中续期需要心智体重新签同意，这一点还没实现；证书太短，会让 house 自己的心智体在长时间运行后变成自家的访客；
  - 验收脚本和测试永远不会碰主人真实的世界和钥匙。
- 改回：`seed.CERT_DAYS`、`seed.ensure_records`、`House._var`。
