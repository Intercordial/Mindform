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

## 2026-10-26 R1：与 M7 并行的运行时改动
- 选择：会话、可打断的激活、去掉步数上限、思维即独白、Module 改名、`context@1` 与模块段、模块可视化、免提注意力与打断，作为独立的一轮 R1，在分支 `r1-runtime` 上实现（设计 `docs/design/R1.md`，验收 `scripts/accept_r1.py`，报告 `docs/reports/R1.md`）。不占用 M8/M9 的编号（它们属于 Xirang）。
- 理由：M7 正在主工作区重写 world/assembly/genome；单独分支、单独编号，合并时冲突面最小。
- 改回：不合并 `r1-runtime`。

## 2026-10-26 Module 改名分阶段
- 选择：概念、规范、文档和心智体看到的文字统一叫 module；`Module`/`ModuleContext` 是正式类名，`Env`/`EnvContext` 保留为别名；包名 `src/mindform/env/`、具体模块类名、配置键 `envs.*`、基因组字段 `envs_added/envs_removed`、`KNOWN_ENVS` 暂不改；组织器来源 `module:instructions/observe` 为正式名，`env:*` 作为别名继续可用。
- 理由：这些名字被持久化（心智体的配置、基因组版本、organizer.toml），或正被 M7 修改；分阶段改可以避免和 M7 大面积冲突。
- 收尾：M7 合入后，一次性把包改名为 `modules/`、具体类改名，并为持久化的键做加载时迁移。

## 2026-10-26 会话的默认值
- 选择：对话路由默认开启会话（organizer.toml 没有 `[session]` 表时也开启）；`idle_minutes = 55`、`max_tokens = 60000`、`new_day = true`；只有因为长度触发重组时才做 flush（给心智体一次存档的机会）；会话的顶层 effort 取第一次激活的值，之后用逐条消息的 effort（beta）改变。
- 理由：缓存用 1h TTL，闲置超过 55 分钟后缓存已经冷了，继续用旧会话要整段重写，不如重组；60k 时每步读缓存约 $0.012（Sonnet 5.5），再长就不划算；闲置和改稳定层触发的重组不做 flush，因为缓存已经失效，flush 要付全价，而 episode 已经记在历史里。
- 改回：organizer.toml 里写 `[session] enabled = false`，回到每次重新组织（M6 的行为）。

## 2026-10-26 激活的保护代替步数上限
- 选择：默认没有步数上限；每次激活的花费上限按路由（对话 $1.0、语音 $0.5、后台 $0.1），重复保护（同样的调用和结果连续 3 次），连续 6 步全部失败就停，后台激活在主人说话时让出。
- 理由：长任务（比如专注时段）需要很多步；真正要防的是失控的花费和死循环，花费上限和重复保护直接对准它们。
- 改回：`mind.toml` 里设置 `llm.max_steps`。

## 2026-10-26 思维即内心独白
- 选择：episode 的"想法"保存思维摘要（`display: "summarized"`）；纯文本只记日志，不再作为想法保存，也不交给任何人。
- 理由：思维才是真正驱动决定的内容；Sonnet/Opus 5.5 把工具调用之间稍长的文字本来就作为 thinking 块返回。已知代价：摘要常是分析口吻、英文。
- 改回：`harness.py` 里把 `thoughts` 改回取纯文本。

## 2026-10-26 免提注意力与打断
- 选择：假设主人一直戴耳机。免提时，没有点名、也不在进行中的对话里（最近 75 秒内她和主人有来回）的话，不唤醒任何心智体，作为 overheard 搭下一次唤醒；按键说话的行为不变（没点名就给主角）。戴耳机时去掉回声保护，主人开口就打断正在播放的语音，并告诉被打断的心智体。网页设置 `mf.headphones` 默认开启。
- 理由：一直开麦时不能每句话都唤醒她；戴耳机就不会把她自己的声音录进去，可以安全地打断。
- 改回：网页里关掉 headphones（恢复回声保护、不打断）；按键说话不受影响。

## 2026-10-26 组织器是内核模块
- 选择：每个组合里都有内核模块 `context`（接口 `context@1`：请求重组、读取会话信息），设计修改不能移除它；组织器本身的可塑性仍然通过 organizer.toml 体现。模块可以声明上下文段，组织器用 `module:<m>/<s>` 引用。
- 理由：模块需要能告诉组织器"该重组了"；如果组织器可以被热插拔卸掉或改坏，心智体就无法醒来修复自己。
- 改回：去掉 `env/context.py` 和 Mind 里的构造。

## 2026-10-26 免提的称呼规则与打断的细节
- 选择：
  - 免提时，短名字（"空""结衣"）只有作为称呼才算叫她：在句首、停顿或语气词后面，并且后面跟停顿、空格、句末或"你/您"；或者后面跟逗号式的停顿再接话。拉丁字母的名字在任何模式下都按整词匹配。全名在哪里出现都算。
  - 按键说话不点名时，交给正在对话的那位（75 秒窗口内），没有对话就交给主角。打字不点名仍然交给主角（[W-2]）。
  - 对话窗口从主人最后一次叫她、或她最后一次说话起算；没点名的追问不延长窗口。
  - 打断只切掉被打断的那一句；排在后面的其他心智体的话保持原来的顺序；被打断者排队中的话不再说出。
- 理由：一直开麦时，误唤醒既花钱又打扰人，宁可漏叫也不误叫；"你在干嘛小铃"这种句末无停顿的称呼会被漏掉。
- 改回：`attention.called()` 的规则；`World.barge_in()`。

## 2026-10-26 R1 在 M8 之后移植
- 选择：M8（模块系统）先合入 main；之后在 M8 上开新分支，移植 R1 独有的部分：会话、打断、保护条件、思维独白、免提注意力与打断、模块上下文段、重组请求。R1 里和 M8 重复的部分（改名、`context@1` 门面、modules 视图）作废，用 M8 的。
- 理由：M8 是用户选定的模块系统根基，已经在第 3/5 波；两边从同一个提交出发，重叠 28 个文件，而 M8 的设计更彻底（函子目录、内核成员）。
- 改回：直接合并 `r1-runtime`，由 M8 适配。

## 2026-10-26 独白只记思维
- 选择：episode 的"想法"只来自思维（摘要）；没有思维就空着，不退回纯文本。
- 理由：符合"用思维链实现独白"；会话里原话本来就都保留着，丢的只是重组后历史里那一行"我想过"。真实运行里，Sonnet 5.5 在 effort low/medium 下很少思考（25 次调用里只有 1 次）。
- 改回：`harness.py` 里，没有思维时把最后的纯文本作为想法。

## 2026-10-27 R1 移植到 M8：context@1 由内核提供
- 选择：会话和重组请求保存在组织器里；`context@1` 由内核（第四个内核接口）提供，内核把请求转发给组织器。R1 的 `ContextModule` 和 modules 视图去掉了，用 M8 的组合报告，报告里加上模块声明的段。段的变动统计和会话信息不进报告。
- 理由：
  - 组织器依赖所有环境，design 和 self 又依赖 `context@1`；如果组织器自己提供它，就会形成依赖环。内核什么也不依赖。
  - M8 的报告要求同样的配置和 genome 输出逐字节相同（[S-8]），运行时状态不能放进去。
- 改回：给组织器增加 `provides`，并让 design 和 self 去掉这个依赖。

## 2026-10-27 R1 合入 main：注意力和打断搬到 Gateway 与地块服务器
- 问题：M7 第 3 波删掉了 `World`，R1 的注意力、打断和 `user_say(..., to=)` 要搬到哪里，跨进程的部分怎么做。
- 选择：
  - 注意力在 Gateway：`Gateway.attention`（时钟用注入的 `clock.now`），`dispatch_utterance(text, hands_free)` 用 `route()`，打字的 `user_say` 用 `addressed()`，`_on_said` 收到自家心智体的话时调用 `spoke()`。R1 的 `user_say(..., to=)` 变成 `_to(text, plot, minds, strict)` 的 `minds`：没点名自家心智体时，`to` 里补上注意力选中的那位（按键说话是主角，追问是正在对话的那位，免提没人就不补）。
  - 主人的话以 `to` 为准：主人的 say 带 `to` 时，心智体只看自己在不在 `to` 里，不再按文字里有没有自己的名字判断（"未来几天"不算叫她）；`to` 为空列表就是对谁都不说，主角也只是旁听。不带 `to` 的主人发言（没有 Gateway 的情形）仍按名字、否则交给主角。冷却只在主人对这个心智体或她的联系人说话时重置。
  - 打断分两半：Gateway 选出被打断的那一句（只限自家心智体的话，`_lines` / `_on_air` 在 say 广播之后才登记），广播 `speech_cut`，调用心智体环境的 `cut_off()`；地块服务器新增会话请求 `cut {plot, key}`，只有说话者的 operator 可以发，在那句话的发言时段加 2 秒余量内有效：没人排在后面时归还剩余的发言权，并且这个说话者在本地块还在排队的话不再说出（错误码 `speech_cut`）。
  - 被打断的提示由心智体自己的 Xirang 环境保存（`cut_off` / `take_note`），下一条到达她的主人发言（语音模块或地块里的说话，哪个先到算哪个）带上一次。
  - 拉丁字母名字按整词匹配，也用于访客的名字和心智体自己说话时的 `to`（`_addressees`）。
- 理由：发言权和排队在地块服务器上，只有它能释放发言权、丢掉排队的话；只让 operator 打断，访客不能借此让别人闭嘴。提示放在心智体环境里，语音和地块两条路只会用掉一次。
- 改回：`gateway.py` 的 `barge_in`、`_to`；`plotserver.py` 的 `_rq_cut` 和 `_act_say` 里的检查；`env/xirang.py` 的 `_on_said`。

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

## 2026-10-27 R2：只用 meta 编码
- 选择：线上编码只有 meta（一个 `call(code)` 工具）。删除 `NativeCodec`、`[llm] tools`、基因组的 `codec` 字段；`codec` 仍是组合成员，由内核加入，不在心智体的定义里。设计：`docs/design/R2.md` §8。
- 理由：用户的决定。M6 实测 meta 便宜约 18%、快约 21%，插拔环境不改工具数组，缓存不失效；所有调用本来就在客户端做类型检查。
- 改回：从 git 历史恢复 `NativeCodec` 和目录里的 `native` 函子。

## 2026-10-27 R2：高阶函子与真正的不动点
- 选择：心智体的设计是一个带类型注解的 def 程序（Python 子集，只解析不执行），顶层 `def mind(me: Mind) -> Mind`，内核取 `fix`：`Mind = fix(mind)`。函子是一等值，类型 `Fn[A, B]`，可以作为参数传递（高阶）；没有 lambda、闭包和递归，求值终止。design 环境 `Redesign : Fn[Mind, Env]` 接受并返回定义。推翻 M8 的"不做高阶函子"。设计：`docs/design/R2.md` §1–§3。
- 理由：用户的决定，对应其 2026-10-25 的设想"修改 agent 设计的环境模块接受和返回 agent 模块，递归自调整成为递归定义"。带注解的 def 使类型错误能精确报告，也不需要类型推断。
- 改回：`definition/` 的语言只是 Genome 的超集；退回时把定义投影成 M6 的差异表。

## 2026-10-27 R2：改造范围与上下界
- 选择：心智体能改内核以外的全部内部：环境（只从运营者的 `enabled ∪ available` 里选）、各函子声明的可设参数（在上下界内，其余参数固定）、组织器策略、harness 与路由参数（只能调低）、显式实例与绑定、自己定义的函子。模型只能在 `[llm] allowed` 里选，默认只有当前 profile 已配置的模型。组织器策略只经 design 改，`organizer.toml` 对 self 环境变为只读镜像。
- 理由：用户的决定（推荐项）。白名单的默认值保证不会因为改造多花钱；组织器只留一条修改路径，版本才完整。
- 改回：`[llm] allowed` 放宽白名单；self 环境恢复写 organizer.toml。

## 2026-10-27 R2：试运行
- 选择：新增 `design.trial`：对提议的定义取不动点，造隔离的克隆（动作不执行、不发感知、不写历史），用后台模型在 2–3 个探针情境上和当前设计各跑一步，并排报告。每天最多 6 次，花费入账。
- 理由：用户的决定（推荐项）。RSI 需要在提交前评估；Haiku 一次约 $0.01。
- 改回：去掉 `trial` 动作和 `mind.trial`。

## 2026-10-27 R2：默认的做法（未问用户）
- 选择：
  - 这一轮叫 R2，和 R1 一样不占 M 编号。
  - 在 R1 合入 main 之后开工（R1 大改 kernel、harness、organizer、design）；R1 迟迟不合就基于 `r1-m8` 加最新 main。
  - 内建 `operator(me)` 由运营者当前的 `mind.toml` 生成，引用它的定义会跟着运营者的改动走（保留 M6 [G-1] 的语义）；v0 就是 `return operator(me)`。
  - 旧基因组在读入时转换成 `extend(operator(me), …)` 程序，计划必须不变；`codec` 字段丢弃。
  - 心智体自己的参数叫 `me`，因为 `self` 是本体环境的函子名。
  - house 这一轮不写成定义。
- 理由：最小改动、保持现有语义。
- 改回：见 `docs/design/R2.md` 各节。

## 2026-10-27 R2：`me` 的类型是 `Self`（设计审查后的细化）
- 选择：定义的入口写成 `def mind(me: Self) -> Mind`。`Self` 是心智体自己（不动点），只有 `me` 是这个类型，只能传给 `design`、`operator` 和参数类型为 `Self` 的 def，不能返回、存放或扩展；`Mind` 是心智体组成的描述（`compose` / `extend` / `operator` 的结果）。用户确认的写法是 `me: Mind`，语义不变，只是把"design 只绑定到自己"从求值时的检查变成类型规则。
- 理由：独立审查指出两者共用 `Mind` 时，`design(compose(...))`、`extend(me, …)` 都能通过类型检查，只能靠额外规则拦住。
- 改回：把 `Self` 当作 `Mind` 的别名。

## 2026-10-27 R2：实现中的自主决策
- 选择：
  - 运营者没有给 design 环境的心智体，不动点是平凡的（定义里没有 `design(me)`，她不能改造自己）；运营者启用了 design，就去不掉。默认配置 `enabled = ["time", "user", "self"]` 没有 design，这样它照样能用。
  - 存储的定义里某个成员需要的提供者被运营者撤走时（[D-10]），这个成员连同依赖它的成员一起跳过并告诉她，版本不变；钉住的成员（time、user、self、design）缺失才回滚。两位审查者之一建议这样做；比整版回滚少丢东西。
  - 运营者的组织器策略在 `ontology/genome/operator.organizer.toml`（R2 第一次启动时从 M6 的 `v0.organizer.toml`、或当时的 `organizer.toml`、或默认策略生成）；`ontology/organizer.toml` 变成只读镜像，在唤醒边界写入。
  - 运营者在 `[envs.instances]` 里给实例固定的设置总是优先；只通过这样的实例提供的函子，只能以那些实例的名字使用（审查发现换名字就能绕开固定设置）。
  - 运营者关掉心跳时，心跳参数不可设；运营者把 `active_every` 设为 0 时，它保持 0。
  - 新命令 `mindform design <mind> [--version N]`：只读地显示定义和历史。报告类命令（`modules`、`design`）不写存储。
- 理由：最小改动、保持运营者的控制、审查的结论。
- 改回：见 `docs/design/R2.md` 与 `src/mindform/definition/` 各处。
## 2026-10-27 M11 模块工具与模块管理：范围
- 选择：M8 的可视化页面改成一个分析工具（只读）：闭包模式（rests on / used by）、客户端静态检查（与参考实现在黄金集上逐字一致）、what-if 场景、组合与 genome 版本的 diff、接口视图、导出。视觉沿用 VisualProof 的语言；箭头堆叠用分层布局、`many` 总线、选中点亮其余退后来修。模块管理做到：清单（`module.toml`）、加载（内置 + entry points + `var/modules`，不得遮蔽）、五级检查、能力声明与运营者允许集（只声明与审阅，不强制）、签名分发（沿用 Xirang 的 canon 签名，用途 `module_package` / `module_index`）。进程外模块做一个最小的（JSON lines over stdio 的宿主，`library` 作示范；v1 无 requires、无 alarms、无隔离）。编号 M11（M9/M10 留给 Xirang）。设计：`docs/design/M11.md`。
- 理由：模块边界本来就是消息形的，所以分发、沙箱化和外来代码的热插拔都落在"模块可以在进程外运行"上；工具与 `propose` 必须说同一种话，所以静态解析要有共享的黄金集。
- 改回：工具是独立页面；加载器不加载任何来源时目录等于内置；`packages/library` 只是示范，进程内的 `library` 不变。

## 2026-10-27 M11 W1：清单、加载、检查与报告 v2 的落点
- 选择：（1）`module.toml` 的 `[signature]` 复述是**必填**的（`mindform module manifest <id>` 会生成，进程外模块本就依赖它），加载时与类的静态签名逐字对账，不一致拒绝；清单未知的键一律拒绝。（2）能力策略：`allowed.toml`（`allowed = [...]`）放在包目录旁，缺省为空集；`needs ⊄ allowed` 的包不注册、进报告；`--allow` 只对本次检查放行。（3）`Catalog.load` 的来源顺序固定为内置 → entry points（`mindform.modules`，值是路径或带 `PACKAGE_DIR` 的模块）→ `var/modules`（`MINDFORM_MODULES` 可改），同 id 拒绝；house 只建一份目录，`build_mind` 缺省用 `assembly.catalog()`。（4）报告 v2 里 `genomes[*]` 的形状是 `{version, reason, codec, plan: {instances, binds}, error}`：设计里与 `plan` 并列的 `binds` 折进 `plan`，使它与 `minds[*].plan` 和黄金集的 `plan` 是同一种输入；`packages[*]` 比设计多 `ok` 和 `reason`（加载结果）。版本 0（初始设计）也算一条历史。（5）黄金集 `testdata/modules_golden.json` 是一个 case 列表，由 Python 生成，`MINDFORM_UPDATE_GOLDEN=1` 时重写；错误分类集合 `report.ERROR_KINDS = name, reserved, missing, ambiguous, version, bind, cycle`。（6）`module check` 第 2 级的"惰性"只靠约定：用记录型 `Args` 构造一次、记下读过的配置键并与 `[config]` 对照；第 4 级的实例级 dry-run 用一个临时心智体的真内核（`Mind(...)` 构造但不启动），包的实例替换钉住计划里同名的成员。（7）`[S-9..14]` 的规范条文与 `spec` 标记留给 W4，这一波的测试不标 spec id。
- 理由：一条规则比"可选时才对账"简单，工具不导入 Python 就能读到类型；折叠 `binds` 让 TypeScript 引擎只有一种计划类型；真内核的 dry-run 覆盖 Protocol 结构检查，而不必伪造 `KernelServices`。
- 改回：`packages.manifest_from_dict` 放宽 `[signature]` 为可选；`report.genome_history` 改成设计原文的形状；黄金集文件改成对象只需改 `golden_json` 与测试。

## 2026-10-27 M11 W3：分发与进程外宿主的落点
- 选择：（1）签名用途 `module_package` / `module_index` 进 `canon.PURPOSES`；owner 多一个 `modules` 能力（`seed.owner_signers`），只签这两个用途，其他 owner 能力签不了包与索引。（2）`package.json = {files: [{path, size, sha256}], module: <module.toml 的 dict>, author, sig}`，归档 `<hash>.tar`（hash = 未签名清单的 canon.digest）里**第一项就是 `package.json`**，所以安装只需索引里的 `{id, version, hash, author, size, url}`，无需另传清单；tar 用 GNU 格式、按路径排序、mtime/uid/gid = 0、mode 0644，同一内容在任何时间任何目录得到同样的字节。`index.json = {packages, updated, sig}`，`updated` 是序号（每次发布 +1，不是时钟）；索引不写发布者公钥，安装时对 `trusted.toml` 的每个键验签。（3）包文件的路径正则放宽为 `[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}`、最多 8 段（Python 包有 `__init__.py` 与大小写），`__pycache__` 与点开头的项跳过，`package.json` / `allowed.toml` 是安装器的文件、不打包；链接与不合规路径**拒绝**而不是悄悄跳过。（4）安装：解包进 `var/modules/.install-<id>-*`（`package_dirs` 忽略点目录），在那里写 `allowed.toml`、跑 check 1–4（目录里排除同 id 的旧安装，重装不算遮蔽），通过后 `os.replace` 进位；旧安装先挪到 `.previous-<id>` 再删。`--index` 可给目录、`index.json` 或 http(s) URL（目录 / 结尾的 URL 自动补 `index.json`）；取索引上限 1 MiB、归档 64 MiB、单文件 8 MiB、512 个文件；http 用 httpx、不跟随重定向。（5）`[host]` 多一个 `trust`（system / known / stranger / suspicious，缺省 system；owner 直接拒绝），报告 v2 的 `host` 因此是 `{out_of_process, trust}`。（6）宿主协议的 `start.ctx` 比设计多 `name` 与 `config`：子进程里没有 `MindConfig`，父进程把实例名和清单 `[config]` 声明的键的值（`Args.get`）传过去，子进程用一个只有 `name/functor/get` 的 `HostArgs` 调 `make`。子进程在启动时就加载包并对账签名，`start` 才构造并启动实例；一次处理一条消息。（7）崩溃后的"下一个唤醒边界重启一次"实现为：下一次 `observe()`（每次唤醒组织上下文时调用）或下一个动作触发重启，预算 1 次，第二次死亡后保持停止直到配置变化重建实例；Mind 本身不认识 RemoteEnv。`observe()` 是同步的，所以父进程缓存最近一次子进程的 observe，并在 start、每个动作、每个 tune 和每个 emit 之后刷新。（8）`module check` 对进程外包的第 2–4 级仍在**父进程**导入入口类并在进程内 dry-run（检查工具可以导入；心智体的加载器不导入）；`load_package` 只造 `RemoteEnv` 子类。
- 理由：清单随归档走，索引才能保持设计里的六个字段；序号而非时间戳保证两次发布字节可比；点目录做暂存区让失败时"什么都不留下"只是一个 rmtree；trust 进清单是设计 §6 的要求但 W1 的清单没有它；父进程无法在子进程里读 `mind.toml`，传值是最小的通路。
- 改回：`index.json` 加 `publisher` 字段只需 `publish` 与 `install` 各一行；重启策略在 `RemoteEnv.RESTARTS` 与 `observe()`；`HostArgs` 换成完整 `Args` 需要把配置文件路径传给子进程。

## 2026-10-27 M11 review fixes：独立审查后的修正
- 选择：（1）归档读取先看头部再读内容：稀疏成员、单项超过 8 MiB、超过 512 项、`package.json` 不是第一项或出现两次、重复项一律拒绝；`package.json` 解析的 RecursionError 也是 DistributionError。`package.json` 的路径表里，一个文件不能是另一项的目录（`module.toml/x`），安装器的 `package.json` / `allowed.toml` 不能被列出；索引项的 `id` / `version` 按清单规则校验。（2）安装后的 1–4 级检查改在**新解释器**里跑（`python -m mindform.modcheck <tmp> --json --modules DIR --replacing DEST`）：本进程可能已载入旧版本的代码，升级必须对新代码对账。该子进程只导入内置，第 1 级"id 是否被占"改用**只读清单**的列表（`packages.registered_ids`：entry points 与 `var/modules` 的 `module.toml`，排除被替换的目录），不再导入所有已装包。`module check <path>` 对已从同一目录载入的包视为自身（不算遮蔽），CLI 路径同样。（3）包内的 Python 包按**位置**导入到自己的命名空间 `mindform_modules.<目录名>.<包名>`（父命名空间模块的 `__path__` 指向包目录），不再改 `sys.path`：两个包各带同名 Python 包也各得其码；包内自引用用相对导入；目录里没有的入口（从内置生成的清单，`mindform.env.board:BoardEnv`）照旧从环境导入。同名目录再次加载时替换该命名空间（先前的类保留自己的模块）。（4）`RemoteEnv` 在用子进程的签名之前校验其形状（列表、名字合法且不重复、动作的 description/params、流的 modality/overflow、可调项数值且 min ≤ default ≤ max），不合格视同启动失败；`act`/`tune` 的回复有超时（清单 `[host] timeout_s`，缺省 60 s；`observe` 10 s），超时、超长行、非 JSON 行都是**协议失败**：在途调用全部得到错误结果、杀掉子进程、按一次死亡计入重启预算（stdout 不再是可以随便 print 的地方）。重启预算在子进程连续运行 `[host] budget_reset_s`（缺省 600 s）后回满。这两个值是清单的宿主设置而不是 genome 可调项，为的是进程外实例的签名与进程内的类保持逐字相同（`library_remote` 对照 `library`）。（5）`load_packages` / `import_entry` 捕获 `BaseException`（`SystemExit` 是包的加载失败），只放行 `KeyboardInterrupt`；规范 [S-9]/[S-10]/[S-11]/[S-12] 明写加载、检查 2–5 级与安装后的检查会以 house 的权限执行包代码，`allowed.toml` 是审阅记录而非沙箱；[S-12] 的"什么都不留下"指包目录，`var/modules/` 与 `trusted.toml` 可能已创建；[S-13] 明写远程模块只读到 `[config]` 声明的键。（6）`publish` 扩展已有索引前先用发布者的键验签，别人签的或被改过的索引拒绝。（7）子进程 stderr 经 `journal.redact` 再进日志。（8）`modules --open` 的 Origin 校验改为与 `scheme://host[:port]` 完全相等。（9）`--key` 生成新钥时在 stderr 明说；`trusted.toml` 缺失且钥匙是本命令刚生成的，安装拒绝，除非 `--trust-new-key`。（10）`/modules` 在 `web/dist/modules.html` 未构建时给一页说明（`cd web && npm run build:modules`）而不是不能用的 Vite 源页；artifact 构建把嵌入 JSON 的每个 `<` 转义成 `<`。（11）`report.plan_minds` 对构建失败的心智体（配置点名了未知函子）在原位给 `{"error": ...}`，`mindform modules` 退出 0。
- 理由：审查员复现了每个 (A) 项；子进程检查是唯一能保证"对新代码对账"又不污染 house 进程的办法；按位置导入解决了同名包互相遮蔽而不要求作者改名；协议失败一律致命比"丢掉这一行继续"更诚实——半截协议的后果（挂起的 future、错位的回复）比重启一次更糟。
- 改回：子进程检查回到进程内只需把 `modpkg._check` 换回 `check_package(tmp, catalog=...)`；命名空间导入回到 `sys.path` 只在 `packages.import_entry`；超时与预算回满各一处常量（`env/remote.py`）；宿主设置两个键在 `packages.HOST_SECONDS`。

## 2026-10-27 M11 合入 main：genome → definition
- 选择：M11 分支（从 eb9a09f 分出）合入 main（e889f5b：R1、R2、M7 第 4–5 波）时，两边都碰到的地方取 main 的 R1/R2 模型，M11 的新增叠在上面。（1）报告 v2 里心智体的 `genome` 改为 `definition`（R2 的 `report.definition_of`：`{version, reason, source, pending, tunables, codec}`），`genomes` 改为 `definitions`：`[{version, reason, plan: {instances, binds} | null, error}]`——每个存储版本（v0 是运营者的设计 `operator(me)`）由 `Designer.stage(n)`（新加的公开方法，`version(n)` 改用它）在本次运行的配置下宽松求值（[D-10]）到静态计划，不实例化；求不出的版本（函子被撤、包被卸、越界）`plan` 为 null、`error` 记原因；条目里不再有 `codec`（只有 meta）。报告入口 `plan_mind` / `plan_minds` 以 `read_only=True` 构建心智体：一个不再成立的当前版本在报告里显示会回退到的阶段，但不写新版本。（2）`kernel.design` 改为 `mind` 接口：黄金集的 `design` 用例改为 requires `mind`，黄金文件重生成（变化只有内核的静态类型多了 `mind`、`context`，以及这一个绑定键；每个用例的解析结果不变）；[S-14] 的措辞改为 definition / definitions，编号不变。（3）`native` 编码不复存在：`modcheck.PINNED_PLAN["codec"] = "meta"`，检查用的临时心智体不再写 `[llm] tools`；`testdata/modules_sample.json` 重生成。（4）网页工具：`report.ts` 把 `definition` / `definitions` 规范化为 `Definition`（含 `source`、`pending`）/ `DefinitionVersion`（含 `error`），粘贴进来的旧报告 `genome` / `genomes` 仍接受；标签改为 "design v<n>"，Diff 选择器的种类改为 `design`（旧键 `genome:` 仍可解析），求不出的版本不进选择器；概览里显示定义源码。（5）`accept_m11` 第 5 项由"提交 codec meta"改为 R2 的改造：`design.propose(add=["board"])` + commit，`definitions` 列出 v0 与 v1 的计划，`definition` 为 v1。（6）冲突文件：`accept_m8.py` 取 main 的（第 6 项改读 schema 2 里该心智体的 `composition` 与 `definition`，逐部分与进程内报告比较）；`web/modules.html` 取分支的 Vite 入口；`catalog.py` 的 `Functor` 同时保留 `origin` / `manifest`（M11）与 `params`（R2）；`cli.py` 保留 M11 的 `modules [<mind>...] [--open]` 并加上 main 的 `design` 子命令；DECISIONS / PROGRESS 两边都留。
- 理由：R2 之后设计是一个定义程序而不是差异表，报告只能如实给出计划；黄金集对照的是真内核的类型，内核接口变了文件就必须跟着变；报告不该有副作用（回退版本由运行中的心智体自己写）。
- 改回：`report.definition_history` 一处；网页 `report.ts` 的 `definition()` / `definitions` 规范化；`Designer.stage` 可内联回 `version`。
- 没有改的：main 的 `spec/module.md` 内核成员表仍写 `kernel.design v1 (KernelDesign)` 与 "design 环境 requires `kernel.design`"（第 37、43、51–54 行），而 [S-5] 与内核代码已是 `mind`；这是 main 自己的遗留，不属于这次合并。

## 2026-10-27 XR 合入 main：主人的身体放在 Gateway，点名并进 R1 的注意力
- 问题：XR-1（分支 `xr`，基于 a98c1d6）挂在旧的 `World` 和 `Stage` 上，M7 把它们都删了。XR 的"主人在场"在 Xirang 里放在哪里，和 R1 的注意力怎么合，网页怎么接到按地块渲染的视图上。
- 选择：
  - **身体只在 Gateway 里**（`XRHub(gateway)`，`src/mindform/xr.py`）。主人在自家地块上仍是窗口 presence（没有位置，整块地都听得到，[X-8]、[W-2]、[W-6] 不变）；身体不发给地块服务器，别的 house 和访客看不到；自家心智体通过 `presence` 模块（M8 函子，`env/presence.py`）感知。
  - **只限焦点地块**：身体的地块必须是 Gateway 的焦点，别的地块的样本忽略；身体在时不跟随主心智体（`_check_follow` 不动），所有观看者的 `focus` 请求都回 `error`（沉浸中的页面要先发 `xr_pose {xr:false}`）；焦点还是变了，身体就结束。网页一侧沉浸时不跟随、不重排相机，只在焦点地块的可走地面上传送。
  - **点名顺序**（[R-3]，和 R1 的 [V-5] 合在一起）：捏合对象 ∪ 名字 > 名字 > 说话时正对的人 > 进行中的对话 > 按键说话（或打字）且有身体时，同区域离主人最近的自家心智体 > 没有身体时主心智体；免提且以上都没有：谁都不叫（R1 原样）。被捏合、朝向或"最近"选中的心智体进入对话（`attention.addressed`），并收到原因说明。提示只接受拥有身体的连接发来的，对象必须是焦点地块里在场的自家心智体。
  - **指代**只在自家地块（`_may_window` 为真的地块：主人和心智体的地）：元素 id（说法取词表里类型的名字）或在场者的指纹；别的地块忽略。附注里没有任何来自浏览器的自由文字。在别人的地块上，presence 的文字只用区域和 zone 的 id，不用持有者写的标签（和内容信任 [X-42] 同理）。
  - **附注**留在心智体的 Xirang 环境上（`XirangEnv.note_for(text, note)`，最多 8 条，120 秒过期），只跟着那一句话走：语音路径和地块的 say（`_on_said`）都用 `take_note(text)` 取，和 R1 的打断提示合在一起；情节历史里保留（`organizer.render_episode`）。
  - **线格式**：客户端的 `presence` 改名 `xr_pose`（v2 里 presence 已经指地块里的在场者），带 `plot`，坐标用地块内的本地坐标，角色一律用浏览器里的 id（指纹）；`point {plot, target}`、`gesture {kind, to}`、`voice.to/by`、`xr_debug` 和 `reload` 照旧；`heard.to` 是指纹列表。见 `docs/design/world-protocol.md` 的 XR 部分。
  - **Vision Pro 是外放**：沉浸时按"没戴耳机"处理（回声保护打开，主人的声音不触发打断），除非地址里写了 `?headphones=1`；退出后恢复 2D 的设置。R1 的打断在 2D 里不变。
  - 规范 [R-1..R-7] 保留原编号（字母 R 在 main 上没被占用），按地块改写；[W-2]、[V-1]、[V-5] 加上指向 [R-3] 的说明。
- 理由：
  - 放在 Gateway 里，不用改 Xirang 的地块协议和规范，主人在自家地上的特权（整块地都听得到）也不变；把身体做成地块里真正会移动的 presence，主人说话就要排队、只在同区域听得到，还要受移动预算限制，等于推翻 [X-8]。
  - 正对着说话是 XR 里最自然的点名方式，所以排在进行中的对话前面；"最近的一位"只在按键说话时用，免提时背景里的说话不该唤醒任何人（R1 的成本考虑）。
  - 别人地上的元素和标签是别人写的，以主人的信任进入心智体会绕开 [X-42]。
- 改回：`xr.py` 的 `XRHub.route`（点名顺序）和 `_point_at`（指代的范围）；`presence.py` 的 `choose_addressees`；`gateway.py` 里 `xr.` 开头的几处钩子；网页 `media-controls.ts` 的 `headphonesNow`。
- 留给主人决定：免提时"正对着她"是否也唤醒她（现在会；麦克风一直开着时，看着谁随口说一句就会花一次调用）。
- 独立审查后的补充：
  - XR 的点名只算听得到主人的心智体。主人在别人的地块上是访客，只在自己 presence 所在的区域被听到（[W-6]），所以捏合、朝向和"最近的一位"只在那个区域里找；指向别处的心智体的提示忽略。
  - 持有者写的区域和 zone 标签，只在主人自己持有的地块上用来描述位置；心智体的地块和别人的地块一律用 id。否则一位心智体写的文字会以主人的信任进入其他心智体。
  - 顺带修了 main 的一个问题：焦点移到别人的地块时，主人的访客 presence 要站到那块地上第一位自家心智体旁边（以前取的是旧地块的主心智体，结果站在门口，谁都听不到）。

## 2026-10-27 XR-1 的自主决策（从 `docs/design/XR.md` §9 搬来）
- 选择（都是默认值，XR.md §9 有理由和改法）："看着谁说话"用头部朝向（20° 进入、28° 退出，停留 0.4 s），因为网页拿不到眼动目光；挥手唤醒，每位 20 s 一次，只在 `?hands=1` 时有；不同区域的角色声音距离衰减后再乘 0.35；主人还不能直接用物体，只能指；只传送不平滑移动；有语音时进入要点两次（先开麦克风），每次进入都重新预热；面板宽 0.40 m、距眼 0.75 m、偏左 28°，每次传送后重新摆放；樱花垂枝下不能传送；主人的身体 15 s 没消息算离开，之后可以被新连接接管；浏览器测试默认不跑（`MINDFORM_BROWSER=1`）；工作室在 XR 里保留 2D 的剖面（没有前墙和右墙），加了天花板。
- 改回：见 XR.md §9 每一行的"怎么改"。

## 2026-10-27 主人的地块用主人的时区
- 选择：house 播种主人的地块时，`utc_offset` 取主人的时区（第一个心智体的 `timezone`，按启动那一刻计算）；每次启动时，已经播种的、由本 house 托管的主人地块，如果时区不同，就由持有者的服务器发布一个新版本（`PlotServer.set_utc_offset`）。模板里的 480 只在没有给出时区时使用。
- 理由：模板是从工作室转换来的，写死了 UTC+8。主人在柏林时，下午一点 Sora 的家是夜里八点，网页的天色和心智体看到的"当地时间"都和她们自己的时钟对不上，她们每次心跳都会注意到。
- 已知限制：时区按启动时计算，夏令时切换要等下一次启动才会更新。
- 改回：`house.py` 里不再把 `utc_offset` 传给 `seed.ensure_records`。

## 2026-10-27 心跳改用 Sonnet 5.5、effort high
- 选择：demo 配置的后台路由（心跳、闹钟、伙伴消息等，凡不是主人对话触发的唤醒）从 Haiku 5.5 low 改为 Sonnet 5.5 high；后台每次唤醒的花费上限默认从 $0.1 提到 $0.5。现有三个心智体的 `var/minds/*/mind.toml` 同步修改（备份在 `mind.toml.bak-haiku`）。
- 理由：用户的要求。日志显示，Haiku 在 low effort 下几乎每次心跳都判断"没有什么在叫我"然后休息，提示"你有精力"时也一样；希望更强的模型和更深的思考能让她们主动做事。上限不提高的话，Sonnet high 的心跳走几步就会被截断。
- 代价：粗算每次心跳 $0.02–0.05，三人常驻每小时约 $0.4–0.9，一直开着一天约 $10–20；到总上限（$50）时自动暂停。
- 改回：`mind.default.toml` 的 `[llm.profiles.demo] background` 和 `[llm.params.background] effort`，以及 `harness.ACTIVATION_BUDGET_USD`；现有心智体用备份覆盖。

## 2026-10-27 M11 W5 site：模块网站的服务器端落点
- 选择：（1）新模块 `src/mindform/modsite.py`（aiohttp）：`HomeSource`（`var/minds` + `var/modules`，按注入时钟每 2 s 轮询 `mind.toml`、`ontology/genome/`、模块目录的 mtime/size，变了就用 `plan_minds(read_only)` 重算，报告内容真的变了才 `seq+1` 并推 SSE；整体算不出来时保留上一份并在 `sources.home.error` 里说）、`HouseSource`（`--house URL[?token=]`，每 5 s 用 aiohttp 取 `/modules.json`，token 只发不显示；不可达时它的心智体从合并报告里退出、`ok/error` 进 `sources` 与 `/events` 的 `source` 事件）、`Site`（合并：同名心智体 house 优先，目录与包按 id 并集、服务取并集；每个心智体多一个 `source: "home" | "house"`；顶层多 `seq` 与 `sources`）。（2）路由按设计 §10.2；`/api/catalog`、`/api/packages` 返回 `{seq, catalog}` / `{seq, packages}`（对象而不是裸数组，可扩展）；`/api/check` 的 `catalog` 可选 `"house"`（默认，内置 + 包）或 `"builtin"`，目录里没有的函子 id 返回 `error_kind: "unknown"`（与页面引擎一致）；body 上限 1 MiB（aiohttp 的 413）。（3）守卫从 `gateway.py` 抽成 `src/mindform/guard.py`（`Guard`、`not_framed`、`LOOPBACK`、`hostname`、`netloc`、`viewer_host`），Gateway 在 `start()` 里构造 `Guard(host, allowed_hosts, lambda: self.access_token)`，行为与测试不变；网站用同一个 `Guard`（回环地址且无代理名时不要 token），cookie 名统一为 `mindform_token`。第 1 波 `modules_app` 自己的 Origin 全等检查让位于 Gateway 的 netloc 比较（浏览器不会发带路径或不同 scheme 同 host:port 的 Origin）。（4）命令：`mindform modules serve|export` 在 `main()` 里先于 argparse 分派（`modules` 的位置参数是心智体名，argparse 不能同时有子命令），`mindform modules [<mind>...] [--json]` 原样保留；`--open` 等于 `serve --open --port 0`；两者都接受 `--minds/--modules/--no-world/--profile`。（5）导出：`index.html`（全部心智体）、`m/<mind>.html`（单个）、`report.json`；报告以 `<script id="report" type="application/json">` 插在 `<body>` 开头（页面脚本是 `type="module"`，延迟执行），`<` 写成 `<`；导出的报告去掉 `seq` 与 `sources`；页面没构建时报错退出 1。（6）规范 [S-15] 与标 `S-15` 的测试在 `tests/test_modsite.py`；验收第 8 项用子进程起 `serve --port 0` 读打印的 URL，非回环用 `127.0.0.2`（和 Gateway 测试一样：守卫不认它是回环，但不暴露到网络）。
- 理由：报告内容比较而不是 mtime 比较，避免空白编辑引发无意义的刷新；house 优先是因为那是正在运行的组合；守卫只抽不改，Gateway 的 42 个测试原样通过；预分派比重构 `modules` 为子命令改动小且不破坏既有用法。
- 改回：`modsite.py` 一处；`Gateway.start()` 里的 `Guard(...)` 换回内联中间件；`cli.main()` 顶部三行。

## 2026-10-28 三个分支合入 main（`integrate-1028`）
- 问题：`fix-xirang-tz`、`config-sonnet-heartbeats`、`worktree-m11-modtool`（M11 第 5 波）各自基于 XR 之前的 main。
- 选择：在集成分支 `integrate-1028` 上按从小到大的顺序各做一次合并提交，全部检查通过后快进 main。DECISIONS 的冲突都是
  两边在文末追加，两边都保留；`gateway.py` 自动合并（XR 加的钩子和 M11 抽出的守卫不重叠，守卫函数 XR 没有改过）。
- 第 5 波合并前做了独立审查，成立的问题在集成分支上修复，见 `docs/reports/M11.md` 第 5 波一节。
- 改回：main 回到 c39684c，三个分支仍在。


## 2026-10-28 组织 Intercordial，仓库转过去（用户的决定）
- 选择：用户建了组织 Intercordial（心际穿越），要求把项目搬过去。`Intercordial/Mindform` 已转到 `Intercordial/Mindform`，仍是私有；本地检出的 `origin` 改为新地址（GitHub 对旧地址自动重定向）。转移时本地 main 领先远程 10 个提交，没有推送 main；`worktree-split-1` 分支带着它们。
- 理由：调研结论（`docs/design/SPLIT.md` 第 0 节）：四个部分最终各自成仓库，先有组织、先在一个仓库里把边界变硬。
- 改回：`gh api -X POST repos/Intercordial/Mindform/transfer -f new_owner=LucianoXu`，再 `git remote set-url origin https://github.com/Intercordial/Mindform.git`。
- 提醒用户：vault 记录 `~/vault/assets/1-projects/Mindform.md` 的 `remote` 字段（我不改 vault）。

## 2026-10-28 SPLIT-1：一个仓库里的四个包（自主决策，设计 `docs/design/SPLIT.md`）
- 用户没回答的两件事取了默认：（1）演示单独成包（`apps/house`：house、Gateway、XR、语音视觉、命令行、模块工具，和 `prefab/`、`web/`、`pet/` 一起属于演示），心智体运行时（`packages/mind`）里没有天野的东西；（2）网页这一步不拆，`web/` 仍是一个 Vite 项目，将来地块渲染器归息壤。
- 目录与名字：`packages/kit`（`mindform-kit`）、`packages/mind`（`mindform-mind`）、`packages/xirang`（`xirang`）、`apps/house`（`mindform-house`，`mindform` 命令在这里）；根目录是不打包的 uv 工作区（`mindform-workspace`）。kit、mind、house 共用 PEP 420 命名空间包 `mindform`（各自的 `src/mindform/` 和 `src/mindform/env/` 都没有 `__init__.py`），导入路径不变；息壤改名为顶层的 `xirang`（`mindform.xirang` → `xirang`，`mindform.env.xirang` → `xirang.env`）。理由：kit 和 mind 的名字以后再定，现在不让所有导入改名；息壤要独立，先把名字定下来。
- 原来的 `packages/library`（模块包 `library_remote`）搬到 `packages/mind/modules/library`，让 `packages/` 只放工作区成员。
- 测试：每个包一个测试包（`kit_tests`、`mind_tests`、`xirang_tests`、`house_tests`），名字各不相同，从根目录一起跑也不冲突（pytest 的 `pythonpath` 把四个包目录加进去）；测试按它需要的最上层的包放；测试之间的导入只能顺着依赖方向（house 的测试可以用 `xirang_tests.fixtures`，反过来不行）。`tests/xirang/fixtures.py` 拆成部署（`xirang_tests/fixtures.py`）和心智体的身体（`house_tests/bodies.py`）。根目录的 `conftest.py` 只有标记和浏览器测试的开关，心智体的夹具在 `mind_tests/conftest.py`，house 的测试从那里导入。
- 规范：每个包有自己的 `spec/`，编号不变；`tests/test_spec_coverage.py` 要求每个包用自己的测试覆盖自己的条文，只有下游才测得到的列在 `spec/covered-downstream.txt`（棘轮：只能变短）。现在 kit 26 条（模块一致性测试都是在整个心智体上测的）、mind 1 条（L-7）、息壤 7 条（X-1、3、5、40–43）、house 0 条。
- 边界检查自己写（`tests/test_boundaries.py`，用 `ast`，延迟导入和 `TYPE_CHECKING` 也算），不引入 import-linter；它还核对第三方导入都在该包的依赖里、各包声明的工作区依赖正好是允许的那些。
- `keys.Signer`（kit）的缺省策略是全部 `ask`；心智体的调用方表 `identity.DEFAULT_POLICY` 在装配身份环境时合并（`assembly._make_identity`），测试里需要它的显式给出。理由：kit 不应知道心智体有哪些调用方。改回：`Signer.__init__` 里合并一个缺省表。
- `canon.py` 搬进 kit，签名的域前缀仍是 `xirang/<purpose>/v1`，模块包的签名也是（线上格式，已有签名照样有效）。
- `catalog.Services` 改为按名字取的常量表（`services.get("xirang")`）；`assembly.BUILTINS` 只剩心智体自己的函子，`house_catalog.BUILTINS` 在 `social` 之后插入 xirang、voice、glance、watch、presence（报告里的顺序不变）。prefab 生出来的心智体（配置里有这些环境）必须用 house 的目录构建，用心智体的目录会报"未知函子"。
- 模块检查的结果格式（`Level`、`CheckResult`、`render_check`）搬进 kit 的 `packages.py`；`modpkg` 仍按模块名运行 house 的检查器（`python -m mindform.modcheck`，`modpkg.CHECKER`），不导入它。
- 地块模板是世界实例的数据：`seed.load_template(name, directory)`、`seed.ensure_records(..., template_dir, ...)` 都要显式给目录，house 传 `world/plots`；标准词表随包发布（`xirang/std/`）。
- `paths.REPO_ROOT`：`MINDFORM_ROOT`，否则按 `paths.py` 在仓库里的位置算。
- 这一步不做：不改 kit 和 mind 的导入名、不发布到 PyPI、不搬仓库、不加 LICENSE（许可证要用户决定）、不拆网页。
- 改回：整个分支不合并即可；单项见各文件的提交（`worktree-split-1`）。

## 2026-10-28 先不做独立项目，先把边界硬化合入 main（用户的决定）
- 选择：模块系统、心智体、息壤暂不拆成独立项目，也不搬成独立仓库（`docs/design/SPLIT.md` 的第二步暂缓，第 8 节的
  条件只作将来参考）；四个包留在 `Intercordial/Mindform` 一个仓库里，SPLIT-1 的硬化边界快进合入 main。
- 保持不变：息壤的导入名 `xirang`、各包的 `spec/` 与 `covered-downstream.txt`、边界检查。它们不以独立为前提：
  边界检查和覆盖棘轮在一个仓库里同样有用；改回 `mindform.xirang` 只会再动一遍全部导入。
- 理由：用户的决定。调研的结论本来就是先在一个仓库里硬化边界；独立的时机看接口是否稳定、有没有外部使用者。
- 改回：要独立时按 `docs/design/SPLIT.md` 第 8 节做第二步。
## 2026-10-28 M12 Lean 规范
- 选择：规范改为 Lean 优先。有 Lean 对应的条文以 `spec/lean/`（lake 项目，核心 Lean v4.35，不依赖 Mathlib）为准，Markdown 保留编号、文字和到 Lean 声明的链接（`Lean: 名字`），覆盖测试检查链接存在。范围：Xirang 注册表状态机与土地规则定理、canon 编码与域分隔签名、模块系统与定义语言、地块协议与权限；harness / LLM / 界面不 Lean 化。每个模块先写可执行定义和黄金集导出，Python 与 TypeScript 对黄金集做差分；定理按最怕出错的性质排序；公理（签名、哈希）逐条列出。节点直接运行 Lean 编译程序的"B 路线"留到 M9 共识时决定。分工：agent 写初稿和证明，用户审定义与定理陈述（交付 `docs/reports/M12-statements.md`）。设计：`docs/design/M12.md`。
- 理由：团队是形式化方向的学术团队，Lean 对用户比自然语言更精确；可诚实 claim "设计在 Lean 中形式化并证明性质，实现与 Lean 参考实现在黄金集上一致"（与 Cardano / Tezos 的规范同档）。
- 改回：删除 `spec/lean/` 与 Markdown 里的 `Lean:` 链接，覆盖测试回到只查一致性测试。

## 2026-10-29 息壤：宪法和 M7 之后的设计（用户的决定）
- 问题：M7 之后的息壤怎么设计，用一部宪法写下哪些是保证。
- 选择：宪法 `docs/SPEC-SEED/XirangConstitution.md`（53 条，附审计对照表）；设计和理由在 `docs/SPEC-SEED/Xirang.md` 第 5–15 节。要点：
  - 世界是元素树，地形由种子生成、可以挖填，地块里地形的改变归地主；地块是地籍，随处申领，不设每人上限。
  - 失效只有一个期限（不少于 30 天），期满成废墟，任何人（包括原地主）都可以申领；授权在换主后继续有效。
  - 外观分两层：形状给规则，上传的模型只是皮肤；元素的类型和设计是普通的署名作品，不设管家发布的标准词表；闭源元素即服务；只做运动学。
  - 协议没有货币，货币是模块，骗局算玩法；现实货币交易（包括法币买卖土地）的禁令是我们世界的服务条款，协议保持中立。
  - 登记链最终是以合格地主为验证者的 BFT 许可链，管家不设为可信；世界只能加严；管家消失时按升级程序更换；升级须合格地主的特定多数。
  - 不做：密钥的轮换和恢复、罢免仍在履职的管家。
- 默认（Claude 定的）：失效期的下限 30 天；标为本地的开发测试世界不受期限下限约束。
- 理由：见 Xirang.md（链游的教训；链是地籍不是经济；只有唯一且可转让的东西需要共识）。
- 取代 2026-10-26 Xirang 各条中的：申领相邻、宽限期与 `restore`、管家发布标准词表、资源包决定外观、授权换主即清。规范和代码还是旧的，要改的地方列在审计对照表里，实现时先改 `docs/design/M7.md`。
- 改回：宪法是新文件；Xirang.md 回到 1fc81c2 的版本。

## 2026-11-01 vault 可以访问；公司规划放进 vault（用户的决定）
- 选择：去掉 AGENTS.md 里“不访问 `~/vault`”的两处硬约束（用户：这条要求不对，直接去掉）。在 vault 的
  `assets/2-areas/Intercordial/` 建 Intercordial 的 area，起一块 JSON Canvas 白板 `约束与决定.canvas`，说明在同目录的
  `Intercordial.md`。
- 默认（Claude 定的）：白板是总览，卡片位置归用户：Claude 不移动已有卡片，只改文字和连线，新卡片放「待整理」组；
  细节仍以本仓库的 DECISIONS、`spec/`、`SPEC-SEED/` 为准，卡片注明来源。第一版的 49 张卡片由 Claude 从这些文件整理。
- 理由：用户要一块基于文件的电子白板来统筹设计约束和决定，并且要保留位置信息（JSON Canvas 把位置存在文件里）。
- 改回：AGENTS.md 的那两行见 git 历史；删掉 vault 里的 `assets/2-areas/Intercordial/`。

## 2026-11-04 模块系统简化：只用显式绑定、去掉 many、内核接口改走上下文（用户的决定）
- 选择：D1 需求只绑定到定义里写明的成员，解析从不按接口搜索（`ambiguous` 消失，加成员不改动别的绑定，有定理）；
  D2 去掉 `many`，组织器和工具循环通过心智体的位置拿到同一份环境列表；D3 `kernel.events`、`kernel.services`、
  `context` 经模块上下文提供，不再是需求，`mind` 仍显式绑定到内核；D4 找唯一提供者只是写作工具（生成运营者设计、
  展开 `propose` 简便写法），写下的结果是显式的。母版：`docs/design/ModuleSystem.lean`（12 定理、32 个 `#guard`、
  0 sorry）。
- 理由：用户要求简单；显式绑定让组合局部、可读，存下的定义写明每条边。
- 尚未做：按母版重做 `module.md`、`environment.md` [E-8]、R2 §2.3、Python、黄金集、网页引擎、`spec/lean`。
- 注意：母版在 `worktree-m12-lean` 工作树里；主检出的同名文件仍是旧版，需要复制过去。
- 改回：旧版母版没有进过 git，它仍原样在主检出的 `docs/design/ModuleSystem.lean`；代码尚未改。

## 2026-11-04 AgentProtocol 草案；协议独立成仓库（用户的决定）与准备
- 选择（用户）：模块化的边界放在 agent 与环境之间；心智体 = 运行时 + 一个 agent + 一组环境，Kind 全部取消；
  协议的设计和实现切出来，作为 Intercordial 组织里一个单独的仓库。
- 草案：`docs/design/AgentProtocol.md`（纯规范，71 条 `[AP-n]`）与设计说明 `docs/design/AgentProtocol-notes.md`；准备：`docs/design/SPLIT-PROTOCOL.md`。
- 默认（agent 取的，待用户确认）：溢出策略只留 `drop_old:N` 和 `latest`；去掉 `ActionSpec.confirm` 和可调参数
  `tune`；`instructions`/`observe` 改为约定名的片段；`voice.utterance` 归为 `text` 感知；仓库名建议
  `Intercordial/mindform-protocol`、导入名 `mindform_protocol`；规范条文建议英文；先在本仓库做工作区包
  `packages/protocol`，满足触发条件后再搬出；远程仓库在用户同意前不创建。
- 待用户：AgentProtocol 设计说明第 11 节的待定问题；名字、规范语言、许可证。
- 改回：两份文档都是草案，代码未改；删除即可。

## 2026-11-04 信任移出协议，改为来源（用户的意见，agent 赞同并据此修订）
- 选择：五级信任不再是 AgentProtocol 的字段；协议只保留中性的来源 `origin`：按环境划分命名空间、由运行时加前缀，
  派生感知只能继承来源（[AP-11]–[AP-13]）。信任是身份环境之上的社交/通信模块的性质；信任门的 `pending`、
  `quarantine` 和信任授权 `assigns` 删除，陌生人消息由社交等环境自己处理；运行时只剩流的 `wake` 和按来源的限速，
  主人不受限速用 `rate.overrides` 表达；需要信任判断的环境（如 claude_code）拿到 `cause_origins` 再问身份环境。
- 同时：AgentProtocol 改写为纯规范（草案 2，71 条），背景、比较、参考 agent、迁移、待定问题移到
  `docs/design/AgentProtocol-notes.md`。
- 影响：`mid_turn` 的打断条件从“主人在交互流上说话”变成“任何触发唤醒的交互流感知”（设计说明第 11 节第 6 问）。
- 改回：草案 1 没有进 git；要改回，就按设计说明第 2 节的描述重新加上五级信任字段、`assigns` 和信任门。代码未改。

## 2026-11-04 二进制载荷统一为 binary（用户的决定）
- 选择：AgentProtocol 的模态从 text、event、image、audio、video 改为 text、event、binary；binary 载荷是
  `{ media_type, data, text?, duration? }`，`caption`、`transcript` 合并为 `text`。离散 binary 流声明 MIME 模式
  `types`，agent 以 MIME 模式声明 `accepts`，签名检查按覆盖关系匹配（错误 `unsupported_type`）；流的形态 `media`
  改名为 `live`，只用带参数的 `format`，与 agent 的 `live` 列表完全匹配。不做去掉数据只送文字的降级投递。
- 理由：三种载荷结构相同，差别只在 MIME 类型；按 MIME 匹配更精确，也和实时流共用一套词汇。
- 文档：`docs/design/AgentProtocol.md` [AP-11]、§3.5、§3.9、[AP-28]、[AP-29]；设计说明第 3 节。
- 改回：恢复五种模态和按模态的 `accepts`；代码未改。

## 2026-11-04 唤醒移出协议：agent 对外只是感知流到动作流（用户的决定）
- 选择：AgentProtocol 草案 3 只规定边界上看得见的东西（[AP-5]）。删除回合模式与双工模式、`wake`/`done`/
  `cancel`/`unseen`、退避、合并等待、中途打断、唤醒限速和预算；AgentSpec 只剩 `name`、`version`、`accepts`、
  `live`。运行时与 agent 之间是有序的单条 `perceive`，加至少一次投递：`ack { upto }` 确认、确认窗口 `window`、
  重启后重发未确认的感知；溢出时以 `loss` 报告。流的 `wake` 与 `interactive` 合为描述性的 `attention`
  （`reply`、`notice`、`ambient`）。组合变化随时生效。规范从 71 条减到 63 条。
- 移去哪里：今天运行时里的收件箱、触发、限速、合并等待、中途打断、重试退避、一回合内形状不变和预算，成为参考
  实现的回合制适配层（设计说明第 6 节，非规范），参考 agent 和 Claude Code agent 共用。
- 理由：全双工模型没有唤醒；从外界看重要的是输入和输出。规范与实现分开。
- 改回：草案 3 之前的版本没有进 git；要恢复唤醒语义，按设计说明第 6 节的描述写回规范。代码未改。

## 2026-11-04 媒体压平：帧即 binary 感知（用户的决定）
- 选择：AgentProtocol 草案 4 删除实时流和媒体段（段的开始、块、结束、段编号、块序号、滞后丢弃、agent 的实时格式
  列表）。连续的音视频是一串 binary 感知，每条一帧或一块；MIME 类型可以带参数，带参数的模式只匹配参数相同的类型。
  流只剩一种。规范从 63 条减到 59 条。
- 理由：来源、顺序、溢出、丢失报告、确认和重发对帧自动适用，不必另有一套平行机制；简单。
- 代价：每帧一个感知外壳（帧取 100 毫秒以上时可忽略）；重启后可能重发过时的帧，由 agent 按 `ts` 丢弃；一句话的
  起止成为环境的约定。
- 文档：规范 [AP-11]、§3.5；设计说明第 4 节。
- 改回：按设计说明第 4 节的描述恢复实时流；代码未改。

## 2026-11-04 交互层与构造层分开；交互规范用反应式图（用户的决定）
- 选择：先定交互接口。`docs/design/InteractionGraph.md`（草案 1，48 条 `[IG-n]`）以反应式图定义交互：一种节点，
  四种端口（流、输入、服务、调用口），两种边（流边、调用边）；agent、环境和 kernel 都是节点。节点怎样构造、配置、
  接线是构造层（函子、计划、显式绑定、热插拔）的事，之后另写；AgentProtocol 将重组为交互规范之上的 agent 用法说明。
- 取的默认（agent 提议、用户同意）：状态流与事件流是同一种流的两种 `kind`，状态流的值是最新一项，连接时先发当前值；
  动作与接口方法合为服务，动作是接口 `actions@1`；可靠投递是输入端口的属性，任何节点都可以要求。
- 随之的取舍（agent 取的，待用户确认）：片段与 `render` 改为状态流（`instructions`、`state` 是约定名的状态流）；
  `shape` 改为 `kernel.graph` 状态流；环境的 `hint` 改为普通的事件流；动作结果不再有 `is_error`，失败统一为调用错误
  （`message` 对 `actions@1` 是给模型读的）；载荷模态 `event` 改名为 `json`，避免和事件流混淆；`internal` 标志删除，
  谁收到由边决定；构造依赖要无环，数据流允许有环（[IG-21]）。
- 改回：交互规范是新文件，删除即可；AgentProtocol 草案 4 仍在。

## 2026-11-05 可视化：与库无关的信号接口 graph-signals/1（用户的决定）
- 选择：观测不进交互规范。定义一个与具体反应式库无关的信号接口 `docs/design/GraphSignals.md`（草案 1，25 条
  `[GS-n]`）：反应式图由元素和连接组成，信号源报告一阶视图（`snapshot` 加增量）和活动（按窗口聚合的流量、积压、
  延迟，活动区间 `span`，按需采样的单项 `item`）；信号不改变被观察的图的行为，跟不上时丢旧信号并报告 `gap`，结构
  信号丢了就重发快照；不带数据内容。录制即 JSON lines，可回放。第 9 节规定交互图运行时的映射。
- 实现：在反应式库里内建钩子（不用 monkey patching），没有观察者时只付一次判断的代价；rxplus 实现它（用户提议）。
- 待用户：是否把 kit 的 asyncio 反应式核心加上信号钩子做成 rxplus 2.0，并让协议仓库依赖它（原计划协议仓库只用
  标准库）；查看器做在哪里（建议在模块网站的基础上做）。
- 改回：删除该文件；交互规范不受影响。

## 2026-11-06 查看器项目 Reacting（用户的决定）
- 选择：反应式图的查看器独立成项目 Reacting：GitHub 私有仓库 `Intercordial/Reacting`，本地在
  `~/vault/assets/1-projects/Reacting`。首个提交 `7232d6b`：README、信号接口 `docs/spec/graph-signals.md`（草案 1，与本仓库
  `docs/design/GraphSignals.md` 相同）、查看器设计 `docs/DESIGN.md`（结构、状态模型、视图、录制、性能、演示源、
  R0–R6 里程碑）。
- 授权：本分支分出得早，它的 CLAUDE.md 仍写着不要在 `~/vault` 里工作，agent 据此提醒过；其实 2026-11-01 的决定已去掉这条约束（见上）。用户明确要求放在 vault 里（先误建在 `~/vault/project`，随即按用户的更正移到 `~/vault/assets/1-projects`，误建的目录已删除）。agent 只
  新建了 Reacting 目录，没有读写 vault 的其他内容。`~/vault` 本身是 git 仓库，它的 `.gitignore` 忽略 `assets/`，
  所以嵌套的 Reacting 仓库不出现在 vault 的 git status 里。
- 待定：信号接口以哪个仓库为家（建议 Reacting，Mindform 与 rxplus 引用它）；查看器的界面框架；许可证。
- 改回：删除 GitHub 仓库与本地目录。

## 2026-11-06 息壤改名为环屿 / Atoll（用户的决定）
- 选择：世界协议改名为「环屿」/ Atoll，此后完全用这个名字；标识符 `atoll`，签名域 `atoll/{purpose}/v1`。
- 理由：百度的元宇宙「希壤」也写作 Xirang，同音同类；用户也觉得「息壤」字形重、Xirang 难念。名字写在每个签名的
  域分隔里，世界离开本仓库、有了外部地主以后再改就是线上不兼容，所以趁拆分前改。Atoll 取达尔文的沉降说：中间的
  火山岛（公司）沉下去，住户造的那圈礁留下来继续长；一个协议许多世界，即许多环礁合成群岛。「环屿」是一圈小岛，
  读音同「寰宇」；不用「环礁」，因为「礁」字重，又有触礁、暗礁、南海岛礁和比基尼环礁的联想。比较过并放弃的：
  兰亭（太熟）、方寸（英文难配）、共栖 / Convivia、陌邻（近陌陌）、比邻（已有同名社交应用）、Tessera（NFT 协议）、
  Cordia（元宇宙 NFT）、Atrium（同类已有多个）。
- 做法：改名在 Atoll 的快照里机械完成（见下一条）。本仓库剩下的代码里还有 xirang 字样（kit 的签名域、
  `IdentityEnv.xirang_signers()` 等），随 AgentProtocol 重构去掉；DECISIONS、PROGRESS、reports 等历史记录不改。
- 改回：Atoll 仓库里反向做一次同样的机械替换。

## 2026-11-06 拆成 Mindform、Atoll、House 三个仓库（用户的决定，做法是 agent 简化后的）
- 选择（用户）：原来息壤的全部给 Atoll，其余演示的东西（模型、桌宠、查看器等）给另一个仓库，都推到 Intercordial；
  Mindform 只留 agent 协议与 agent 实现。可以 breaking change，代码跑不起来也没关系，Atoll 和 House 以后多半重做；
  下一步先做 Mindform。取代 `docs/design/SPLIT-PROTOCOL.md` 另建协议仓库的方案（协议留在 Mindform）。
- 做法（agent 取的默认）：
  - Atoll 和 House 是快照：各一个导入提交，注明来自本仓库 1be60e0，不带 git 历史（历史留在这里）。用户在主检出里
    未提交的 `docs/SPEC-SEED/Xirang.md`、`XirangConstitution.md` 按主检出的版本带走，`AGENTS.md` 的改动并进本仓库新的
    `AGENTS.md`。
  - Atoll（`/data/Atoll`）：`packages/xirang` 全部（含心智体的身体 `env.py`，它仍导入 Mindform，重做时换成讲 agent
    协议环境接口的适配进程），规范、Lean 的 Canon 与 Xirang 部分、registry/plot/canon 黄金集、M7 设计与报告、种子
    文档（Atoll、AtollConstitution、ArtStyle）；kit 的 canon、keys、redact、clock、schema_check 复制进去。机械替换
    xirang→atoll、Xirang→Atoll、息壤→环屿、条目号 X-n→A-n；宪法序言里《山海经》的引文保留「息壤」，种子文档的命名
    一节按新名字重写。导入时 `lake build` 通过，pytest 378 过、4 失败、10 个文件缺示例世界（`world/plots` 带演示角色，
    留在 House，Atoll 不含 角色内容）。
  - House（`/data/House`，用户原称 misc，agent 建议改名 House，用户确认）：`apps/house` 全部（含命令行与模块工具）、
    `web`、`pet`、`prefab`、`world`、`assets`、全部旧验收脚本与演示脚本、演示的文档（GUIDE、M5、M6、XR、
    world-protocol、XRSupport、M4–M6 与 XR 报告）、一份 testdata；同样的机械替换。依赖用 git 钉在本仓库 1be60e0 的
    kit 与 mind 和 Atoll 上。
  - 本仓库：删掉上述内容；只留 kit、mind、沙箱、书库、Lean 的 Module/Definition/Canon、设计文档与历史记录。因 house
    离开而没有测试的 27 条（kit 26 条、mind 的 L-7）列进各包的 `spec/untested.txt`（原 `covered-downstream.txt`），只减不增；
    kit 与 mind 测试里指向息壤条目（X-4、X-40）的标记去掉，测试本身保留。`mindform` 命令、验收脚本和模块工具都随
    House 走，agent 协议的实现再带来新的。
  - 推送：在组织里建私有仓库，内容推到 `import` 分支，由用户设为 main（本会话的规则不直接推 main）。
- 理由：Atoll 和 House 都要重做，先把它们修干净再搬是浪费；快照加不带历史最简单，旧历史都在本仓库里查得到。
- 改回：在本仓库回退拆分的提交即可恢复全部内容；删除两个新仓库。

## 2026-11-06 清理本仓库：本地残留、var、书库搬到 House、标签 `pre-protocol`（用户的决定，做法是 agent 的）
- 选择（用户）：`var/` 里的状态不留，删掉；停掉旧的模块网站进程（`mindform modules serve --port 8780`）；`packages/`
  先不动；打标签，新的协议包从零写；书库 `library/` 搬到 House。
- 做法（agent 取的默认）：
  - 删掉：`var/`（三个心智体的状态与身份密钥、主人密钥、本地环屿、账本）、`pet/` 与 `web/`（只剩 `node_modules`、
    `dist`）、`packages/xirang/`（只剩 `__pycache__`）、`runs/worktrees/`、各处缓存。`runs/` 的其余历史日志留着。
  - 账本删前 1072 条，共 $11.03（2026-10-25 至 11-01）。新账本从零记，$50 的上限从此按新账本算；要让上限继续
    累计，把 `MINDFORM_BUDGET_USD` 设为 38.97。
  - `var/library-src`、`var/motions-src` 不是状态，是 House 构建工具的输入（`library/tools/build.py`、
    `scripts/fetch_motions.sh`、`scripts/motions/*.mjs`），搬到 `/data/House/var/`（gitignore）。
  - 标签 `pre-protocol`（附注标签，ca5e961，只在本地）。
  - 书库：`library/` 原样搬到 House。语料的两条 [L-1]、[L-7] 和测试跟着走（House 的 `spec/library.md`、
    `house_tests/test_library_corpus.py`；`test_library_melodies.py` 改读 House 自己的 `library/`）；mind 的
    `spec/untested.txt` 去掉 L-7。mind 留下模块和语料格式：新增 `paths.library_dir()`（`MINDFORM_LIBRARY`，否则
    `library/`），`LibraryEnv()` 构造时读它；mind 的 conftest 把 `MINDFORM_LIBRARY` 指向 `testdata/library`（原语料里
    挑 19 首，加一篇自造的三段样例；模块宿主的子进程继承这个变量）。pytest 423 → 420（3 个语料测试搬走）。
  - House 钉的是 1be60e0 的 mind，那里还没有 `MINDFORM_LIBRARY`；House 重做时设 `MINDFORM_LIBRARY=/data/House/library`。
  - 角色模型 `assets/models/*.vrm` 搬到 `/data/House/assets/models/`（gitignore）；House 的 GUIDE 里两处
    `/data/Mindform` 改为 `/data/House`。
- 理由：`var/` 的状态属于旧的心智体，协议重写后不再沿用；书库是 House 的内容，mind 只需要读语料的模块。
- 改回：回退本次提交；`git checkout pre-protocol -- library` 取回书库；`var/` 的内容无法恢复。

## 2026-11-06 协议 v1 以 InteractionGraph 为底；设计定下来之前不动工（用户的决定）
- 问题：新协议包 v1 的范围。agent 给的选项：按草案 4 星形、恰好一个 agent（推荐）；星形但允许多个 agent；先做
  InteractionGraph。
- 选择（用户）：从 InteractionGraph 开始；先不要开始做，设计决定还没完全定下来。
- 含义：协议包从零写（同日「清理本仓库」一条），底子是反应式图（`docs/design/InteractionGraph.md` 草案 1），不是
  AgentProtocol 草案 4 的星形；`SPLIT-PROTOCOL.md` 的 P2（把 kit 的协议一半搬进 `packages/protocol`）作废。草案 4 的
  条目哪些留、星形在图里是什么，以及构造层，都在设计里定。设计说明第 11 节第 7 条（流系统视角）随之成为主线。
- 改回：回到草案 4 星形，按 PROGRESS 2026-11-06 之前的计划做。

## 2026-11-06 清理（续）：House 的模块网站删除，`runs/` 删除（用户的决定）
- 选择（用户）：House 的模块网站删掉（后面暂时用不着）；`runs/` 的历史日志全部删掉；`cleanup` 与 House 的
  `library-from-mindform` 快进进各自的 main。claude.ai 上的「IND-CCA 模块拼装」（Leanycrypt）保留。
- 做法：House 分支 `remove-module-site`（9a4e61f）删掉 `mindform modules serve|export|--open`、Gateway 的
  `/modules` 页面、`web/modules.html` 与 `web/src/modules/`、单文件 artifact 构建与其 node 测试、
  `testdata/modules_sample.json`、`test_modsite.py`、`accept_m11` 的检查 8 和页面构建。组合报告
  （`mindform modules [--json]`、Gateway 的 `/modules.json`）和 guard 留下。House 能收集的测试删前删后结果一致
  （删掉的 14 个测试之外）；ruff 无新增。web 没装依赖，`npm test` 没跑。
- 本仓库：kit 规范的 [S-15]（模块网站）描述的工具已不存在，仍列在 `packages/kit/spec/untested.txt`；`packages/`
  先不动，随协议重写退役。
- 改回：House 回退 9a4e61f；`runs/` 无法恢复。
