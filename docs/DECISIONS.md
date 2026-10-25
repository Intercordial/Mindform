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
