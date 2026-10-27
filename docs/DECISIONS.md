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
